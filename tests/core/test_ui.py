"""Testes do painel sem tmux: desenha cada tela em várias larguras e confere o que sai.

  cd ~/.agents/skills/assist-review
  PYTHONDONTWRITEBYTECODE=1 uv run -q --with rich --with prompt_toolkit \\
    python -m unittest tests.test_ui -v

Dados fictícios de tests/ui_demo.py. O teclado é simulado chamando on_key; o
canal é o de verdade, numa pasta temporária.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
os.environ["PR_REVIEW_STATE"] = tempfile.mkdtemp(prefix="pr-review-ui-")
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

from prompt_toolkit.application import create_app_session  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402
from prompt_toolkit.utils import get_cwidth  # noqa: E402

import review_channel as channel  # noqa: E402
import review_store as store  # noqa: E402
import review_ui as ui_module  # noqa: E402
import ui_demo  # noqa: E402

WIDTHS = (34, 60, 120)


class PanelTest(unittest.TestCase):
    def setUp(self):
        self.pipe = create_pipe_input()
        self.session = create_app_session(input=self.pipe.__enter__(), output=DummyOutput())
        self.session.__enter__()

    def tearDown(self):
        self.session.__exit__(None, None, None)
        self.pipe.__exit__(None, None, None)

    def open(self, scenario: str = "rich", columns: int = 80, rows: int = 40, **meta):
        run = ui_demo.build(scenario)
        if meta:
            store.update_meta(run, **meta)
        ui = ui_module.ReviewUi(run)
        ui.columns = lambda: self.columns
        ui.rows = lambda: rows
        self.columns = columns
        ui.boot()
        return ui

    def press(self, ui, *keys):
        for key in keys:
            ui.on_key(SimpleNamespace(key=key))

    @staticmethod
    def lines(ui) -> list[list]:
        return ui.body_lines()[0]

    def text(self, ui) -> str:
        return "\n".join("".join(t for _, t, *_ in line) for line in self.lines(ui))

    def assert_screen_is_clean(self, ui, label: str):
        """Cabe na largura, não corta texto em silêncio e não usa cinza escuro para texto."""
        for width in WIDTHS:
            self.columns = width
            ui.revision += 1
            for number, line in enumerate(self.lines(ui), 1):
                text = "".join(t for _, t, *_ in line)
                self.assertLessEqual(get_cwidth(text), ui.width() + 2, f"{label} @{width}, linha {number}: {text!r}")
                self.assertNotIn("…", text, f"{label} @{width}: texto cortado na linha {number}: {text!r}")
                for style, fragment, *_ in line:
                    if "ansibrightblack" in style and fragment.strip(" ─·"):
                        self.fail(f"{label} @{width}: texto em cinza escuro: {fragment!r}")

    def events(self, ui) -> list[dict]:
        return store.read_jsonl(ui.run / channel.TO_AGENT)

    # --- desenho -------------------------------------------------------------------

    def test_every_screen_fits_narrow_and_wide_panes(self):
        ui = self.open()
        screens = [ui.top(), ui_module.DetailsScreen(ui), ui_module.FilesScreen(ui), ui_module.SummaryScreen(ui),
                   ui_module.ThreadScreen(ui, "chat", {"kind": "finding", "fid": "f1"}, "Achado 01"),
                   ui_module.ThreadScreen(ui, "perspective", {"kind": "finding", "fid": "f1"}, "Achado 01"),
                   ui_module.EvidenceScreen(ui, "f1", "01/02"), ui_module.VersionsScreen(ui, "f1"),
                   ui_module.FileScreen(ui, list(ui.index), 0), ui_module.QuitScreen(ui)]
        screens += [ui_module.FindingScreen(ui, n) for n in range(2)]
        for screen in screens:
            ui.stack.append(screen)
            self.assert_screen_is_clean(ui, type(screen).__name__)
            ui.stack.pop()

    def test_overview_shows_summary_and_details_keep_the_sources(self):
        ui = self.open()
        home = self.text(ui)
        self.assertIn("24 arquivos · +60 −23 · 2 achados · 1 nit oculto", home)
        self.assertIn("✓ PHPStan", home)
        self.assertIn("! 3 limitações", home)
        self.assertIn("~ Cupom de frete grátis segue a mesma regra", home)
        self.assertNotIn("PAY-4210, critério 1", home, "a fonte de cada regra fica nos detalhes")
        self.assertNotIn("Não rodei os testes localmente", home)
        self.press(ui, "v")
        details = self.text(ui)
        self.assertIn("PAY-4210, critério 1", details)
        self.assertIn("Não rodei os testes localmente", details)
        self.assertIn("412 testes", details)

    def test_finding_shows_what_is_needed_to_decide(self):
        ui = self.open()
        self.press(ui, "c-m")
        text = self.text(ui)
        for expected in ("○ Pendente", "severidade alta", "bloqueante", "Cupom de frete grátis fica fora do limite",
                         "ApplyCouponDiscountToCartTotalAction.php:9-10", "Problema", "Cenário", "Impacto",
                         "Depende de", "Comentário sugerido", "humanizado ✓"):
            self.assertIn(expected, text)
        self.assertNotIn("CartTotalsDTO.php:41", text, "evidências ficam na tela própria")
        self.press(ui, "v")
        self.assertIn("CartTotalsDTO.php:41", self.text(ui))

    def test_secondary_keys_collapse_in_short_panes(self):
        ui = self.open(rows=12)
        keys = "".join(t for _, t in ui.keys_text())
        self.assertIn("? atalhos", keys)
        self.assertNotIn("\n", keys)
        self.press(ui, "?")
        self.assertIn("q sair", "".join(t for _, t in ui.keys_text()))

    def test_long_conversation_opens_at_the_end(self):
        ui = self.open(rows=20)
        self.press(ui, "c-m", "c")
        self.assertIsNotNone(ui.input, "a conversa abre com o campo de texto")
        lines = self.lines(ui)
        screen = ui.top()
        start = ui.offset(screen, len(lines), 10)
        self.assertEqual(start, len(lines) - 10)

    # --- decisões e publicação ------------------------------------------------------------

    def test_blocking_finding_asks_for_an_explanation_before_approving(self):
        ui = self.open()
        self.press(ui, "c-m", "a")
        self.assertIsInstance(ui.top(), ui_module.CheckScreen)
        self.assertNotIn("decide", [e["type"] for e in self.events(ui)])
        ui.cancel()
        self.press(ui, "right", "a")
        decided = [e for e in self.events(ui) if e["type"] == "decide"]
        self.assertEqual([(e["fid"], e["decision"]) for e in decided], [("f2", "accept")])

    def test_publishing_needs_the_typed_word(self):
        ui = self.open()
        summary = ui_module.SummaryScreen(ui)
        ui.push(summary)
        plan = {"plan_id": "p-ui", "event": "PENDING", "repo": "loja-ficticia/carrinho", "number": 482,
                "head": "9f8e7d6", "blocked": [], "warnings": [],
                "items": [{"n": 1, "target": "inline", "path": "a.php", "line": 3, "side": "RIGHT", "body": "x"},
                          {"n": 2, "target": "body", "body": "y"}]}
        screen = ui_module.PlanScreen(ui, plan, summary)
        ui.push(screen)
        self.assertIsNotNone(ui.input, "o plano abre já pedindo a palavra")
        screen.typed("sim")
        screen.typed("-1")
        self.assertNotIn("publish_confirm", [e["type"] for e in self.events(ui)])
        self.assertIn("digite exatamente enviar", ui.toast[0])
        screen.typed("enviar")
        confirm = [e for e in self.events(ui) if e["type"] == "publish_confirm"]
        self.assertEqual([(c["typed"], c["exclude"]) for c in confirm], [("enviar", [1])])

    def test_blocked_plan_has_no_confirmation(self):
        ui = self.open()
        plan = {"plan_id": "p-b", "event": "PENDING", "repo": "r", "number": 1, "head": "a", "warnings": [],
                "blocked": ["o PR mudou desde a análise"], "items": []}
        ui.push(ui_module.PlanScreen(ui, plan, None))
        self.assertIsNone(ui.input)
        self.assertIn("o PR mudou desde a análise", self.text(ui))
        self.assertIn("Nada foi enviado.", self.text(ui))

    def test_own_pr_cannot_be_approved_and_options_say_what_they_do(self):
        ui = self.open(own=True)
        self.press(ui, "s")
        text = self.text(ui)
        self.assertNotIn("Aprovar o PR", text)
        self.assertIn("Salvar como review pendente", text)
        self.assertIn("Sair sem publicar", text)
        ui = self.open(own=False)
        self.press(ui, "s")
        self.assertIn("Approve no GitHub, não os achados", self.text(ui))

    def test_review_without_findings_can_finish(self):
        ui = self.open("empty")
        self.assertIn("nenhum achado relevante", self.text(ui))
        self.press(ui, "c-m")
        self.assertIn("Zero achados é um resultado válido", self.text(ui))
        self.press(ui, "s", "x")
        self.assertIsInstance(ui.top(), ui_module.QuitScreen)
        self.press(ui, "q")
        self.assertEqual(self.events(ui)[-1]["type"], "quit")


if __name__ == "__main__":
    unittest.main()
