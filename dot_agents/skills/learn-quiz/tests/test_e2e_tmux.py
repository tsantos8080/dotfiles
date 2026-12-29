"""Ponta a ponta: painel real do tmux, teclas de verdade, agente simulado pelos comandos.

Roda numa sessão do tmux separada e oculta (não mexe na janela do usuário) e
com o estado numa pasta temporária. Pulado sem tmux ou sem uv.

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

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
# Na fonte do chezmoi o comando se chama executable_quiz.py; instalado, quiz.py.
QUIZ = next(p for p in (SCRIPTS / "quiz.py", SCRIPTS / "executable_quiz.py") if p.exists())
TMUX_SESSION = "task-quiz-e2e"
sys.path.insert(0, str(SCRIPTS))

import quiz_channel  # noqa: E402


@unittest.skipUnless(shutil.which("tmux") and shutil.which("uv"), "precisa de tmux e uv")
class PanelFlowTest(unittest.TestCase):
    def setUp(self):
        state = tempfile.mkdtemp(prefix="task-quiz-e2e-")
        self.env = {**os.environ, "TASK_QUIZ_STATE": state}
        out = self.quiz("start", "--session", "e2e", "--key", "PTB-0", "--mode", "quick", "--no-ui")
        self.run_dir = Path(out.splitlines()[0].removeprefix("run: "))
        subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], capture_output=True)
        subprocess.run(["tmux", "new-session", "-d", "-s", TMUX_SESSION, "-x", "90", "-y", "50",
                        f"TASK_QUIZ_STATE={state} {QUIZ} ui --dir {self.run_dir}"], check=True)
        time.sleep(2.5)

    def tearDown(self):
        subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], capture_output=True)

    def quiz(self, *args, message=None) -> str:
        proc = subprocess.run([str(QUIZ), *args], input=json.dumps(message) if message else "",
                              capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def turn(self, message, *, then) -> list[dict]:
        """Faz o papel do agente: `turn` com a mensagem; enquanto ele espera, `then` age no painel."""
        proc = subprocess.Popen([str(QUIZ), "turn", "--session", "e2e", "--timeout", "20"], env=self.env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        proc.stdin.write(json.dumps(message))
        proc.stdin.close()
        time.sleep(1.2)
        then()
        with proc.stdout:
            out = proc.stdout.read()
        proc.wait(10)
        return [json.loads(line) for line in out.splitlines()]

    def keys(self, *keys, literal=False):
        for key in keys:
            subprocess.run(["tmux", "send-keys", "-t", TMUX_SESSION, *(["-l"] if literal else []), key], check=True)
            time.sleep(0.3)

    def screen(self) -> str:
        return subprocess.run(["tmux", "capture-pane", "-p", "-t", TMUX_SESSION, "-S", "-200"],
                              capture_output=True, text=True).stdout

    def question(self, qid, number, **extra):
        return {"type": "question", "qid": qid, "number": number, "total": 3, "dimension": "Riscos",
                "text": f"Pergunta {qid}?", "hint": f"dica de {qid}", **extra}

    def test_full_round(self):
        def hint_and_two_lines():
            self.keys("C-t")
            self.keys("primeira linha", literal=True)
            self.keys("M-Enter")  # alt+enter: o terminal manda Esc e Enter juntos
            self.keys("segunda linha", literal=True)
            self.keys("Enter")

        answer = self.turn(self.question("q1", 1), then=hint_and_two_lines)[-1]
        self.assertEqual(answer["type"], "answer")
        self.assertEqual(answer["text"], "primeira linha\nsegunda linha")
        self.assertEqual(answer["assist"], "hint")

        partial = {"type": "feedback", "answer_id": answer["id"], "verdict": "partial",
                   "summary": "faltou um ponto", "evidence": [{"label": "fonte A"}],
                   "next": self.question("q2", 2)}
        def ask_doubt():
            # Desistir da dúvida com esc volta ao menu do feedback, sem encerrar.
            self.keys("e", "p", "Escape", "p")
            self.keys("como assim gera débito?", literal=True)
            self.keys("Enter")

        doubt = self.turn(partial, then=ask_doubt)[-1]
        self.assertEqual(doubt["type"], "ask")
        self.assertEqual(doubt["text"], "como assim gera débito?")

        reply = {"type": "reply", "text": "a postagem cobra o frete na carteira"}
        pager = {}
        def history_then_retry():
            self.keys("C-o")
            time.sleep(0.8)
            pager["screen"] = self.screen()
            self.keys("g")  # topo do histórico
            time.sleep(0.3)
            pager["top"] = self.screen()
            self.keys("q")
            time.sleep(0.5)
            self.keys("r")

        retry = self.turn(reply, then=history_then_retry)[-1]
        self.assertEqual(retry["type"], "retry")
        self.assertIn("histórico do quiz", pager["screen"])
        self.assertRegex(pager["screen"], r"resposta\n  a postagem cobra o frete na carteira")
        self.assertIn("01/03  Riscos", pager["top"])
        self.assertRegex(pager["top"], r"dica +dica de q1")
        self.assertNotIn("Pergunta q2?", pager["screen"] + pager["top"], "q2 não foi aberta")

        # O agente refaz o envio do mesmo feedback antes da pergunta de revisão:
        # a interface não pode mostrá-lo de novo.
        quiz_channel.send(self.run_dir / quiz_channel.TO_UI, {**partial, "reply_to": answer["id"]})
        review = self.question("q1b", 2, kind="retry", about="q1")
        skip = self.turn(review, then=lambda: self.keys("C-s"))[-1]
        self.assertEqual(skip["type"], "skip")
        self.assertEqual(skip["assist"], "after_feedback")

        last = {"type": "feedback", "answer_id": skip["id"], "verdict": "not_recalled",
                "summary": "era X", "last": True}
        self.assertEqual(self.turn(last, then=lambda: self.keys("Enter"))[-1]["type"], "next")

        out = self.quiz("turn", "--session", "e2e", message={
            "type": "end", "diagnosis": {"gaps": [{"impact": "alto", "affects": "executar", "text": "lacuna X"}]}})
        self.assertIn("histórico", out)
        time.sleep(1.2)

        screen = self.screen()
        self.assertRegex(screen, r"dica +dica de q1")
        self.assertRegex(screen, r"fonte +fonte A")
        self.assertRegex(screen, r"sua resposta\n│ primeira linha\n│ segunda linha")
        self.assertRegex(screen, r"sua pergunta\n│ como assim gera débito\?")
        self.assertRegex(screen, r"resposta\n  a postagem cobra o frete na carteira")
        self.assertNotIn("sem resposta", screen, "q2 veio embutida e nunca foi aberta")
        self.assertIn("1 dúvida tirada", screen)
        self.assertEqual(screen.count("faltou um ponto"), 1)
        self.assertIn("02/03  Riscos · revisão", screen)
        self.assertIn("Diagnóstico · PTB-0", screen)
        self.assertIn("1 com dica · 1 depois do feedback", screen)
        self.assertIn("Espera pelo agente: mediana", screen)

        self.keys("q")
        time.sleep(0.8)
        alive = subprocess.run(["tmux", "has-session", "-t", TMUX_SESSION], capture_output=True)
        self.assertNotEqual(alive.returncode, 0, "o painel devia fechar com q")

    def test_resume_after_the_panel_dies(self):
        def answer_it():
            self.keys("resposta", literal=True)
            self.keys("Enter")

        answer = self.turn(self.question("q1", 1), then=answer_it)[-1]
        self.quiz("turn", "--session", "e2e", "--timeout", "1", message={
            "type": "feedback", "answer_id": answer["id"], "verdict": "correct", "summary": "isso"})
        subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], check=True)
        time.sleep(0.8)
        self.assertEqual(subprocess.run(["pgrep", "-f", f"ui --dir {self.run_dir}"],
                                        capture_output=True).returncode, 1, "sobrou processo da interface")

        out = self.quiz("start", "--session", "e2e-2", "--key", "PTB-0", "--resume", str(self.run_dir), "--no-ui")
        self.assertIn(str(self.run_dir), out)
        status = json.loads(self.quiz("status", "--session", "e2e-2"))
        self.assertEqual(status["waiting_for"], "user")
        self.assertEqual(status["questions"][0]["verdict"], "correct")

        subprocess.run(["tmux", "new-session", "-d", "-s", TMUX_SESSION, "-x", "90", "-y", "30",
                        f"TASK_QUIZ_STATE={self.env['TASK_QUIZ_STATE']} {QUIZ} ui --dir {self.run_dir}"], check=True)
        time.sleep(2.5)
        screen = self.screen()
        self.assertIn("retomando a rodada", screen)
        self.assertIn("01 ✓ Correto", screen)
        # O feedback volta com as ações, e o agente novo não acorda com o "closed" antigo.
        self.assertIn("enter próxima", screen)
        events = self.turn({"type": "question", "qid": "q2", "number": 2, "total": 3, "text": "Q2?"},
                           then=lambda: self.keys("Enter"))
        self.assertEqual([e["type"] for e in events], ["next"])


if __name__ == "__main__":
    unittest.main()
