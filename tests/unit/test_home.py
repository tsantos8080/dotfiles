"""Abas da tela inicial: config, cache por aba, busca sob demanda e estado local em qualquer aba."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import review_store as store
from isolated import fresh_state

from review import config as config_module, home, runs
from review.config import Config, Section

A = Section("A", "is:pr repo:o/a", flag="requested")
B = Section("B", "is:pr repo:o/b", flag="mine")


def result(*numbers, repo="a"):
    items = [{"owner": "o", "repo": repo, "number": n, "title": f"pr {n}", "url": f"https://github.com/o/{repo}/pull/{n}",
              "author": "x", "draft": False} for n in numbers]
    return {"items": items, "total": len(items), "fetched": time.time()}


class FakeThread:
    """Roda o alvo na hora, para o teste não depender de tempo."""
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class Base(unittest.TestCase):
    def setUp(self):
        fresh_state()
        self.patches = [mock.patch.object(home.threading, "Thread", FakeThread),
                        mock.patch.object(runs, "latest_runs", lambda: {})]
        for p in self.patches:
            p.start()
        self.calls = []

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def make(self, flag="", minutes=5):
        def fake_search(section):
            self.calls.append(section.title)
            return result(1, 2) if section is A else result(7, repo="b")
        self.search = mock.patch.object(home, "search", fake_search)
        self.search.start()
        self.addCleanup(self.search.stop)
        return home.Home(Config(sections=(A, B), section_cache_minutes=minutes), flag)


class HomeTest(Base):
    def test_only_current_tab_is_fetched_on_open(self):
        screen = self.make()
        self.assertEqual(["A"], self.calls)
        self.assertEqual([1, 2], [i.number for i in screen.items])

    def test_flag_opens_matching_tab(self):
        screen = self.make("mine")
        self.assertEqual("B", screen.section.title)
        self.assertEqual(["B"], self.calls)

    def test_fresh_cache_is_reused_and_r_forces(self):
        screen = self.make()
        screen.switch(1)
        screen.switch(0)  # A ainda está no cache
        self.assertEqual(["A", "B"], self.calls)
        screen.ensure_fresh(force=True)
        self.assertEqual(["A", "B", "A"], self.calls)

    def test_expired_cache_is_fetched_again(self):
        screen = self.make()
        screen.cache[A.query]["fetched"] -= 600
        screen.ensure_fresh()
        self.assertEqual(["A", "A"], self.calls)

    def test_cache_survives_restart(self):
        self.make()
        self.calls.clear()
        screen = home.Home(Config(sections=(A, B)), "")
        self.assertEqual([], self.calls)
        self.assertEqual([1, 2], [i.number for i in screen.items])

    def test_failed_search_keeps_cache_and_waits_for_r(self):
        screen = self.make()
        screen.cache[A.query]["fetched"] -= 600
        with mock.patch.object(home, "search", side_effect=RuntimeError("rate limit")):
            screen.ensure_fresh()
            screen.ensure_fresh()  # não insiste sozinha depois da falha
        self.assertEqual([1, 2], [i.number for i in screen.items])
        self.assertIn(A.query, screen.errors)

    def test_local_status_in_any_tab_and_local_tab_skips_listed(self):
        local_a = store.create_run({"owner": "o", "repo": "a", "number": 2, "title": "pr 2", "head": "h",
                                    "base": "main", "author": "x", "own": False, "draft": False, "url": "u"},
                                   "padrão", "s1")
        local_z = store.create_run({"owner": "o", "repo": "z", "number": 9, "title": "antigo", "head": "h",
                                    "base": "main", "author": "x", "own": False, "draft": False, "url": "u"},
                                   "padrão", "s2")
        latest = {"o/a#2": local_a, "o/z#9": local_z}
        with mock.patch.object(runs, "latest_runs", lambda: latest), \
                mock.patch.object(runs, "status", lambda run: runs.RunStatus(runs.WAITING if run else runs.NOT_ANALYZED)):
            screen = self.make()
            self.assertEqual({1: runs.NOT_ANALYZED, 2: runs.WAITING}, {i.number: i.status.code for i in screen.items})
            screen.switch(2)  # aba fixa de revisões locais
            self.assertEqual("Revisões locais", screen.section.title)
            self.assertEqual([9], [i.number for i in screen.items])


class ConfigTest(unittest.TestCase):
    def test_local_file_overrides_main(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "config.toml").write_text('max_concurrent = 3\njira_site = ""\n')
        (folder / "config.local.toml").write_text('jira_site = "x.atlassian.net"\n'
                                                  '[[sections]]\ntitle = "Fila"\nquery = "repo:o/r"\n')
        with mock.patch.object(config_module, "CONFIG_FILE", folder / "config.toml"):
            loaded = config_module.load()
        self.assertEqual((3, "x.atlassian.net", ("Fila",)),
                         (loaded.max_concurrent, loaded.jira_site, tuple(s.title for s in loaded.sections)))

    def test_sections_from_file_and_defaults(self):
        path = Path(tempfile.mkdtemp()) / "c.toml"
        path.write_text('[[sections]]\ntitle = "X"\nquery = "is:pr"\nflag = "mine"\nlimit = 500\n'
                        '[[sections]]\ntitle = "sem query"\n')
        with mock.patch.object(config_module, "CONFIG_FILE", path):
            loaded = config_module.load()
        self.assertEqual((Section("X", "is:pr", "mine", 100),), loaded.sections)
        path.write_text("max_concurrent = 3\n")
        with mock.patch.object(config_module, "CONFIG_FILE", path):
            self.assertEqual(4, len(config_module.load().sections))


if __name__ == "__main__":
    unittest.main()


class DrawTest(Base):
    """Desenho da lista e do rodapé em 100 colunas."""

    def screen(self, rows=29, columns=100):
        screen = self.make()
        screen.rows = lambda: rows
        screen.columns = lambda: columns
        return screen

    @staticmethod
    def lines(fragments):
        return "".join(text for style, text in fragments).split("\n")

    def test_clip_cuts_at_word_with_ellipsis(self):
        self.assertEqual("curto", home.clip("curto", 10))
        self.assertEqual("paridade da…", home.clip("paridade da listagem", 13))
        self.assertLessEqual(len(home.clip("x" * 200, 50)), 50)

    def test_only_whole_items_and_cursor_stays_visible(self):
        screen = self.screen(rows=12)  # 12 - 3 - 2 = 7 linhas: a do topo e 3 PRs de 2 linhas
        screen.items = [home.Item("o", "a", n, f"pr {n}", "u") for n in range(1, 11)]
        self.assertEqual(3, screen.capacity())
        lines = self.lines(screen.body())
        self.assertEqual(7, len([line for line in lines if line]) + 1)
        screen.cursor = 9
        lines = self.lines(screen.body())
        self.assertIn("#10 pr 10", lines[-3])
        self.assertIn("#8 pr 8", lines[1])

    def test_not_analyzed_shows_no_status_and_draft_tag(self):
        screen = self.screen()
        screen.items = [home.Item("o", "a", 1, "pr", "u", author="x", draft=True)]
        line = self.lines(screen.body())[2]
        self.assertEqual("   a · x [rascunho]", line)
        self.assertNotIn("Não analisado", line)

    def test_cancel_shortcut_only_when_running_and_footer_fits(self):
        screen = self.screen(columns=100)
        screen.items = [home.Item("o", "a", 1, "pr", "u")]
        keys = [k for k, _ in screen.shortcuts()]
        self.assertNotIn("x", keys)
        self.assertIn("q", keys)
        screen.items[0].status = runs.RunStatus(runs.ANALYZING)
        shortcuts = screen.shortcuts()
        self.assertIn("x", [k for k, _ in shortcuts])
        self.assertLessEqual(len(self.lines(screen.footer())[1]), 99)
        narrow = self.screen(columns=70)
        narrow.items = [home.Item("o", "a", 1, "pr", "u", status=runs.RunStatus(runs.ANALYZING))]
        footer = self.lines(narrow.footer())[1]
        self.assertLessEqual(len(footer), 69)
        self.assertIn("q sair", footer)

    def test_status_line_counts(self):
        screen = self.screen()
        self.assertIn("2 PRs · atualizada agora", self.lines(screen.footer())[0])
        screen.cache[A.query]["total"] = 461
        self.assertIn("2 de 461 PRs", self.lines(screen.footer())[0])

    def test_tabs_short_names_and_presence(self):
        screen = self.screen()
        bar = "".join(text for _, text in screen.tabs())
        self.assertIn("1 A ●", bar)
        self.assertNotIn("(", bar)
