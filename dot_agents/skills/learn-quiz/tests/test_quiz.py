"""Testes das partes determinísticas do /learn-quiz: canal, persistência, layout e diagnóstico.

Rodar (da pasta da skill):
  uv run -q --with rich --with prompt_toolkit python -m unittest discover -s tests -v

A avaliação semântica não entra aqui: ela é feita pelo agente e se valida com
os cenários de references/scenarios.md.
"""

import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
os.environ["TASK_QUIZ_STATE"] = tempfile.mkdtemp(prefix="task-quiz-test-")

import quiz_channel as channel  # noqa: E402
import quiz_store as store  # noqa: E402

# Na fonte do chezmoi o comando se chama executable_quiz.py; instalado, quiz.py.
QUIZ = next(p for p in (SCRIPTS / "quiz.py", SCRIPTS / "executable_quiz.py") if p.exists())
spec = importlib.util.spec_from_file_location("quiz_cli", QUIZ)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class ChannelTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "ch.jsonl"

    def test_repeated_question_is_delivered_once(self):
        channel.send(self.path, {"type": "question", "qid": "q1", "text": "a"})
        channel.send(self.path, {"type": "question", "qid": "q1", "text": "a"})
        self.assertEqual(len(channel.Reader(self.path).read()), 1)

    def test_feedback_key_follows_the_answer(self):
        first = channel.send(self.path, {"type": "feedback", "answer_id": "x", "verdict": "correct"})
        self.assertEqual(first["key"], "feedback:x")

    def test_line_without_newline_waits_for_the_writer(self):
        channel.send(self.path, {"type": "notice"})
        with open(self.path, "a") as fh:
            fh.write('{"type": "notice", "id": "half"')
        reader = channel.Reader(self.path)
        self.assertEqual(len(reader.read()), 1)
        with open(self.path, "a") as fh:
            fh.write("}\n")
        self.assertEqual([m["id"] for m in reader.read()], ["half"])

    def test_reader_state_survives_between_commands(self):
        channel.send(self.path, {"type": "answer", "qid": "q1"})
        first = channel.Reader(self.path)
        first.read()
        channel.send(self.path, {"type": "answer", "qid": "q2"})
        state = first.state()
        resumed = channel.Reader(self.path, state["offset"], state["seen"])
        self.assertEqual([m["qid"] for m in resumed.read()], ["q2"])

    def test_file_is_private(self):
        channel.send(self.path, {"type": "notice"})
        self.assertEqual(mode(self.path), 0o600)

    def test_lines_without_key_are_all_kept(self):
        for value in (1, 2, 3):
            store.append_jsonl(self.path, {"ms": value})
        self.assertEqual(len(store.read_jsonl(self.path)), 3)


class StoreTest(unittest.TestCase):
    def new_run(self, key="PTB-1", session="sessao-a"):
        return store.create_run(key, "padrão", session)

    def ui(self, run, message):
        return channel.send(run / channel.TO_UI, message)

    def user(self, run, message):
        return channel.send(run / channel.TO_AGENT, message)

    def question(self, qid, **extra):
        return {"type": "question", "qid": qid, "number": 1, "total": 3, "text": "?", "dimension": "Riscos",
                **extra}

    def test_folders_and_files_are_private(self):
        run = self.new_run()
        for folder in (store.STATE_ROOT, store.STATE_ROOT / "runs", run):
            self.assertEqual(mode(folder), 0o700, folder)
        self.assertEqual(mode(run / "meta.json"), 0o600)

    def test_each_session_has_its_own_run(self):
        first = self.new_run(session="sessao-a")
        second = self.new_run(session="sessao-b")
        self.assertEqual(store.session_run("sessao-a"), first)
        self.assertEqual(store.session_run("sessao-b"), second)
        self.assertNotEqual(first, second)

    def test_waiting_for_follows_the_conversation(self):
        run = self.new_run()
        self.assertEqual(store.summarize(run)["waiting_for"], "agent")
        self.ui(run, self.question("q1"))
        self.assertEqual(store.summarize(run)["waiting_for"], "answer")
        answer = self.user(run, {"type": "answer", "qid": "q1", "assist": "hint", "text": "x"})
        self.assertEqual(store.summarize(run)["waiting_for"], "feedback")
        self.ui(run, {"type": "feedback", "answer_id": answer["id"], "verdict": "partial"})
        progress = store.summarize(run)
        self.assertEqual(progress["waiting_for"], "user")
        self.assertEqual(progress["questions"][0]["verdict"], "partial")
        self.assertEqual(progress["questions"][0]["assist"], "hint")
        doubt = self.user(run, {"type": "ask", "qid": "q1", "text": "como assim?"})
        self.assertEqual(store.summarize(run)["waiting_for"], "reply")
        self.ui(run, {"type": "reply", "text": "assim", "reply_to": doubt["id"]})
        progress = store.summarize(run)
        self.assertEqual(progress["waiting_for"], "user")
        self.assertEqual(store.counts(progress)["doubts"], 1)
        self.user(run, {"type": "retry", "qid": "q1"})
        self.assertEqual(store.summarize(run)["waiting_for"], "agent")

    def test_question_inside_feedback_counts_once_the_user_reaches_it(self):
        run = self.new_run()
        self.ui(run, self.question("q1"))
        answer = self.user(run, {"type": "answer", "qid": "q1", "assist": "none", "text": "x"})
        self.ui(run, {"type": "feedback", "answer_id": answer["id"], "verdict": "correct",
                      "next": self.question("q2", kind="retry", about="q1")})
        self.assertEqual([q["qid"] for q in store.summarize(run)["questions"]], ["q1"])
        self.user(run, {"type": "skip", "qid": "q2", "assist": "after_feedback"})
        questions = store.summarize(run)["questions"]
        self.assertEqual([q["qid"] for q in questions], ["q1", "q2"])
        self.assertEqual(questions[1]["kind"], "retry")

    def test_counts_split_verdict_and_assist(self):
        run = self.new_run()
        for qid, verdict, assist in (("q1", "correct", "none"), ("q2", "partial", "hint"),
                                     ("q3", "correct", "after_feedback")):
            self.ui(run, self.question(qid))
            answer = self.user(run, {"type": "answer", "qid": qid, "assist": assist, "text": "x"})
            self.ui(run, {"type": "feedback", "answer_id": answer["id"], "verdict": verdict})
        result = store.counts(store.summarize(run))
        self.assertEqual(result["verdicts"], {"correct": 2, "partial": 1})
        self.assertEqual(result["assists"], {"none": 1, "hint": 1, "after_feedback": 1})
        self.assertEqual(result["answered"], 3)

    def test_unfinished_run_is_listed_until_it_ends(self):
        run = self.new_run(key="PTB-2")
        self.assertEqual([r["run"] for r in store.unfinished_runs("PTB-2")], [str(run)])
        self.ui(run, {"type": "end", "diagnosis": {}})
        self.assertEqual(store.unfinished_runs("PTB-2"), [])

    def test_latency_uses_only_evaluations(self):
        run = self.new_run()
        for ms, kind in ((4000, "evaluation"), (8000, "evaluation"), (90000, "question")):
            store.record_latency(run, "q1", kind, ms)
        self.assertEqual(store.latency(run), {"n": 2, "median": 6.0, "max": 8.0})


class CliTest(unittest.TestCase):
    def test_popup_fits_a_normal_window(self):
        self.assertTrue(cli.popup_fits(152, 34))  # 144x32

    def test_tiny_terminal_falls_back_to_chat(self):
        self.assertFalse(cli.popup_fits(72, 40))  # 68 colunas
        self.assertFalse(cli.popup_fits(152, 20))  # 19 linhas

    def test_end_carries_counts_and_goes_to_history(self):
        run = store.create_run("PTB-3", "quick", "sessao-c")
        channel.send(run / channel.TO_UI, {"type": "question", "qid": "q1", "number": 1, "total": 1,
                                          "text": "?", "dimension": "Riscos"})
        answer = channel.send(run / channel.TO_AGENT, {"type": "answer", "qid": "q1", "assist": "none"})
        channel.send(run / channel.TO_UI, {"type": "feedback", "answer_id": answer["id"], "verdict": "incorrect"})
        message = cli.finish(run, {"type": "end", "diagnosis": {"gaps": [{"impact": "alto", "text": "x"}]}})
        self.assertEqual(message["diagnosis"]["stats"]["verdicts"], {"incorrect": 1})
        saved = store.history("PTB-3", 1)[0]
        self.assertEqual(saved["questions"][0]["verdict"], "incorrect")
        self.assertEqual(saved["diagnosis"]["gaps"][0]["impact"], "alto")

    def test_chat_log_links_feedback_to_the_answer_and_saves_history(self):
        import subprocess

        quiz = str(QUIZ)
        env = {**os.environ}

        def run(*args, lines=()):
            proc = subprocess.run([sys.executable, quiz, *args], input="\n".join(json.dumps(m) for m in lines),
                                  capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout

        run("start", "--session", "chat", "--key", "PTB-4", "--no-ui")
        question = {"to": "ui", "type": "question", "qid": "q1", "number": 1, "total": 1, "text": "?",
                    "dimension": "Contexto de negócio"}
        run("log", "--session", "chat", lines=[question])
        out = run("log", "--session", "chat", lines=[
            {"to": "agent", "type": "answer", "qid": "q1", "assist": "none", "text": "x"},
            {"to": "ui", "type": "feedback", "verdict": "correct", "summary": "ok"},
            {"to": "ui", "type": "end", "diagnosis": {"strong": ["contexto"]}},
        ])
        self.assertIn("histórico", out)
        saved = store.history("PTB-4", 1)[0]
        self.assertEqual(saved["diagnosis"]["stats"]["verdicts"], {"correct": 1})
        self.assertEqual(saved["questions"][0]["assist"], "none")

    def test_invalid_verdict_is_refused(self):
        with self.assertRaises(SystemExit):
            cli.validate({"type": "feedback", "answer_id": "x", "verdict": "ok"})


class DiagnosisTest(unittest.TestCase):
    def test_gaps_come_by_impact_and_footer_shows_latency(self):
        from rich.console import Console
        from quiz_ui import render_diagnosis

        out = io.StringIO()
        console = Console(file=out, width=80, color_system=None)
        diagnosis = {
            "stats": {"answered": 2, "asked": 3, "verdicts": {"correct": 1, "partial": 1},
                      "assists": {"none": 1, "hint": 1},
                      "questions": [{"dimension": "Riscos", "verdict": "correct", "assist": "none"}]},
            "gaps": [{"impact": "baixo", "text": "detalhe"}, {"impact": "alto", "affects": "defender",
                                                             "text": "validade da chave"}],
        }
        render_diagnosis(console, diagnosis, "PTB-1", {"n": 2, "median": 6.0, "max": 8.5})
        text = out.getvalue()
        self.assertLess(text.index("validade da chave"), text.index("detalhe"))
        self.assertIn("1 sem ajuda · 1 com dica", text)
        self.assertIn("mediana 6,0 s, máximo 8,5 s", text)


if __name__ == "__main__":
    unittest.main()
