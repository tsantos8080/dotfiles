"""Ponta a ponta: painel real do tmux, teclas de verdade, agente simulado pelos comandos.

Roda numa sessão do tmux separada e oculta (não mexe na janela do usuário),
com o estado numa pasta temporária e o `gh` falso. Pulado sem tmux ou sem uv.

  PYTHONDONTWRITEBYTECODE=1 uv run -q --with rich --with prompt_toolkit \\
    python -m unittest discover -s tests -p 'test_e2e*' -v
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
# Na fonte do chezmoi os executáveis têm o prefixo executable_.
REVIEW = next(p for p in (SCRIPTS / "review.py", SCRIPTS / "executable_review.py") if p.exists())
FAKE_GH = next(p for p in (HERE / "fake_gh.py", HERE / "executable_fake_gh.py") if p.exists())
TMUX_SESSION = "pr-review-e2e"

STATE = tempfile.mkdtemp(prefix="pr-review-e2e-")
os.environ["PR_REVIEW_STATE"] = STATE
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import review_channel as channel  # noqa: E402
import review_diff  # noqa: E402
import review_store as store  # noqa: E402
from test_review import DIFF, FINDING, PR  # noqa: E402


@unittest.skipUnless(shutil.which("tmux") and shutil.which("uv"), "precisa de tmux e uv")
class PanelFlowTest(unittest.TestCase):
    def setUp(self):
        self.gh_state = Path(tempfile.mkstemp(suffix=".json")[1])
        self.gh_state.write_text(json.dumps({"viewer": "eu", "head": PR["head"]}))
        self.env = {**os.environ, "PR_REVIEW_STATE": STATE, "PR_REVIEW_GH": str(FAKE_GH),
                    "FAKE_GH_STATE": str(self.gh_state)}
        self.session = f"e2e-{channel.new_id()[:6]}"
        self.run_dir = store.create_run(dict(PR), "padrão", self.session)
        store.write_json(self.run_dir / "diff.json", review_diff.parse(DIFF))
        subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], capture_output=True)
        subprocess.run(["tmux", "new-session", "-d", "-s", TMUX_SESSION, "-x", "100", "-y", "60",
                        f"PR_REVIEW_STATE={STATE} {REVIEW} ui --dir {self.run_dir}"], check=True)
        time.sleep(2.5)

    def tearDown(self):
        subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], capture_output=True)

    def review(self, *args, stdin="") -> str:
        proc = subprocess.run([str(REVIEW), *args, "--session", self.session], input=stdin,
                              capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def turn(self, messages, *, then, timeout: int = 25) -> list[dict]:
        """Faz o papel do agente: `turn` com as mensagens; enquanto ele espera, `then` age no painel."""
        proc = subprocess.Popen([str(REVIEW), "turn", "--session", self.session, "--timeout", str(timeout)],
                                env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        proc.stdin.write("\n".join(json.dumps(m) for m in messages))
        proc.stdin.close()
        time.sleep(1.5)
        then()
        out = proc.stdout.read()
        err = proc.stderr.read()
        proc.stdout.close()
        proc.stderr.close()
        proc.wait(10)
        self.assertEqual(proc.returncode, 0, err)
        return [json.loads(line) for line in out.splitlines() if line.strip()]

    def keys(self, *keys, pause=0.6):
        for key in keys:
            subprocess.run(["tmux", "send-keys", "-t", TMUX_SESSION, key], check=True)
            time.sleep(pause)

    def text(self, value, pause=0.6):
        subprocess.run(["tmux", "send-keys", "-t", TMUX_SESSION, "-l", value], check=True)
        time.sleep(pause)

    def wait_for(self, text: str, timeout: float = 15) -> None:
        """Espera o texto aparecer no painel: tecla mandada antes disso fica no buffer do terminal."""
        deadline = time.monotonic() + timeout
        while text not in self.screen():
            if time.monotonic() > deadline:
                self.fail(f"não apareceu: {text!r}\n{self.screen()[-2000:]}")
            time.sleep(0.3)

    def screen(self) -> str:
        return subprocess.run(["tmux", "capture-pane", "-p", "-S", "-300", "-t", TMUX_SESSION],
                              capture_output=True, text=True).stdout

    def test_full_review_flow(self):
        briefing = {"type": "briefing", "title": "Novos cupons", "goal": "Aceitar mais cupons.",
                    "solution": "Tabela de descontos.",
                    "rules": [{"text": "Total nunca negativo", "basis": "inferred"}]}
        nit = {**FINDING, "fid": "f2", "rev": 1, "severity": "nit", "title": "Nome da variável", "line": 22}
        seen = {}

        # Visão geral, achado, aprovar, editar e abrir a conversa.
        def first():
            self.wait_for("1 nit oculto")
            self.assertIn("assist-review / #1", self.screen())
            self.keys("Enter")
            self.wait_for("severidade média")
            seen["finding"] = self.screen()
            self.keys("a", "e")
            self.text(" Pode ser?")
            self.keys("Enter", "c")
            self.text("Mas o cupom nunca passa de 10?")
            self.keys("Enter")

        events = self.turn([briefing, {**FINDING, "blocking": False}, nit], then=first)
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds, ["decide", "edit", "chat"], events)
        self.assertEqual(events[1]["comment"], FINDING["comment"] + " Pode ser?")
        self.assertIn("Desconto pode deixar total negativo", seen["finding"])
        self.assertIn("pantry.py:24", seen["finding"])

        # Resposta da IA com o achado reavaliado; voltar e pedir a publicação.
        def second():
            self.wait_for("Não: um pedido de R$ 4")
            self.wait_for("achado atualizado")
            self.keys("Escape", pause=1.2)
            self.keys("s", "Enter")

        events = self.turn([{**FINDING, "rev": 2, "severity": "low", "note": "severidade reavaliada"},
                            {"type": "reply", "text": "Não: um pedido de R$ 4 com PADARIA10 fica negativo."}],
                           then=second)
        self.assertEqual([e["type"] for e in events], ["publish_request"], self.screen()[-2500:])
        status = json.loads(self.review("status"))
        self.assertEqual(status["findings"][0]["status"], "pending")
        self.assertTrue(status["findings"][0]["invalidated"])

        # O achado mudou depois de aprovado: nada aprovado, o plano avisa e não há o que enviar.
        plan = json.loads(self.review("preflight"))
        self.assertTrue(any("nada a enviar" in w for w in plan["warnings"]))

        def third():
            self.wait_for("nada a enviar")
            self.keys("c")  # sai do resumo e volta ao achado
            self.wait_for("Aprovação invalidada")
            self.keys("a")  # aprova a versão nova
            self.keys("s", "Enter")

        events = self.turn([{"type": "publish_plan", "plan_id": plan["plan_id"]}], then=third)
        self.assertEqual([e["type"] for e in events], ["decide", "publish_request"], events)

        plan = json.loads(self.review("preflight"))
        self.assertEqual([i["target"] for i in plan["items"]], ["inline"])

        def fourth():
            self.wait_for("Digite enviar")
            self.text("sim")
            self.keys("Enter")
            self.wait_for("digite exatamente enviar")
            self.text("enviar")
            self.keys("Enter")

        events = self.turn([{"type": "publish_plan", "plan_id": plan["plan_id"]}], then=fourth)
        self.assertEqual([e["type"] for e in events], ["publish_confirm"], events)
        result = json.loads(self.review("publish", "--plan", plan["plan_id"]))
        self.assertTrue(result["ok"], result)

        def fifth():
            self.wait_for("review pendente criada")
            self.keys("c", "Escape", pause=1.2)
            self.keys("q", "q")

        events = self.turn([{"type": "publish_result", "plan_id": plan["plan_id"]}], then=fifth)
        self.assertEqual([e["type"] for e in events], ["quit"], events)

        self.turn([{"type": "end", "diagnosis": {"status": "concluído", "analyzed": ["apply_coupon"],
                                                 "learned": ["dict.get com padrão"]}}], then=lambda: None)
        self.wait_for("Review concluído")
        self.keys("q", pause=1.5)
        events = store.read_jsonl(self.run_dir / channel.TO_AGENT)
        self.assertEqual(events[-1]["type"], "closed")
        self.assertEqual(json.loads(self.gh_state.read_text())["pending"]["comments"][0]["line"], 24)
        self.assert_no_orphans()

    def test_no_findings_browse_own_comment_and_cancel(self):
        """Sem achados: navegar pelo arquivo, conversar sobre um trecho, comentar e cancelar o envio."""
        def browse():
            self.wait_for("nenhum achado relevante")
            self.keys("Enter", "f")
            self.wait_for("enter abrir")
            self.keys("Enter")
            self.wait_for("Linhas comentáveis")
            self.keys("c")
            self.text("R22-24")
            self.keys("Enter")
            self.text("Por que um dicionário aqui?")
            self.keys("Enter")

        events = self.turn([{"type": "briefing", "title": "Sem achados"}], then=browse)
        self.assertEqual(events[-1]["type"], "chat", events)
        self.assertEqual(events[-1]["context"], {"kind": "code", "path": "src/pantry.py", "line": 24,
                                                 "side": "RIGHT", "start_line": 22})

        def comment_and_publish():
            self.wait_for("Para mapear")
            self.keys("Escape", pause=1.2)
            self.keys("m")
            self.text("L21")
            self.keys("Enter", "Enter")  # trecho, título vazio
            self.text("Boa troca do if por um dicionário")
            self.keys("Enter")
            self.wait_for("comentário seu criado e aprovado")
            self.keys("s", "Enter")

        events = self.turn([{"type": "reply", "text": "Para mapear cupom e desconto num lugar só."}],
                           then=comment_and_publish)
        self.assertEqual([e["type"] for e in events], ["create", "publish_request"], events)
        self.assertEqual((events[0]["line"], events[0]["side"]), (21, "LEFT"))
        plan = json.loads(self.review("preflight"))
        self.assertEqual([i["body"] for i in plan["items"]], ["Boa troca do if por um dicionário"])

        def cancel():
            self.wait_for("Digite enviar")
            self.keys("Escape", pause=1.2)
            self.wait_for("cancelado · nada foi enviado")
            self.keys("x", "q")

        events = self.turn([{"type": "publish_plan", "plan_id": plan["plan_id"]}], then=cancel)
        self.assertEqual([e["type"] for e in events], ["quit"], events)
        self.assertNotIn("publish_confirm", [e["type"] for e in store.read_jsonl(self.run_dir / channel.TO_AGENT)])
        self.assertNotIn("pending", json.loads(self.gh_state.read_text()))
        self.turn([{"type": "end", "diagnosis": {"status": "concluído"}}], then=lambda: None)
        self.wait_for("Nada publicado")
        self.keys("q", pause=1.5)
        self.assert_no_orphans()

    def test_narrow_pane_and_resize_keep_the_screen_usable(self):
        """Pane estreito e baixo: cabeçalho e atalhos à vista; ao alargar, a mesma tela se redesenha."""
        subprocess.run(["tmux", "resize-window", "-t", TMUX_SESSION, "-x", "40", "-y", "14"], check=True)
        finding = {**FINDING, "blocking": False,
                   "explanation": "Um texto longo de explicação que precisa quebrar em várias linhas " * 4}

        def narrow():
            self.wait_for("? atalhos")
            self.keys("Enter")
            self.wait_for("pantry.py:24")
            screen = self.screen()
            self.assertIn("assist-review / #1", screen)
            self.assertIn("a aprovar", screen)
            self.assertTrue(all(len(line) <= 40 for line in screen.splitlines()), screen)
            self.assertNotIn("…", screen)
            subprocess.run(["tmux", "resize-window", "-t", TMUX_SESSION, "-x", "100", "-y", "40"], check=True)
            self.wait_for("v evidências")
            self.assertIn("Desconto pode deixar total negativo", self.screen())
            self.keys("d")

        # Descartar só registra (não acorda o agente): o turn termina por tempo e o registro tem a decisão.
        self.turn([{"type": "briefing", "title": "Estreito"}, finding], then=narrow, timeout=5)
        decided = [e for e in store.read_jsonl(self.run_dir / channel.TO_AGENT) if e["type"] == "decide"]
        self.assertEqual([e["decision"] for e in decided], ["discard"])

    def test_closing_the_pane_is_noticed_and_leaves_no_process(self):
        def close():
            subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], capture_output=True)

        events = self.turn([{"type": "briefing", "title": "x"}], then=close)
        self.assertEqual(events[-1]["type"], "closed")
        self.assert_no_orphans()

    def assert_no_orphans(self):
        time.sleep(0.5)
        procs = subprocess.run(["pgrep", "-f", f"ui --dir {self.run_dir}"], capture_output=True, text=True)
        self.assertEqual(procs.stdout.strip(), "", "processo do painel ficou órfão")


if __name__ == "__main__":
    unittest.main()
