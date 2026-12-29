"""Lista de PRs do painel 1: config, cache por aba, busca sob demanda e estado local em qualquer aba."""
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
        return home.PrList(Config(sections=(A, B), section_cache_minutes=minutes), flag)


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
        screen = home.PrList(Config(sections=(A, B)), "")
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


    def test_cursor_follows_pr_when_list_changes(self):
        prs = self.make()
        prs.move(1)
        self.assertEqual(2, prs.current().number)
        prs.cache[A.query] = result(9, 1, 2)
        prs.reload()
        self.assertEqual(2, prs.current().number)

    def test_pinned_pr_is_listed_even_outside_the_tab(self):
        prs = self.make()
        prs.pinned = home.Item("o", "z", 5, "fixado", "u")
        prs.select("o/z#5")
        self.assertEqual([5, 1, 2], [i.number for i in prs.items])
        self.assertEqual(5, prs.current().number)

    def test_clip_cuts_at_word_with_ellipsis(self):
        self.assertEqual("curto", home.clip("curto", 10))
        self.assertEqual("paridade da…", home.clip("paridade da listagem", 13))
        self.assertLessEqual(len(home.clip("x" * 200, 50)), 50)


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

