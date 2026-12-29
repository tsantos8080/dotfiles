"""A tela única: cinco painéis, diff de PR sem análise pelo gh e o menu do `?`."""
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from isolated import fresh_state
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.styles import merge_styles
from prompt_toolkit.utils import get_cwidth

sys.path.append(str(Path(__file__).resolve().parents[1] / "core"))  # só pelo ui_demo; no fim para não encobrir test_ui
import ui_demo  # noqa: E402

CORE_TESTS = str(Path(__file__).resolve().parents[1] / "core")
# O ui_demo põe a pasta dele na frente do sys.path; o test_ui de lá não é o daqui.
sys.path[:] = [p for p in sys.path if p != CORE_TESTS]
import review_store as store  # noqa: E402
from review_ui import CommentScreen, ReviewUi, SummaryScreen, Wait  # noqa: E402

from review import copying, home, panes  # noqa: E402
from review.config import Config, Section  # noqa: E402
from review.panes import DETAIL, DIFF, FILES, FINDINGS, PRS, PanesScreen, Workspace  # noqa: E402

F1_PATH = "app/Services/Checkout/Coupons/ApplyCouponDiscountToCartTotalAction.php"
F2_PATH = "app/Services/Checkout/Steps/Step00Handler.php"
A = Section("Para mim", "is:pr repo:o/a", short_title="Mim")
B = Section("Time", "is:pr repo:o/b")
VIEW = {"number": 1, "title": "feat: cupons", "body": "Cria o cupom **CAFE5**.", "author": {"login": "ana"},
        "headRefName": "feat/cupons", "baseRefName": "main", "additions": 6, "deletions": 3, "changedFiles": 1,
        "isDraft": False, "url": "https://github.com/o/a/pull/1", "labels": [{"name": "backend"}],
        "latestReviews": [{"author": {"login": "bruno"}, "state": "APPROVED"},
                          {"author": {"login": "carla"}, "state": "CHANGES_REQUESTED"}],
        "reviewRequests": [{"login": "davi"}], "comments": [{"author": {"login": "eva"}}],
        "statusCheckRollup": [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}]}


def text(fragments) -> list[str]:
    return "".join(t for _, t, *_ in fragments).split("\n")


def search(section):
    repo = section.query[-1]
    items = [{"owner": "o", "repo": repo, "number": n, "title": f"pr {n}",
              "url": f"https://github.com/o/{repo}/pull/{n}", "author": "x", "draft": False,
              "approvals": 2 if n == 1 else 0, "changes": 1 if n == 1 else 0} for n in (1, 2)]
    return {"items": items, "total": 2, "fetched": time.time()}


class FakeThread:
    """Roda o alvo na hora: o teste não depende de tempo nem de rede."""
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class FakeGh:
    """O `gh` de mentira: guarda as chamadas e devolve a descrição e o diff do PR."""
    def __init__(self):
        self.calls = []

    def gh(self, *args):
        self.calls.append(("view", args))
        return dict(VIEW)

    def fetch_diff(self, pr):
        self.calls.append(("diff", (pr["owner"], pr["repo"], pr["number"])))
        return ui_demo.DIFF


class Base(unittest.TestCase):
    def setUp(self):
        fresh_state()
        self.pipe = create_pipe_input()
        self.session = create_app_session(input=self.pipe.__enter__(), output=DummyOutput())
        self.session.__enter__()
        self.columns, self.rows = 140, 40
        self.fake = FakeGh()
        for patch in (mock.patch.object(home, "search", search),
                      mock.patch.object(home.threading, "Thread", FakeThread),
                      mock.patch.object(panes.threading, "Thread", FakeThread),
                      mock.patch.object(panes.github, "gh", self.fake.gh),
                      mock.patch.object(panes.github, "fetch_diff", self.fake.fetch_diff)):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.session.__exit__(None, None, None)
        self.pipe.__exit__(None, None, None)

    def open(self, scenario=None, focus=None):
        """`review` (sem cenário) ou `review <n>` com a rodada de exemplo do cenário."""
        pinned = None
        if scenario:
            info = store.meta(ui_demo.build(scenario))
            pinned = home.Item(info["owner"], info["repo"], int(info["number"]), info["title"], info["url"])
        focus = focus if focus is not None else (FINDINGS if scenario else PRS)
        ui = Workspace(Config(sections=(A, B)), pinned=pinned, focus=focus)
        ui.columns = lambda: self.columns
        ui.rows = lambda: self.rows
        ui.tell = lambda message: ReviewUi.tell(ui, message) if ui.run else {}  # registra sem abrir o worker
        ui.boot()
        ui.screen.sync()
        return ui

    def press(self, ui, *keys):
        for key in keys:
            ui.on_key(SimpleNamespace(key=key))
            if ui.panes():
                ui.screen.sync()


class UnifiedScreenTest(Base):
    def test_review_starts_on_prs_pane_with_five_panes(self):
        ui = self.open()
        self.assertIsInstance(ui.top(), PanesScreen)
        self.assertEqual(PRS, ui.screen.focus)
        titles = ["".join(t for _, t in ui.title(n)) for n in range(5)]
        for number, name in enumerate(("[1]─", "[2]─Arquivos", "[3]─Achados", "[4]─", "[5]─PR")):
            self.assertTrue(titles[number].startswith(name), titles[number])
        self.assertTrue(titles[PRS].startswith("[1]─Mim - Time - Locais"))  # as abas ficam na borda
        self.assertIn(("class:tab.current", "Mim"), ui.title(PRS))

    def test_review_n_starts_on_findings_or_on_files_without_findings(self):
        ui = self.open("rich")
        screen = ui.screen
        self.assertEqual((FINDINGS, "f1"), (screen.focus, screen.finding_fid))
        self.assertEqual(F1_PATH, screen.path())
        row = screen.rows()[screen.diff_cursor]
        self.assertEqual((10, "+"), (row.new, row.kind))  # a linha final do trecho 9-10 do achado
        self.assertIn(f"#{ui.prs.pinned.number}", text(ui.prs_text())[0])  # o PR aberto fica no topo da lista
        self.assertEqual(FILES, self.open("empty").screen.focus)

    def test_number_keys_and_tab_focus_each_of_the_five_panes(self):
        ui = self.open("rich")
        for key, pane in (("1", PRS), ("2", FILES), ("3", FINDINGS), ("4", DIFF), ("5", DETAIL)):
            self.press(ui, key)
            self.assertEqual(pane, ui.screen.focus)
        self.press(ui, "4", "c-i")  # tab dá a volta nos quatro painéis fixos
        self.assertEqual(PRS, ui.screen.focus)
        self.press(ui, "s-tab")
        self.assertEqual(DIFF, ui.screen.focus)

    def test_sections_change_with_brackets_and_with_arrows_on_prs_pane(self):
        ui = self.open()
        self.press(ui, "]")
        self.assertEqual("Time", ui.prs.section.title)
        self.press(ui, "left")  # com o foco no painel 1, ←→ trocam a aba
        self.assertEqual("Para mim", ui.prs.section.title)
        self.press(ui, "[")
        self.assertEqual("Revisões locais", ui.prs.section.title)
        self.press(ui, "3", "right")  # fora dos painéis 1 e 2, → é o próximo painel
        self.assertEqual(("Revisões locais", DIFF), (ui.prs.section.title, ui.screen.focus))

    def test_switching_pr_loads_its_run_or_none(self):
        ui = self.open("rich")
        self.assertIsNotNone(ui.run)
        self.press(ui, "1", "j")
        ui.moved_at -= 1
        ui.settle()
        self.assertIsNone(ui.run)  # o PR de baixo não tem análise
        self.press(ui, "k")
        ui.settle(force=True)
        ui.screen.sync()
        self.assertEqual("f1", ui.screen.finding()["fid"])

    def test_escape_does_not_leave_and_navigation_works_while_waiting(self):
        ui = self.open("rich")
        self.press(ui, "escape")
        self.assertIsInstance(ui.top(), PanesScreen)
        ui.waiting = Wait(None, {"reply"}, "aguardando", lambda _m: None, 0.0)
        self.press(ui, "4", "j", "?")
        self.assertEqual(DIFF, ui.screen.focus)
        self.assertIsNotNone(ui.menu)  # o menu abre mesmo durante a espera
        self.press(ui, "escape", "3", "a")  # aprovar muda estado: espera o agente terminar
        self.assertEqual([], [e for e in ui.state()["findings"] if e["status"] == "approved"])


class PreviewTest(Base):
    """PR sem análise: o diff e a descrição vêm do `gh` (falso aqui), sem apertar `a`."""

    def test_pr_without_run_shows_diff_from_gh(self):
        ui = self.open()
        self.assertIsNone(ui.run)
        self.assertIn(("diff", ("o", "a", 1)), self.fake.calls)
        view = next(args for kind, args in self.fake.calls if kind == "view")
        self.assertEqual(("pr", "view", "1", "-R", "o/a"), view[:5])
        self.assertEqual(["src/pantry.py", "docs/new.md"], ui.screen.paths())
        self.assertTrue(any("pantry.py" in line for line in text(ui.files_text())))
        self.assertTrue(any(" + " in line for line in text(ui.diff_text())))
        self.assertEqual(["Não analisado · aperte a"], text(ui.findings_text()))
        detail = "\n".join("".join(t for _, t, *_ in line) for line in ui.detail_lines())
        for expected in ("feat: cupons", "feat/cupons → main", "backend", "CAFE5", "Não analisado"):
            self.assertIn(expected, detail)

    def test_fast_moves_wait_for_debounce_and_cache_avoids_refetch(self):
        ui = self.open()
        self.press(ui, "j")
        ui.settle()
        self.assertEqual("o/a#1", ui.loaded[0])  # ainda dentro da pausa: nada buscado
        self.assertNotIn(("diff", ("o", "a", 2)), self.fake.calls)
        ui.moved_at -= panes.DEBOUNCE + 0.1
        ui.settle()
        self.assertEqual("o/a#2", ui.loaded[0])
        self.assertIn(("diff", ("o", "a", 2)), self.fake.calls)
        before = len(self.fake.calls)
        self.press(ui, "k")
        ui.settle(force=True)
        self.assertEqual(before, len(self.fake.calls))  # o PR 1 veio do cache
        self.assertEqual(["src/pantry.py", "docs/new.md"], ui.screen.paths())

    def test_gh_failure_is_shown_in_the_panes(self):
        with mock.patch.object(panes.github, "fetch_diff", side_effect=RuntimeError("sem rede")):
            ui = self.open()
        self.assertIn("sem rede", text(ui.files_text())[0])
        self.assertTrue("".join(t for _, t in ui.title(PRS)).startswith("[1]─"))

    def test_review_actions_ask_for_analysis_first(self):
        ui = self.open()
        self.press(ui, "3", "d")
        self.assertIn("aperte a", ui.toast[0])


class MenuTest(Base):
    def lines(self, ui):
        return [" ".join(line.split()) for line in text(ui.menu_text())]

    def local(self, ui):
        lines = self.lines(ui)
        return lines[: lines.index("")]

    def type(self, ui, word):
        self.press(ui, *list(word))

    def test_pane_section_blank_line_then_globals(self):
        ui = self.open()
        self.press(ui, "?")
        lines = self.lines(ui)
        self.assertEqual(1, lines.count(""))
        blank = lines.index("")
        local, common = lines[:blank], lines[blank + 1:]
        self.assertEqual(["a", "enter", "r", "/", "w", "x"], [line.split()[0] for line in local])
        self.assertEqual("a analisar", local[0])
        self.assertEqual(["1", "2", "3", "4", "5", "tab", "[", "]", "/", "b", "+", "q"],
                         [line.split()[0] for line in common])
        self.assertEqual(" (Type to filter) ", "".join(t for _, t in ui.menu_footer()))

    def test_unavailable_actions_stay_visible_struck_and_do_not_run(self):
        ui = self.open()  # PR sem análise, nada rodando
        self.press(ui, "?")
        cancel = next(e for e in ui.menu.entries() if e.key == "x")
        self.assertFalse(cancel.enabled)  # cancelar sem análise em andamento
        styles = [s for s, t in ui.menu_text() if "cancelar a análise" in t]
        self.assertTrue(all("popup.disabled" in s for s in styles))
        attrs = ui.app.style.get_attrs_for_style_str(styles[0])
        self.assertTrue(attrs.strike)
        self.press(ui, "escape", "3", "?")
        entries = {e.label: e.enabled for e in ui.menu.entries()}
        self.assertFalse(entries["aprovar"])  # aprovar sem análise
        self.assertFalse(entries["enviar"])
        self.assertTrue(entries["analisar este PR"])
        target = [e.label for e in ui.menu.entries()].index("aprovar")
        self.press(ui, *["down"] * target, "enter")
        self.assertIsNotNone(ui.menu)  # não rodou: o menu fica aberto e avisa
        self.assertIn("não vale agora", ui.toast[0])

    def test_send_is_struck_until_something_is_approved(self):
        ui = self.open("rich")
        self.press(ui, "?")
        self.assertFalse(next(e for e in ui.menu.entries() if e.label == "enviar").enabled)
        self.press(ui, "escape", "j", "a", "?")  # aprova o f2 (não bloqueante)
        self.assertTrue(next(e for e in ui.menu.entries() if e.label == "enviar").enabled)

    def test_typing_filters_by_key_or_description(self):
        ui = self.open("rich")
        self.press(ui, "?")
        self.type(ui, "conv")
        self.assertEqual(["c conversar"], self.lines(ui))  # sem linha em branco: só um grupo sobrou
        self.assertEqual(" Filtro: conv▏ ", "".join(t for _, t in ui.menu_footer()))
        self.press(ui, "c-h", "c-h", "c-h", "c-h")
        self.type(ui, "focar")
        self.assertEqual(4, len(ui.menu.entries()))  # 1 a 4; o 5 abre a visão ampliada
        self.press(ui, "c-u")
        self.type(ui, "zzz")
        self.assertIn("nenhum comando", "".join(self.lines(ui)))
        self.press(ui, "enter")  # nada para rodar
        self.assertIsNotNone(ui.menu)

    def test_arrows_and_enter_run_the_filtered_entry(self):
        ui = self.open("rich")
        self.press(ui, "?")
        self.type(ui, "focar")
        self.press(ui, "down", "down", "down")  # 1, 2, 3, 4
        self.assertEqual("4", ui.menu.key())
        self.assertIn("focar Diff", "".join(t for s, t in ui.menu_text() if "popup.selected" in s))
        self.press(ui, "enter")
        self.assertIsNone(ui.menu)
        self.assertEqual(DIFF, ui.screen.focus)

    def test_escape_clears_filter_then_closes(self):
        ui = self.open()
        self.press(ui, "?")
        self.type(ui, "ab")
        self.press(ui, "escape")
        self.assertEqual("", ui.menu.query)
        self.press(ui, "escape")
        self.assertIsNone(ui.menu)
        self.press(ui, "?", "?")
        self.assertIsNone(ui.menu)
        self.press(ui, "?", "up")  # para cima a partir do topo dá a volta até a última
        self.assertEqual("q", ui.menu.key())


class NavigationTest(Base):
    """enter aprofunda um nível; esc nos painéis da direita volta ao da esquerda de onde o foco veio."""

    def test_enter_on_prs_goes_to_findings_or_files(self):
        ui = self.open("rich", focus=PRS)
        self.press(ui, "enter")
        self.assertEqual(FINDINGS, ui.screen.focus)
        ui = self.open(focus=PRS)  # PR sem análise
        self.press(ui, "enter")
        self.assertEqual(FILES, ui.screen.focus)

    def test_enter_on_finding_opens_expanded_view_and_esc_comes_back(self):
        ui = self.open("rich")
        self.press(ui, "j", "enter")
        screen = ui.screen
        self.assertEqual((DETAIL, "finding"), (screen.focus, screen.mode))
        self.assertTrue(ui.detail_open())
        self.assertIn(("class:tab.current", "Achado 02/02 & Conversa"), ui.title(DETAIL))
        self.assertEqual((F2_PATH, 12), (screen.path(), screen.rows()[screen.diff_cursor].new))  # o diff já foi
        self.press(ui, "]")
        self.assertEqual("briefing", screen.mode)
        self.press(ui, "[")
        self.assertEqual("finding", screen.mode)
        self.press(ui, "escape")
        self.assertEqual(FINDINGS, screen.focus)
        self.assertFalse(ui.detail_open())

    def test_b_opens_briefing_from_any_pane_and_esc_returns_there(self):
        ui = self.open("rich")
        self.press(ui, "2", "b")
        self.assertEqual((DETAIL, "briefing"), (ui.screen.focus, ui.screen.mode))
        self.press(ui, "escape")
        self.assertEqual(FILES, ui.screen.focus)

    def test_enter_on_file_goes_to_diff_and_esc_returns_to_files(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "2")
        while screen.tree_rows()[screen.tree_pos()].kind != "file":
            self.press(ui, "j")
        self.press(ui, "enter")
        self.assertEqual(DIFF, screen.focus)
        self.press(ui, "5", "escape")  # do 5 também volta para a origem
        self.assertEqual(FILES, screen.focus)

    def test_escape_on_left_panes_does_nothing_and_q_still_quits(self):
        ui = self.open("rich")
        self.press(ui, "escape")
        self.assertEqual(FINDINGS, ui.screen.focus)
        quit_calls = []
        ui.app.exit = lambda **_: quit_calls.append(1)
        self.press(ui, "4", "q")
        self.assertEqual([1], quit_calls)


class ConversationTabTest(Base):
    """c, l e p perguntam por um campo rápido e respondem na aba Conversa do painel 5, sem tela cheia."""

    def reply(self, ui, text):
        import review_channel as channel
        sent = [e for e in store.read_jsonl(ui.run / channel.TO_AGENT) if e.get("type") in ("chat", "learn",
                                                                                             "perspective")][-1]
        channel.send(ui.run / channel.TO_UI, {"type": "reply", "text": text, "reply_to": sent["id"]})
        messages = ui.inbox.read()
        ui.changed()
        for message in messages:
            ui.dispatch(message, False)

    def ask(self, ui, question):
        ui.buffer.text = question
        ui.submit()

    def test_c_opens_quick_input_and_answer_shows_in_conversa_tab(self):
        ui = self.open("rich")
        self.press(ui, "c")
        self.assertIsInstance(ui.top(), PanesScreen)  # nada de tela cheia
        self.assertEqual("Você", ui.input.label)
        self.assertEqual({"kind": "finding", "fid": "f1"}, ui.thread.context)
        self.ask(ui, "Onde **entra** o desconto?")
        self.assertIsNotNone(ui.waiting)
        self.reply(ui, "No **CouponDiscount**, via `apply_coupon()`.")
        self.assertIsNone(ui.waiting)
        self.assertIsNone(ui.input)  # a resposta não reabre o campo sozinha
        self.assertEqual((DETAIL, "finding"), (ui.screen.focus, ui.screen.mode))
        self.assertIn(("class:tab.current", "Achado 01/02 & Conversa"), ui.title(DETAIL))
        detail = "\n".join("".join(t for _, t, *_ in line) for line in ui.detail_lines())
        self.assertIn("No CouponDiscount, via apply_coupon().", detail)  # Markdown renderizado
        self.assertNotIn("**", detail)
        self.assertIn("Onde entra o desconto?", detail)
        self.assertGreater(len(ui.screen.rows()), 0)  # o diff continua no painel 4

    def test_detail_tabs_switch_with_arrows_and_esc_closes_only_input(self):
        ui = self.open("rich")
        self.press(ui, "c")
        ui.cancel()  # esc com o campo aberto (no app, pela tecla do núcleo): fecha só o campo; os painéis ficam
        self.assertIsNone(ui.input)
        self.assertIsInstance(ui.top(), PanesScreen)
        self.assertEqual(["finding", "briefing"], ui.screen.detail_tabs())  # a conversa do achado fica no card
        self.press(ui, "right")
        self.assertEqual("briefing", ui.screen.mode)
        self.press(ui, "left")
        self.assertEqual("finding", ui.screen.mode)
        self.press(ui, "escape", "4", "c")  # conversa sobre a linha: aba Conversa
        self.assertEqual(["finding", "briefing", "chat"], ui.screen.detail_tabs())
        self.assertEqual("chat", ui.screen.mode)

    def test_learn_and_perspectives_use_the_same_tab(self):
        ui = self.open("rich")
        self.press(ui, "l")
        self.assertEqual(("learn", "Aprender sobre (enter: o assunto atual)"), (ui.thread.kind, ui.input.label))
        ui.cancel()
        self.press(ui, "p")
        self.assertEqual("perspective", ui.thread.kind)
        self.ask(ui, "1")
        self.reply(ui, "## Segurança\n\nNada a apontar.")
        detail = "\n".join("".join(t for _, t, *_ in line) for line in ui.detail_lines())
        self.assertIn("Segurança", detail)
        self.assertNotIn("## ", detail)


class ModalTest(Base):
    """m e r abrem uma caixa no meio, com os painéis (e o código) à vista atrás."""

    def draw(self, ui):
        from prompt_toolkit.layout.mouse_handlers import MouseHandlers
        from prompt_toolkit.layout.screen import Screen as PtScreen, WritePosition
        screen = PtScreen()
        ui.app.layout.container.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, self.columns, self.rows),
                                                "", True, None)
        import asyncio

        async def draw():  # o campo de texto agenda tarefas: precisa de um laço de eventos, como no app
            screen.draw_all_floats()

        asyncio.new_event_loop().run_until_complete(draw())
        return ["".join(screen.data_buffer[y][x].char for x in range(self.columns)) for y in range(self.rows)]

    def test_comment_on_diff_line_opens_centered_box_over_panes(self):
        ui = self.open("rich")
        self.press(ui, "4", "m")
        self.assertIsInstance(ui.top(), CommentScreen)
        self.assertTrue(ui.modal())
        self.assertIs(ui.input_window, ui._modal_input)  # o campo é o da caixa, com o mesmo Buffer
        self.assertLess(ui.width(), self.columns - 10)
        lines = self.draw(ui)
        screen_text = "\n".join(lines)
        self.assertIn("╭─[4]─", screen_text)  # os painéis continuam desenhados atrás
        self.assertIn("Título", screen_text)  # o campo de texto aparece na caixa
        box = [line for line in lines if "╭" in line and "comentário" in line]
        self.assertEqual(1, len(box), "a caixa tem título")
        self.press(ui, "escape")
        self.assertIsInstance(ui.top(), PanesScreen)
        self.assertIs(ui.input_window, ui._input_main)

    def test_refine_opens_in_the_box_too(self):
        ui = self.open("rich")
        self.press(ui, "r")
        self.assertTrue(ui.modal())
        self.assertIn("╭─[3]─", "\n".join(self.draw(ui)))


class RightColumnTest(Base):
    def right(self, ui):
        from prompt_toolkit.layout.mouse_handlers import MouseHandlers
        from prompt_toolkit.layout.screen import Screen as PtScreen, WritePosition
        screen = PtScreen()
        ui.app.layout.container.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, self.columns, self.rows),
                                                "", True, None)
        x = ui.left_width()
        column = [screen.data_buffer[y][x].char for y in range(self.rows)]
        tops = [y for y, c in enumerate(column) if c == "╭"]
        bottoms = [y for y, c in enumerate(column) if c == "╰"]
        return [b - t + 1 for t, b in zip(tops, bottoms)]

    def test_diff_takes_the_whole_right_column_with_activity_below(self):
        for columns, rows in ((140, 40), (100, 30)):
            self.columns, self.rows = columns, rows
            ui = self.open("rich")
            heights = self.right(ui)
            self.assertEqual(2, len(heights))  # só o diff e a Atividade
            diff, activity = heights
            self.assertEqual(3, activity)
            self.assertGreaterEqual(diff, rows - 6)  # tudo menos cabeçalho, rodapé, estado e a Atividade
            self.press(ui, "enter")  # a visão ampliada ocupa o lugar do diff, do mesmo tamanho
            self.assertEqual(heights, self.right(ui))
            self.assertIn("[5]", self.top_titles(ui))
            self.assertNotIn("[4]", self.top_titles(ui))

    def top_titles(self, ui):
        from prompt_toolkit.layout.mouse_handlers import MouseHandlers
        from prompt_toolkit.layout.screen import Screen as PtScreen, WritePosition
        screen = PtScreen()
        ui.app.layout.container.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, self.columns, self.rows),
                                                "", True, None)
        x = ui.left_width()
        return "".join(screen.data_buffer[1][c].char for c in range(x, self.columns))


class ActivityTest(Base):
    def lines(self, ui):
        return text(ui.activity_text())

    def test_shows_wait_and_finished_analysis(self):
        ui = self.open("rich")
        self.assertEqual(["Nada em segundo plano."], self.lines(ui))
        ui.waiting = Wait(None, {"reply"}, "pensando", lambda _m: None, 0.0)
        self.assertIn("Respondendo a conversa no #", self.lines(ui)[0])
        ui.waiting = None
        run = ui.run
        store.update_meta(run, status="analyzing")
        ui.watch_runs()
        store.update_meta(run, status="waiting")
        ui.watch_runs()
        self.assertEqual(1, len(self.lines(ui)))  # uma linha só
        self.assertTrue(self.lines(ui)[0].startswith("✓ Análise concluída #"), self.lines(ui))

    def test_running_analysis_says_what_the_agent_is_doing(self):
        ui = self.open("rich")
        run = ui.run
        store.update_meta(run, status="analyzing", worktree="/tmp/x")
        (run / "agent_tools.jsonl").write_text('{"tool": "Read", "input": {"file_path": "/w/app/Order.php"}}\n')
        ui.watch_runs()
        with mock.patch.object(panes.runs, "worker_alive", lambda _run: True):
            first = self.lines(ui)[0]
        self.assertIn("Analisando #", first)
        self.assertIn("lendo Order.php", first)


class PanesTest(Base):
    def test_moving_in_findings_moves_diff_and_detail(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "j")
        self.assertEqual(("f2", "finding"), (screen.finding_fid, screen.mode))
        self.assertEqual(F2_PATH, screen.path())
        self.assertEqual(12, screen.rows()[screen.diff_cursor].new)
        self.assertIn("Mensagem de log com valor fixo", "\n".join("".join(t for _, t, *_ in line)
                                                                for line in ui.detail_lines()))
        self.assertIn("Achado 02/02", "".join(t for _, t in ui.title(DETAIL)))

    def test_moving_in_files_updates_diff_at_once(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "2")
        before = screen.path()
        while screen.path() == before:
            self.press(ui, "j")
        self.assertNotEqual(before, screen.path())
        self.assertIn(screen.rows()[screen.diff_cursor].kind, ("+", "-", " "))
        self.assertIn(screen.path().rpartition("/")[2][:10], "".join(t for _, t in ui.title(DIFF)))
        self.assertEqual("f1", screen.finding_fid)

    def test_diff_cursor_moves_and_comment_uses_current_line(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "4")
        start = screen.diff_cursor
        self.press(ui, "j", "j", "k")
        rows = screen.rows()
        code = [n for n in range(start + 1, len(rows)) if rows[n].kind != "card"]
        self.assertEqual(code[0], screen.diff_cursor)  # uma linha de código abaixo (os cards não contam)
        line, side, _ = screen.cursor_spec()
        self.press(ui, "m")
        comment = ui.top()
        self.assertIsInstance(comment, CommentScreen)
        self.assertEqual((F1_PATH, (line, side, None)), (comment.path, comment.spec))
        self.assertIn("Título", ui.input.label)

    def test_briefing_toggle_and_publication_return_to_same_place(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "b")  # de qualquer painel: a visão ampliada no Briefing
        self.assertEqual(("briefing", DETAIL), (screen.mode, screen.focus))
        self.assertIn(("class:tab.current", "Briefing"), ui.title(DETAIL))
        self.press(ui, "b")  # dentro dela, b alterna com o achado
        self.assertEqual("finding", screen.mode)
        self.press(ui, "escape", "j", "s")
        self.assertIsInstance(ui.top(), SummaryScreen)
        self.press(ui, "escape")
        self.assertIs(screen, ui.top())
        self.assertEqual("f2", screen.finding_fid)

    def test_c_on_findings_pane_talks_about_the_finding_even_in_briefing_mode(self):
        ui = self.open("rich")
        self.assertEqual(("briefing", FINDINGS), (ui.screen.mode, ui.screen.focus))
        self.press(ui, "c")
        self.assertEqual({"kind": "finding", "fid": "f1"}, ui.thread.context)

    def test_approve_from_findings_pane(self):
        ui = self.open("rich")
        self.press(ui, "j", "a")  # f2 não é bloqueante: aprova direto
        entry = next(e for e in ui.state()["findings"] if e["fid"] == "f2")
        self.assertEqual("approved", entry["status"])
        self.assertIn("✓", text(ui.findings_text())[1])

    def test_diff_has_colors_hunk_headers_and_finding_marks(self):
        ui = self.open("rich")
        fragments = ui.diff_text()
        styles = {style for style, _ in fragments}
        self.assertIn("class:diff.hunk", styles)
        self.assertIn("class:diff.line.added class:diff.sign.added", styles)
        self.assertTrue(any("pygments.keyword" in s for s in styles), "sem realce de sintaxe")
        lines = text(fragments)
        self.assertIn("  10 +", next(line for line in lines if line.startswith("▶")))
        self.assertTrue(any(line.startswith("┃") and "   9 +" in line for line in lines))

    def test_lists_and_titles_fit_their_panes_at_100_and_140_columns(self):
        for columns, rows in ((140, 40), (100, 30)):
            self.columns, self.rows = columns, rows
            ui = self.open("rich")
            for pane, render in ((PRS, ui.prs_text), (FILES, ui.files_text), (FINDINGS, ui.findings_text)):
                for line in text(render()):
                    self.assertLessEqual(get_cwidth(line), ui.pane_width(pane), f"{columns}: {line!r}")
            self.assertTrue(ui.wide())
            for pane in range(5):
                self.assertLessEqual(get_cwidth("".join(t for _, t in ui.title(pane))), ui.pane_width(pane))

    def test_tabs_line_windows_around_current_tab(self):
        ui = self.open()
        line = "".join(t for _, t in ui.tabs_line(12))
        self.assertTrue(line.startswith("Mim - Time"))
        self.assertIn("…", line)
        ui.prs.switch(2)
        self.assertTrue("".join(t for _, t in ui.tabs_line(12)).startswith("…"))

    def test_narrow_terminal_and_zoom_show_one_pane(self):
        ui = self.open("rich")
        self.press(ui, "+")
        self.assertFalse(ui.wide())
        self.press(ui, "_")
        self.assertTrue(ui.wide())
        self.columns, self.rows = 80, 24
        self.assertFalse(ui.wide())
        self.assertEqual(78, ui.pane_width(FILES))

    def test_footer_keys_follow_focused_pane(self):
        ui = self.open("rich")
        self.assertIn("a", [k for k, _ in ui.screen.keys()])
        self.press(ui, "4")
        keys = dict(ui.screen.keys())
        self.assertEqual("comentar a linha (ou a seleção V)", keys["m"])
        self.assertNotIn("a", keys)
        self.press(ui, "1")
        self.assertEqual("aba", dict(ui.screen.keys())["[ ]"])


LONG_DIFF = """diff --git a/app/Console/Fix.php b/app/Console/Fix.php
--- a/app/Console/Fix.php
+++ b/app/Console/Fix.php
@@ -9,3 +9,4 @@ class Fix
 {
-    protected $description = 'curta';
+    protected $description = 'Corrige os usuários da Bagy que ficaram sem cliente vinculado depois da migração';
+    public function handle(int $userId, string $reason, bool $dryRun = false, ?string $since = null): int
 }
"""


class WrapTest(Base):
    """Painel 4 com quebra de linha: a continuação fica alinhada ao código e o cursor segue visível."""

    def draw(self, ui, width=60, height=8):
        """Desenha só a janela do diff numa tela do prompt_toolkit e devolve as linhas como texto."""
        from prompt_toolkit.layout.mouse_handlers import MouseHandlers
        from prompt_toolkit.layout.screen import Screen as PtScreen, WritePosition
        window = ui.pane_windows[DIFF]
        screen = PtScreen()
        window.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, width, height), "", True, None)
        return ["".join(screen.data_buffer[y][x].char for x in range(width)).rstrip() for y in range(height)]

    def open_long(self):
        ui = self.open()
        ui.index = panes.review_diff.parse(LONG_DIFF)
        ui.screen.reset_pr()
        ui.screen.focus = DIFF
        ui.screen.sync()
        return ui

    def test_long_lines_wrap_with_continuation_aligned_to_code(self):
        ui = self.open_long()
        self.assertTrue(ui.diff_wrap)
        lines = self.draw(ui)
        start = next(n for n, line in enumerate(lines) if "protected $description = 'Corrige" in line)
        code_column = lines[start].index("protected")
        self.assertEqual(ui.diff_margin() + 4, code_column)  # margem (9) + o recuo de 4 espaços da linha
        continuation = lines[start + 1]
        self.assertEqual(" " * code_column, continuation[:code_column])  # marca, número, sinal e recuo vazios
        self.assertTrue(continuation[code_column:].strip())
        self.assertNotIn("+", continuation[:code_column])
        joined = lines[start][code_column:] + continuation[code_column:]
        self.assertTrue(joined.startswith("protected $description = 'Corrige os usuários"))

    def test_cursor_moves_by_logical_line_and_stays_visible(self):
        ui = self.open_long()
        rows = ui.screen.rows()
        before = ui.screen.diff_cursor
        self.press(ui, "j")
        self.assertEqual(before + 1, ui.screen.diff_cursor)  # uma linha lógica, mesmo ocupando duas na tela
        self.press(ui, "end")
        self.assertEqual(len(rows) - 1, ui.screen.diff_cursor)
        self.press(ui, "k")
        lines = self.draw(ui, width=50, height=4)
        self.assertTrue(any("public function handle" in line for line in lines), lines)

    def test_w_toggles_wrap_and_menu_offers_it(self):
        ui = self.open_long()
        self.press(ui, "?")
        self.assertIn(panes.Entry("w", "desligar a quebra de linha"), ui.menu.local)
        self.press(ui, "escape", "w")
        self.assertFalse(ui.diff_wrap)
        lines = self.draw(ui)
        start = next(n for n, line in enumerate(lines) if "protected $description" in line)
        self.assertTrue(lines[start + 1].lstrip().startswith(("+", "public", "1")))  # sem continuação
        self.press(ui, "w")
        self.assertTrue(ui.diff_wrap)

    def test_php_variables_get_a_readable_ansi_color(self):
        ui = self.open_long()
        style = ui.app.style
        attrs = style.get_attrs_for_style_str("class:pygments.name.variable")
        self.assertTrue(attrs.color.startswith("ansi"), attrs.color)
        for token in ("operator", "literal.string.single", "name.other", "punctuation"):
            color = style.get_attrs_for_style_str(f"class:pygments.{token}").color
            self.assertTrue(color in ("", None) or color.startswith("ansi"), f"{token}: {color}")


PHP_HUNK = """diff --git a/tests/Unit/ConvertTest.php b/tests/Unit/ConvertTest.php
--- a/tests/Unit/ConvertTest.php
+++ b/tests/Unit/ConvertTest.php
@@ -40,3 +40,6 @@ class ConvertTest extends TestCase
     {
-        $old = 'abc;
+        $user = User::factory()->create();
+        $this->assertSame('x', $user->name);
+        return;
     }
"""


class TreeTest(Base):
    """Painel 2 como árvore: pastas com ▼/▶ que recolhem e caminhos de filho único numa linha só."""

    def test_build_tree_compacts_single_child_folders(self):
        rows = panes.build_tree(["app/Services/A.php", "app/Services/B.php", "app/Models/X.php", "README.md"])
        self.assertEqual([("dir", "app", 0), ("dir", "Services", 1), ("file", "A.php", 2), ("file", "B.php", 2),
                          ("dir", "Models", 1), ("file", "X.php", 2), ("file", "README.md", 0)],
                         [(r.kind, r.label, r.depth) for r in rows])
        deep = panes.build_tree(["app/Modules/Financial/Sub/A.php", "app/Modules/Financial/Sub/B.php"])
        self.assertEqual("app/Modules/Financial/Sub", deep[0].label)

    def test_single_path_folders_become_one_line(self):
        rows = panes.build_tree([
            "tests/Feature/Http/Controllers/Api/Orders/OrderTest.php",
            "app/Services/Withdrawals/WithdrawalService.php", "app/Services/Withdrawals/Fee.php",
            "app/Models/Order.php", "app/Models/Purchase.php",
            "app/Repositories/OrderSearchRepository.php",
        ])
        self.assertEqual([
            ("dir", "tests/Feature/Http/Controllers/Api/Orders", 0), ("file", "OrderTest.php", 1),
            ("dir", "app", 0),
            ("dir", "Services/Withdrawals", 1), ("file", "WithdrawalService.php", 2), ("file", "Fee.php", 2),
            ("dir", "Models", 1), ("file", "Order.php", 2), ("file", "Purchase.php", 2),
            ("dir", "Repositories", 1), ("file", "OrderSearchRepository.php", 2),
        ], [(r.kind, r.label, r.depth) for r in rows])
        self.assertEqual("app/Services/Withdrawals/", rows[3].key)

    def test_files_align_with_status_letter_and_full_width_selection(self):
        ui = self.open("rich")
        self.press(ui, "3", "2")  # o painel 2 com foco e um arquivo com achado escolhido
        lines = text(ui.files_text())
        files = [line for line in lines if "+" in line and "−" in line]
        self.assertTrue(files)
        for line in files:
            self.assertRegex(line, r"^ +[MADR] \S")  # letra de status antes do nome, sem "novo" no fim
            self.assertNotIn("novo", line)
        # O nome começa na mesma coluna em arquivos irmãos, com ou sem achado (● n fica à direita).
        for line in files:
            indent = len(line) - len(line.lstrip())
            self.assertEqual(indent + 2, line.index(line.split()[1]), line)
        mark = next(line for line in files if "●" in line)
        plain = next(line for line in files if "●" not in line and
                     len(line) - len(line.lstrip()) == len(mark) - len(mark.lstrip()))
        self.assertEqual(mark.index(mark.split()[1]), plain.index(plain.split()[1]))
        width = ui.pane_width(FILES)
        self.assertTrue(all(get_cwidth(line) == width for line in lines), [get_cwidth(x) for x in lines])
        chosen = [s for s, t in ui.files_text() if "tree.line" in s]
        self.assertTrue(chosen and all("tree.focused" in s for s in chosen))
        row = "".join(t for s, t in ui.files_text() if "tree.line" in s)
        self.assertEqual(width, get_cwidth(row))  # o fundo cobre a linha toda

    def test_folders_collapse_and_expand_with_enter_and_arrows(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "2", "home")
        first = screen.tree_rows()[0]
        self.assertEqual("dir", first.kind)
        before = len(screen.tree_rows())
        self.assertIn("▼ ", "".join(text(ui.files_text())))
        self.press(ui, "enter")
        self.assertIn(first.key, screen.collapsed)
        self.assertLess(len(screen.tree_rows()), before)
        self.assertIn("▶ ", text(ui.files_text())[0])
        self.press(ui, "right")
        self.assertEqual(before, len(screen.tree_rows()))
        self.press(ui, "j", "j")
        while screen.tree_rows()[screen.tree_pos()].kind != "file":
            self.press(ui, "j")
        self.press(ui, "left")  # num arquivo, ← sobe para a pasta dele
        self.assertEqual("dir", screen.tree_rows()[screen.tree_pos()].kind)
        self.assertEqual(FILES, screen.focus)

    def test_enter_on_file_goes_to_diff_and_finding_reopens_folder(self):
        ui = self.open("rich")
        screen = ui.screen
        folder = next(r for r in screen.tree() if r.kind == "dir" and F1_PATH.startswith(r.key))
        screen.collapsed.add(folder.key)
        self.press(ui, "3", "j", "k")  # escolher o achado abre a pasta do arquivo dele
        self.assertNotIn(folder.key, screen.collapsed)
        self.assertEqual(F1_PATH, screen.tree_rows()[screen.tree_pos()].key)
        self.press(ui, "2", "enter")
        self.assertEqual(DIFF, screen.focus)


class HighlightTest(Base):
    """Hunk de PHP sem <?php e as cores do código em fundo escuro."""

    def open_php(self):
        ui = self.open()
        ui.index = panes.review_diff.parse(PHP_HUNK)
        ui.screen.reset_pr()
        ui.screen.sync()
        return ui

    def tokens(self, ui, needle):
        row = next(r for r in ui.screen.rows() if needle in r.text)
        return {text.strip(): style for style, text in row.tokens if text.strip()}

    def test_php_hunk_without_open_tag_is_highlighted(self):
        ui = self.open_php()
        tokens = self.tokens(ui, "assertSame")
        self.assertEqual("class:pygments.name.variable", tokens["$this"])
        self.assertEqual("class:pygments.name.attribute", tokens["assertSame"])
        self.assertTrue(tokens["'x'"].startswith("class:pygments.literal.string"))
        self.assertEqual("class:pygments.keyword", self.tokens(ui, "return")["return"])
        self.assertIsInstance(panes.lexer_for("app/X.php"), panes.PhpLexer)
        self.assertTrue(panes.lexer_for("app/X.php").options.get("startinline"))

    def test_open_string_on_removed_line_does_not_leak_into_added_lines(self):
        ui = self.open_php()  # a linha removida abre uma string que nunca fecha
        self.assertEqual("class:pygments.name.variable", self.tokens(ui, "factory")["$user"])

    def test_added_and_removed_lines_get_background_with_syntax_colors_on_top(self):
        ui = self.open_php()
        style = panes.PANES_STYLE  # cor de 24 bits: fundo escuro e sutil, como o do delta
        fragments = ui.diff_text()
        added = style.get_attrs_for_style_str(next(s for s, t in fragments if t == "$user"))
        self.assertEqual(("ansibrightcyan", "0b2612"), (added.color, added.bgcolor))  # verde escuro + realce
        removed = style.get_attrs_for_style_str(next(s for s, t in fragments if t == "$old"))
        self.assertEqual(("ansibrightcyan", "2a0d0d"), (removed.color, removed.bgcolor))
        context = style.get_attrs_for_style_str(next(s for s, t in fragments if t == "{"))
        self.assertFalse(context.bgcolor)  # linha de contexto sem fundo
        fallback = merge_styles([panes.PANES_STYLE, panes.DIFF_256])  # terminal de 256 cores
        self.assertEqual("005f00", fallback.get_attrs_for_style_str(
            next(s for s, t in fragments if t == "$user")).bgcolor)

    def test_margin_has_no_background_and_it_starts_at_the_sign(self):
        ui = self.open_php()
        style = panes.PANES_STYLE
        fragments = ui.diff_text()
        start = next(n for n, (s, t) in enumerate(fragments) if t == "$user")
        line = []
        for s_, t in reversed(fragments[:start]):
            if t == "\n":
                break
            line.insert(0, (s_, t))
        sign = next(n for n, (s_, t) in enumerate(line) if t == "+")
        for s_, t in line[:sign]:  # marca, número e espaços
            self.assertFalse(style.get_attrs_for_style_str(s_).bgcolor, (s_, t))
        self.assertEqual("0b2612", style.get_attrs_for_style_str(line[sign][0]).bgcolor)
        self.assertEqual("8a8a8a", style.get_attrs_for_style_str(
            next(s_ for s_, t in line if t.strip().isdigit())).color)  # número em cinza legível
        prefix = ui.diff_prefix(next(n for n, r in enumerate(ui.screen.rows()) if r.kind == "+"), 1)
        self.assertFalse(prefix[0][0])  # continuação: margem neutra
        self.assertEqual(ui.diff_margin() - 2, len(prefix[0][1]))
        self.assertEqual("class:diff.line.added", prefix[1][0])

    def test_background_reaches_the_right_border(self):
        ui = self.open_php()
        lines = text(ui.diff_text())
        width = ui.pane_width(DIFF)
        line = next(line for line in lines if "factory()" in line)
        self.assertEqual(width, get_cwidth(line))  # marca + margem + código + espaços até a borda


class LayoutTest(Base):
    def heights(self, ui):
        """Altura de cada painel da coluna da esquerda, desenhando a tela inteira do jeito que o terminal veria."""
        from prompt_toolkit.layout.mouse_handlers import MouseHandlers
        from prompt_toolkit.layout.screen import Screen as PtScreen, WritePosition
        screen = PtScreen()
        ui.app.layout.container.write_to_screen(screen, MouseHandlers(), WritePosition(0, 0, self.columns, self.rows),
                                                "", True, None)
        column = ["".join(screen.data_buffer[y][x].char for x in range(3)) for y in range(self.rows)]
        tops = [y for y, cell in enumerate(column) if cell.startswith("╭")]
        bottoms = [y for y, cell in enumerate(column) if cell.startswith("╰")]
        return [bottom - top + 1 for top, bottom in zip(tops, bottoms)]

    def test_left_column_is_25_45_30_of_the_height(self):
        for columns, rows in ((140, 40), (100, 30)):
            self.columns, self.rows = columns, rows
            ui = self.open("rich")
            heights = self.heights(ui)
            self.assertEqual(3, len(heights))
            total = sum(heights)
            for height, share in zip(heights, (0.25, 0.45, 0.30)):
                self.assertLessEqual(abs(height - total * share), 1, (columns, rows, heights))

    def test_heights_do_not_change_with_tab_pr_or_item_count(self):
        ui = self.open("rich")
        before = self.heights(ui)
        self.press(ui, "1", "]")
        ui.settle(force=True)
        self.assertEqual(before, self.heights(ui))
        ui.prs.items = [home.Item("o", "a", n, f"pr {n}", "u") for n in range(60)]
        self.assertEqual(before, self.heights(ui))

    def test_tabs_are_on_the_top_border_and_list_uses_every_line(self):
        ui = self.open()
        ui.prs.switch(2)
        self.assertNotIn("Locais", "".join(text(ui.prs_text())))
        self.assertIn(("class:tab.current", ui.prs.section.label), ui.title(PRS))

    def test_counters_on_bottom_border(self):
        ui = self.open("rich")
        self.assertEqual(" 1 de 2 ", "".join(t for _, t in ui.list_counter(FINDINGS)))
        self.press(ui, "j")
        self.assertEqual(" 2 de 2 ", "".join(t for _, t in ui.list_counter(FINDINGS)))
        self.assertRegex("".join(t for _, t in ui.list_counter(PRS)), r"^ 1 de \d+ $")
        files = "".join(t for _, t in ui.list_counter(FILES))
        self.assertRegex(files, r"^ \d+ de \d+ · \d+/\d+ lidos $")

    def test_footer_is_one_line_in_lazygit_format(self):
        for columns in (60, 100, 140):
            self.columns = columns
            ui = self.open("rich")
            parts = ui.keys_text()
            line = "".join(t for _, t in parts)
            self.assertNotIn("\n", line)
            self.assertLessEqual(get_cwidth(line), columns - 1, line)
            self.assertTrue(line.rstrip().endswith("Menu: ?"), line)  # o menu sempre aparece
            self.assertIn(("class:sep", " | "), parts)
            self.assertIn(("class:key", "a"), parts) if columns >= 100 else None
        self.assertIn("Aprovar: a", "".join(t for _, t in ui.keys_text()))

    def test_current_tab_always_visible_at_any_width(self):
        ui = self.open()
        ui.prs.sections = [Section(n, f"q{n}") for n in ("Direto", "Para mim", "Time", "Fila", "Meus", "Merge")] \
            + [home.LOCAL]
        for width in range(6, 50):
            for tab in range(len(ui.prs.sections)):
                ui.prs.tab = tab
                fragments = ui.tabs_line(width)
                current = [t for s, t in fragments if s == "class:tab.current"]
                self.assertEqual(1, len(current), (width, tab))
                self.assertLessEqual(get_cwidth("".join(t for _, t in fragments).rstrip()), width, (width, tab))


class DetailPaneTest(Base):
    def title(self, ui):
        return "".join(t for _, t in ui.title(DETAIL))

    def test_title_shows_how_to_toggle(self):
        ui = self.open("rich")
        self.assertEqual("[5]─Achado 01/02 & Conversa - Briefing", self.title(ui))
        self.assertIn(("class:tab.current", "Briefing"), ui.title(DETAIL))
        self.press(ui, "b", "b")
        self.assertIn(("class:tab.current", "Achado 01/02 & Conversa"), ui.title(DETAIL))

    def test_footer_says_when_there_is_more_text(self):
        self.rows = 30
        ui = self.open("rich")
        ui.pane_height = lambda pane: 5
        footer = "".join(t for _, t in ui.detail_footer())
        self.assertIn("↓ mais", footer)
        self.press(ui, "5", "j")
        self.assertIn("↑", "".join(t for _, t in ui.detail_footer()))
        ui.screen.detail_scroll = 10 ** 6
        ui.detail_text()  # prende a rolagem no fim
        self.assertNotIn("↓", "".join(t for _, t in ui.detail_footer()))


MD_REPLY = """## Onde o desconto entra

O desconto vem de **CouponDiscount** e é *sempre* aplicado em `apply_coupon()`, antes do frete.

- primeiro **valida** o cupom
- depois calcula `max(total - desconto, 0)`

```php
$total = max($total - $discount, 0);
```
"""


class MarkdownTest(Base):
    """As respostas da IA e os textos do briefing e dos achados aparecem formatados, sem a marcação crua."""

    def visible(self, lines):
        return ["".join(t for _, t, *_ in line) for line in lines]

    def chat(self, ui, reply=MD_REPLY):
        from review_ui import ThreadScreen
        import review_channel as channel
        context = {"kind": "finding", "fid": "f1"}
        sent = ui.tell({"type": "chat", "context": context, "text": "Onde **entra** o desconto?"})
        channel.send(ui.run / channel.TO_UI, {"type": "reply", "text": reply, "reply_to": sent["id"]})
        ui.changed()
        ui.push(ThreadScreen(ui, "chat", context, "Achado 01"))
        ui.close_input()
        return ui.top()

    def test_chat_reply_is_rendered_without_raw_markup(self):
        ui = self.open("rich")
        self.chat(ui)
        lines, _ = ui.body_lines()
        text = "\n".join(self.visible(lines))
        for raw in ("**", "`", "## ", "```"):
            self.assertNotIn(raw, text)
        for shown in ("Onde o desconto entra", "CouponDiscount", "apply_coupon()", "max(total - desconto, 0)",
                      "$total = max($total - $discount, 0);", "valida"):
            self.assertIn(shown, text)
        self.assertIn("Onde entra o desconto?", text)  # a pergunta do usuário também
        line = next(line for line in lines if "CouponDiscount" in "".join(t for _, t, *_ in line))
        chars = [(style, t) for style, t, *_ in line for _ in t]  # o ANSI vira um fragmento por caractere
        start = "".join(t for _, t, *_ in line).index("CouponDiscount")
        styles = {chars[n][0] for n in range(start, start + len("CouponDiscount"))}
        self.assertTrue(all("bold" in style for style in styles), styles)  # **negrito** virou negrito de verdade

    def test_reply_wraps_by_word_at_any_width(self):
        words = set(MD_REPLY.replace("`", " ").replace("*", " ").replace("#", " ").split())
        for columns in (50, 90, 140):
            self.columns = columns
            ui = self.open("rich")
            self.chat(ui)
            lines, _ = ui.body_lines()
            for line in self.visible(lines):
                self.assertLessEqual(get_cwidth(line), ui.width() + 2, line)
            prose = [line for line in self.visible(lines) if "aplicado" in line or "antes do" in line]
            for line in prose:
                for word in line.split():
                    self.assertTrue(word in words or not word.isalpha(), f"{columns}: palavra cortada {word!r}")

    def test_scroll_moves_over_rendered_lines(self):
        self.columns, self.rows = 60, 12
        ui = self.open("rich")
        screen = self.chat(ui, MD_REPLY * 4)
        lines, _ = ui.body_lines()
        screen.scroll = 0
        first = self.visible(lines)[0]
        ui.body_height = lambda: 6
        self.assertEqual(first, "".join(t for _, t in ui.body_text()).split("\n")[0])
        ui.scroll_by(5)
        top = "".join(t for _, t in ui.body_text()).split("\n")[0]
        self.assertEqual(self.visible(lines)[5], top)
        self.assertNotIn("**", top)

    def test_detail_pane_renders_markdown_of_finding(self):
        ui = self.open("rich")
        import review_channel as channel
        channel.send(ui.run / channel.TO_UI, {**ui_demo.FINDINGS[0], "rev": 2,
                                               "explanation": "O **cupom** ignora `min_value`."})
        ui.changed()
        ui.screen.mode = "finding"
        text = "\n".join(self.visible(ui.detail_lines()))
        self.assertIn("O cupom ignora min_value.", text)
        self.assertNotIn("**", text)

    def test_plain_or_styled_text_is_left_alone(self):
        from rich.text import Text
        from review.markdown import ReplyMarkdown, markdownify
        self.assertIsInstance(markdownify(Text("linha 1\nlinha 2 sem marcação")), Text)
        self.assertIsInstance(markdownify(Text("**aviso**", "yellow")), Text)  # a tela escolheu o estilo
        self.assertIsInstance(markdownify(Text("a * b * c")), Text)            # conta, não itálico
        self.assertIsInstance(markdownify(Text("use `gh`")), ReplyMarkdown)


class PrMetaPanesTest(Base):
    """Revisões no painel 1 e autor, checks e reviewers no topo do painel 5."""

    def detail(self, ui):
        return "\n".join("".join(t for _, t, *_ in line) for line in ui.detail_lines())

    def test_pr_row_shows_review_badges_and_author_when_it_fits(self):
        ui = self.open(focus=PRS)
        first, second = text(ui.prs_text())[:2]
        self.assertRegex(first, r"#1 pr 1 +✓2 !1 @x$")
        self.assertRegex(second, r"#2 pr 2 +@x$")  # sem revisões: só o autor
        styles = {t: s for s, t in ui.prs_text()}
        self.assertEqual("class:review.approved", styles["✓2"])
        self.assertEqual("class:review.changes", styles["!1"])
        with mock.patch.object(ui, "pane_width", lambda _pane: 30):  # estreito: o autor sai, o título fica
            narrow = text(ui.prs_text())[0]
        self.assertNotIn("@x", narrow)
        self.assertIn("✓2", narrow)

    def test_unanalyzed_summary_shows_author_checks_and_reviewers(self):
        ui = self.open(focus=PRS)
        detail = self.detail(ui)
        self.assertIn("Autor     @ana · feat/cupons → main", detail)
        self.assertIn("Checks    ✓ 1 passando", detail)
        self.assertIn("Reviewers ✓ bruno  ! carla  💬 eva  ○ davi", detail)

    def test_briefing_starts_with_the_same_block(self):
        ui = self.open("rich")
        self.assertEqual("briefing", ui.screen.mode)
        detail = self.detail(ui).lstrip()
        self.assertTrue(detail.startswith("Autor"), detail[:80])
        self.assertIn("Reviewers ✓ bruno", detail)
        self.assertIn(("view", ), [(kind, ) for kind, _ in self.fake.calls])  # só o view: o diff está na rodada
        self.assertNotIn("diff", [kind for kind, _ in self.fake.calls])

    def test_r_refetches_the_open_pr_and_keeps_its_data(self):
        ui = self.open(focus=PRS)
        before = len([c for c in self.fake.calls if c[0] == "view"])
        self.press(ui, "r")
        self.assertEqual(before + 1, len([c for c in self.fake.calls if c[0] == "view"]))
        self.assertIn("Reviewers ✓ bruno", self.detail(ui))  # antes, o r apagava e o painel ficava vazio

    def test_view_without_review_fields_hides_the_lines(self):
        ui = self.open(focus=PRS)
        key = ui.loaded[0]
        ui.previews[key]["view"] = {"author": {"login": "ana"}, "headRefName": "a", "baseRefName": "b"}
        ui.revision += 1
        detail = self.detail(ui)
        self.assertIn("Autor     @ana · a → b", detail)
        self.assertNotIn("Checks", detail)
        self.assertNotIn("Reviewers", detail)


class ReviewFlowTest(Base):
    """Card do achado na ordem de leitura, próximo passo, cópia, auto-avanço, arquivos lidos e cards inline."""

    def detail(self, ui):
        return "\n".join("".join(t for _, t, *_ in line) for line in ui.detail_lines())

    def test_finding_card_starts_with_proposed_comment_then_why_then_where(self):
        ui = self.open("rich")
        self.press(ui, "enter")
        detail = self.detail(ui)
        order = [detail.index(label) for label in ("Comentário proposto", "Problema", "Impacto", "Local")]
        self.assertEqual(sorted(order), order, detail[:600])
        title = detail.index(ui.screen.finding()["current"]["title"])
        self.assertLess(title, order[0])
        self.assertLess(order[0], 400)  # sem rolar: o comentário está nas primeiras linhas
        self.assertIn("Conversa", detail)  # embaixo do card, o histórico (vazio: as teclas para começar)

    def test_next_step_in_header(self):
        def step(ui):
            return "".join(t for _, t in ui.next_step())

        ui = self.open()
        self.assertEqual("Leia o diff ou aperte [a] para analisar", step(ui))
        self.assertIn(("class:step.key", "[a]"), ui.next_step())
        self.assertIn("Leia o diff", "".join(t for _, t in ui.header_text()))
        ui = self.open("rich")
        self.assertEqual("Faltam 2 achados para decidir ([a] aprovar · [d] descartar · [c] debater)", step(ui))
        self.press(ui, "a")  # f1 é bloqueante: abre a checagem
        ui.pop()
        self.press(ui, "j", "a")
        self.assertTrue(step(ui).startswith("Falta 1 achado para decidir"))
        self.press(ui, "k", "d")
        self.assertEqual("Tudo decidido · aperte [s] para revisar e enviar (1 comentário)", step(ui))

    def test_copy_formats(self):
        entry = {"current": {"title": "Cupom sem mínimo", "path": "app/A.php", "line": 12, "side": "RIGHT",
                             "explanation": "Aplica em qualquer valor.", "impact": "Desconto indevido.",
                             "comment": "Faltou o mínimo?\n\nVeja a regra."}}
        self.assertEqual("Faltou o mínimo?\n\nVeja a regra.", copying.comment_text(entry))
        self.assertEqual("**Cupom sem mínimo**\n`app/A.php:12`\n\n**Problema:** Aplica em qualquer valor.\n\n"
                         "**Impacto:** Desconto indevido.\n\n**Comentário proposto:**\n\n> Faltou o mínimo?\n>\n"
                         "> Veja a regra.", copying.finding_markdown(entry))
        self.assertEqual("app/A.php:10-12", copying.location_text("app/A.php", 12, 10))
        self.assertEqual("app/A.php:12", copying.location_text("app/A.php", 12))

    def test_y_and_big_y_copy_and_log_in_activity(self):
        copied = []
        with mock.patch.object(panes.copying, "copy", lambda text: copied.append(text) or "xclip"):
            ui = self.open("rich")
            self.press(ui, "y")
            self.assertEqual(copying.comment_text(ui.screen.finding()), copied[-1])
            self.assertIn("✓ Comentário copiado", "".join(text(ui.activity_text())))
            self.press(ui, "Y")
            self.assertTrue(copied[-1].startswith("**"))
            self.press(ui, "4")
            line, _, _ = ui.screen.cursor_spec()
            self.press(ui, "y")
            self.assertEqual(f"{F1_PATH}:{line}", copied[-1])
            self.press(ui, "V", "j")
            while len(ui.screen.selection()) < 2:
                self.press(ui, "j")
            self.press(ui, "y")  # com V, o trecho selecionado
            self.assertEqual("\n".join(r.text for r in ui.screen.selection()), copied[-1])
        with mock.patch.object(panes.copying, "copy", lambda text: None):
            self.press(ui, "escape", "3", "y")
            self.assertIn("sem programa de clipboard", ui.toast[0])

    def test_approve_and_discard_advance_to_next_pending(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "j", "a")  # aprova f2; o próximo pendente é o f1 (dá a volta)
        self.assertEqual("f1", screen.finding_fid)
        self.assertEqual(F1_PATH, screen.path())  # o diff foi junto
        self.press(ui, "enter", "d")  # na visão ampliada também
        self.assertEqual(("finding", DETAIL), (screen.mode, screen.focus))
        self.assertEqual("f1", screen.finding_fid)  # sem outro pendente, fica onde está

    def test_read_files_persist_and_show_progress(self):
        ui = self.open("rich")
        self.press(ui, "2")
        screen = ui.screen
        while screen.tree_rows()[screen.tree_pos()].kind != "file":
            self.press(ui, "j")
        path = screen.tree_rows()[screen.tree_pos()].key
        self.press(ui, " ")
        self.assertIn(path, ui.read_files)
        self.assertTrue(any(t == "✓" for _, t in ui.files_text()))
        total = len(screen.paths())
        self.assertIn(f" · 1/{total} lidos", "".join(t for _, t in ui.list_counter(FILES)))
        saved = ui.run / "read_files.json"
        self.assertEqual([path], store.read_json(saved, []))
        item = ui.prs.current()
        ui.read_files = set()
        ui.loaded = None
        ui.load(item)  # abrir a rodada de novo (como ao reabrir o review): lê do arquivo
        self.assertEqual({path}, ui.read_files)
        self.press(ui, "2")
        ui.screen.tree_key = path
        self.press(ui, " ")
        self.assertEqual(set(), ui.read_files)

    def test_inline_cards_skip_cursor_and_keep_line_mapping(self):
        ui = self.open("rich")
        screen = ui.screen
        self.press(ui, "4")
        rows = screen.rows()
        cards = [n for n, r in enumerate(rows) if r.kind == "card"]
        self.assertTrue(cards, "o f1 aparece embaixo da linha dele")
        card_text = "".join(t for _, t in rows[cards[0]].tokens)
        self.assertIn(screen.finding()["current"]["title"][:20], card_text)
        self.assertIn("│", card_text)
        # andar linha a linha nunca para num card e cada parada é uma linha de código de verdade
        self.press(ui, "home")
        seen = []
        for _ in range(len(rows)):
            self.assertNotEqual("card", screen.rows()[screen.diff_cursor].kind)
            seen.append(screen.diff_cursor)
            self.press(ui, "j")
        self.assertFalse(set(cards) & set(seen))
        # m logo depois do card comenta a linha de código certa
        anchor = cards[0] - 1
        screen.diff_cursor = anchor
        self.press(ui, "j")
        below = screen.rows()[screen.diff_cursor]
        self.assertNotEqual("card", below.kind)
        line, side, start = screen.cursor_spec()
        self.assertEqual(below.line(side), line)
        # V entre duas linhas com um card no meio: o intervalo é de linhas de código
        screen.diff_cursor = anchor
        self.press(ui, "V", "j")
        line2, side2, start2 = screen.cursor_spec()
        self.assertEqual((start2, line2), (rows[anchor].line(side2), below.line(side2)))
        self.press(ui, "m")
        self.assertEqual((line2, side2, start2), ui.top().spec)
        ui.cancel()
        ui.pop()
        # i esconde os cards e o cursor continua na mesma linha de código
        screen.anchor = None
        before = screen.rows()[screen.diff_cursor]
        self.press(ui, "i")
        self.assertFalse(any(r.kind == "card" for r in screen.rows()))
        self.assertIs(before, screen.rows()[screen.diff_cursor])
        self.press(ui, "i")
        self.assertIs(before, screen.rows()[screen.diff_cursor])

    def test_cards_do_not_break_wrap_or_width(self):
        ui = self.open("rich")
        width = ui.pane_width(DIFF)
        for row in ui.screen.rows():
            if row.kind == "card":
                self.assertEqual(width, sum(get_cwidth(t) for _, t in row.tokens))  # cortado: nunca quebra
        self.assertEqual([], ui.diff_prefix(next(n for n, r in enumerate(ui.screen.rows()) if r.kind == "card"), 0))


class CoversTest(unittest.TestCase):
    def test_range_and_side(self):
        added = panes.Row("+", new=10)
        removed = panes.Row("-", old=10)
        version = {"path": "x", "line": 10, "start_line": 8, "side": "RIGHT"}
        self.assertTrue(panes.covers(version, "x", added))
        self.assertFalse(panes.covers(version, "x", removed))
        self.assertTrue(panes.covers({**version, "side": "LEFT"}, "x", removed))
        self.assertFalse(panes.covers(version, "y", added))


if __name__ == "__main__":
    unittest.main()
