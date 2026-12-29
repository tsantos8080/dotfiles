"""Testes de unidade: diff, estado da rodada e publicação (com `gh` falso).

  cd ~/.agents/skills/assist-review
  PYTHONDONTWRITEBYTECODE=1 uv run -q --with rich --with prompt_toolkit \\
    python -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = tempfile.mkdtemp(prefix="pr-review-test-")
os.environ["PR_REVIEW_STATE"] = STATE
# Na fonte do chezmoi o arquivo se chama executable_fake_gh.py; instalado, fake_gh.py.
os.environ["PR_REVIEW_GH"] = str(next(p for p in (HERE / "fake_gh.py", HERE / "executable_fake_gh.py") if p.exists()))
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.dont_write_bytecode = True

import review_channel as channel  # noqa: E402
import review_diff  # noqa: E402
import review_github as github  # noqa: E402
import review_store as store  # noqa: E402

# O diff do PR de teste do sandbox (tsantos8080/pr-review-sandbox#1), dados fictícios.
DIFF = """diff --git a/src/pantry.py b/src/pantry.py
index 7edf333..1f0109d 100644
--- a/src/pantry.py
+++ b/src/pantry.py
@@ -5,6 +5,7 @@ PRICES = {
     "bolo": 12.00,
     "cafe": 4.00,
     "suco": 6.50,
+    "torta": 30.00,
 }


@@ -18,12 +19,13 @@ def total(items):

 def apply_coupon(value, coupon):
     \"\"\"Aplica um cupom de desconto fixo.\"\"\"
-    if coupon == "PADARIA10":
-        return value - 10
-    return value
+    discounts = {"PADARIA10": 10, "CAFE5": 5}
+    discount = discounts.get(coupon, 0)
+    return value - discount


 def receipt(items, coupon=None):
+    \"\"\"Monta o recibo do pedido.\"\"\"
     value = total(items)
     value = apply_coupon(value, coupon)
     return f"Total: R$ {value:.2f}"
diff --git a/docs/new.md b/docs/new.md
new file mode 100644
--- /dev/null
+++ b/docs/new.md
@@ -0,0 +1,2 @@
+linha um
+linha dois
\\ No newline at end of file
"""

PR = {"owner": "tsantos8080", "repo": "pr-review-sandbox", "number": 1, "head": "abc1234def",
      "url": "https://github.com/tsantos8080/pr-review-sandbox/pull/1", "title": "feat: novos cupons",
      "base": "main", "author": "outra", "viewer": "eu", "own": False}

FINDING = {"type": "finding", "fid": "f1", "rev": 1, "title": "Desconto pode deixar total negativo",
           "category": "correção funcional", "severity": "medium", "confidence": "high", "blocking": False,
           "path": "src/pantry.py", "line": 24, "side": "RIGHT", "comment": "E se o total for menor que 10?"}


def new_run(pr=PR) -> Path:
    run = store.create_run(dict(pr), "padrão", f"s-{channel.new_id()}")
    store.write_json(run / "diff.json", review_diff.parse(DIFF))
    return run


def ui(run, **message):
    return channel.send(run / channel.TO_UI, message)


def user(run, **message):
    return channel.send(run / channel.TO_AGENT, message)


def reply(run, action, **message):
    return ui(run, reply_to=action["id"], **message)


class DiffTest(unittest.TestCase):
    def setUp(self):
        self.index = review_diff.parse(DIFF)

    def test_lines_by_side(self):
        self.assertIsNone(review_diff.validate(self.index, "src/pantry.py", 8, "RIGHT"))      # adicionada
        self.assertIsNone(review_diff.validate(self.index, "src/pantry.py", 23, "LEFT"))      # removida
        self.assertIsNone(review_diff.validate(self.index, "src/pantry.py", 21, "RIGHT"))     # contexto
        self.assertIsNone(review_diff.validate(self.index, "src/pantry.py", 24, "RIGHT", 22))  # várias
        self.assertIsNone(review_diff.validate(self.index, "src/pantry.py", 24, "LEFT", 22))  # 24 é contexto

    def test_rejects_what_github_rejects(self):
        self.assertIn("não é linha", review_diff.validate(self.index, "src/pantry.py", 14, "RIGHT"))
        self.assertIn("não é linha", review_diff.validate(self.index, "src/pantry.py", 14, "LEFT"))
        self.assertIn("num só hunk", review_diff.validate(self.index, "src/pantry.py", 22, "RIGHT", 8))
        self.assertIn("não está no diff", review_diff.validate(self.index, "README.md", 1))
        self.assertIsNone(review_diff.validate(self.index, None, None))  # comentário geral

    def test_new_file_and_ranges(self):
        self.assertEqual(self.index["docs/new.md"]["status"], "added")
        self.assertEqual(review_diff.ranges(self.index, "docs/new.md"), "R1-2")
        self.assertEqual(review_diff.ranges(self.index, "src/pantry.py"), "R5-11 L5-10 R19-31 L18-29")
        self.assertEqual(review_diff.stats(self.index), {"files": 2, "additions": 7, "deletions": 3})

    def test_snippet_marks_lines(self):
        rows = review_diff.snippet(self.index, "src/pantry.py", 23, "LEFT", 22)
        self.assertEqual([r["old"] for r in rows if r["mark"]], [22, 23])
        self.assertEqual([r["text"].strip() for r in rows if r["mark"]], ["return value - 10", "return value"])

    def test_parse_spec(self):
        self.assertEqual(review_diff.parse_spec("24"), (24, "RIGHT", None))
        self.assertEqual(review_diff.parse_spec("R22-24"), (24, "RIGHT", 22))
        self.assertEqual(review_diff.parse_spec("l23"), (23, "LEFT", None))
        with self.assertRaises(ValueError):
            review_diff.parse_spec("linha 3")


class StateTest(unittest.TestCase):
    def test_accept_then_material_change_invalidates(self):
        run = new_run()
        first = ui(run, **FINDING)
        user(run, type="decide", fid="f1", vid=first["id"], decision="accept")
        self.assertEqual(store.state(run)["findings"][0]["status"], "approved")
        chat = user(run, type="chat", context={"kind": "finding", "fid": "f1"}, text="mas e o middleware?")
        reply(run, chat, **{**FINDING, "rev": 2, "severity": "low", "note": "severidade reavaliada"})
        reply(run, chat, type="reply", text="Reavaliei.")
        entry = store.state(run)["findings"][0]
        self.assertEqual((entry["status"], entry["merit_ok"], entry["invalidated"]), ("pending", False, True))

    def test_editorial_change_keeps_merit_only(self):
        run = new_run()
        first = ui(run, **FINDING)
        user(run, type="decide", fid="f1", vid=first["id"], decision="accept")
        refine = user(run, type="refine", fid="f1", base=first["id"], instruction="mais conciso")
        proposal = reply(run, refine, type="proposal", fid="f1", comment="Total pode ficar negativo?",
                         editorial=True)
        user(run, type="adopt", fid="f1", proposal_id=proposal["id"])
        entry = store.state(run)["findings"][0]
        self.assertEqual((entry["merit_ok"], entry["text_ok"], entry["status"]), (True, False, "pending"))
        self.assertEqual(entry["current"]["comment"], "Total pode ficar negativo?")

    def test_successive_refines_and_restore(self):
        run = new_run()
        first = ui(run, **FINDING)
        for text in ("v2", "v3"):
            action = user(run, type="refine", fid="f1", instruction="x")
            proposal = reply(run, action, type="proposal", fid="f1", comment=text)
            user(run, type="adopt", fid="f1", proposal_id=proposal["id"])
        user(run, type="edit", fid="f1", comment="minha versão")
        user(run, type="restore", fid="f1", vid=first["id"])
        entry = store.state(run)["findings"][0]
        self.assertEqual([v["comment"] for v in entry["versions"]],
                         [FINDING["comment"], "v2", "v3", "minha versão", FINDING["comment"]])

    def test_stale_decision_is_ignored(self):
        run = new_run()
        first = ui(run, **FINDING)
        user(run, type="edit", fid="f1", comment="outro texto")
        user(run, type="decide", fid="f1", vid=first["id"], decision="accept")
        self.assertEqual(store.state(run)["findings"][0]["status"], "pending")

    def test_states_withdraw_and_own_comment(self):
        run = new_run()
        ui(run, **FINDING)
        ui(run, **{**FINDING, "fid": "f2"})
        second = ui(run, **{**FINDING, "fid": "f3"})
        chat = user(run, type="chat", context={"kind": "finding", "fid": "f1"}, text="isso é falso positivo")
        reply(run, chat, type="withdraw", fid="f1", reason="há validação no request")
        user(run, type="decide", fid="f3", vid=second["id"], decision="discard")
        user(run, type="create", fid="u-1", path=None, title="Elogio", comment="Boa separação dos cupons")
        current = store.state(run)
        self.assertEqual([f["status"] for f in current["findings"]], ["withdrawn", "pending", "discarded", "approved"])
        self.assertEqual(current["counts"]["own"], 1)

    def test_waiting_for_and_timeline_order(self):
        run = new_run()
        ui(run, type="briefing", title="x")
        chat = user(run, type="chat", context={"kind": "briefing"}, text="?")
        self.assertEqual(store.state(run)["waiting_for"]["id"], chat["id"])
        reply(run, chat, type="reply", text="ok")
        self.assertIsNone(store.state(run)["waiting_for"])


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = new_run()
        self.gh_state = Path(tempfile.mkstemp(suffix=".json")[1])
        os.environ["FAKE_GH_STATE"] = str(self.gh_state)
        self.scenario(head=PR["head"])

    def scenario(self, **values):
        self.gh_state.write_text(json.dumps({"viewer": "eu", **values}))

    def gh(self) -> dict:
        return json.loads(self.gh_state.read_text())

    def approve(self, **overrides):
        message = ui(self.run_dir, **{**FINDING, **overrides})
        user(self.run_dir, type="decide", fid=message["fid"], vid=message["id"], decision="accept")

    def plan(self, event="PENDING", body=""):
        request = user(self.run_dir, type="publish_request", event=event, body=body)
        return github.preflight(self.run_dir, request)

    def confirm(self, plan, typed="enviar", exclude=()):
        user(self.run_dir, type="publish_confirm", plan_id=plan["plan_id"], typed=typed, exclude=list(exclude))

    def test_pending_review_with_added_and_removed_lines(self):
        self.approve()
        self.approve(fid="f2", line=21, side="LEFT", comment="Por que tirar o if?")
        self.approve(fid="f3", line=24, start_line=22, comment="Trecho inteiro")
        plan = self.plan()
        self.confirm(plan)
        result = github.publish(self.run_dir, plan["plan_id"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"], "PENDING")
        self.assertEqual([c["line"] for c in self.gh()["pending"]["comments"]], [24, 21, 24])
        self.assertNotIn("submitted", self.gh())

    def test_requires_typed_confirmation(self):
        self.approve()
        plan = self.plan()
        with self.assertRaises(PermissionError):
            github.publish(self.run_dir, plan["plan_id"])
        self.confirm(plan, typed="sim")
        with self.assertRaises(PermissionError):
            github.publish(self.run_dir, plan["plan_id"])

    def test_head_changed_blocks(self):
        self.approve()
        self.scenario(head="novo999")
        plan = self.plan()
        self.assertTrue(any("o PR mudou" in b for b in plan["blocked"]))

    def test_existing_pending_is_preserved_and_extended(self):
        self.scenario(head=PR["head"], pending={"id": 77, "node_id": "PRR_77", "body": "rascunho meu",
                                                "comments": [{"path": "src/pantry.py", "line": 8, "body": "antigo"}]})
        self.approve(body="")
        plan = self.plan()
        self.assertTrue(any("será mantida" in w for w in plan["warnings"]))
        self.confirm(plan)
        result = github.publish(self.run_dir, plan["plan_id"])
        gh = self.gh()
        self.assertTrue(result["ok"])
        self.assertEqual([c["body"] for c in gh["pending"]["comments"]], ["antigo", FINDING["comment"]])
        self.assertEqual(gh["pending"]["body"], "rascunho meu")
        self.assertFalse(any("DELETE" in call for call in gh["calls"]))

    def test_similar_comment_is_warned_not_removed(self):
        self.scenario(head=PR["head"], published=[{"user": {"login": "colega"}, "path": "src/pantry.py",
                                                   "line": 24, "body": "E se ficar negativo?"}])
        self.approve()
        plan = self.plan()
        self.assertEqual(plan["items"][0]["target"], "inline")
        self.assertEqual(plan["items"][0]["similar"][0]["author"], "colega")

    def test_partial_failure_keeps_progress_and_retry_does_not_duplicate(self):
        self.approve()
        self.approve(fid="f2", line=8, comment="Por que 30?")
        self.scenario(head=PR["head"], bad_lines=[8])
        plan = self.plan()
        self.confirm(plan)
        result = github.publish(self.run_dir, plan["plan_id"])
        self.assertFalse(result["ok"])
        self.assertEqual([i["status"] for i in result["items"]], ["sent", "failed"])
        state = self.gh()
        state["bad_lines"] = []
        self.gh_state.write_text(json.dumps(state))
        retry = self.plan()
        self.assertEqual([i["target"] for i in retry["items"]], ["skip", "inline"])
        self.confirm(retry)
        self.assertTrue(github.publish(self.run_dir, retry["plan_id"])["ok"])
        self.assertEqual(len(self.gh()["pending"]["comments"]), 2)

    def test_github_offline_loses_nothing(self):
        self.approve()
        plan = self.plan()
        self.confirm(plan)
        self.scenario(head=PR["head"], offline=True)
        result = github.publish(self.run_dir, plan["plan_id"])
        self.assertFalse(result["ok"])
        self.assertIn("error connecting", result["error"])
        self.assertEqual(store.state(self.run_dir)["counts"]["approved"], 1)

    def test_finish_without_comments(self):
        plan = self.plan("COMMENT")
        self.assertTrue(any("precisa de um texto" in b for b in plan["blocked"]))
        plan = self.plan("APPROVE")
        self.assertEqual(plan["blocked"], [])
        self.confirm(plan)
        result = github.publish(self.run_dir, plan["plan_id"])
        self.assertEqual(result["state"], "APPROVED")

    def test_own_pr_cannot_approve(self):
        run = new_run({**PR, "own": True})
        self.run_dir = run
        plan = self.plan("APPROVE")
        self.assertTrue(any("próprio PR" in b for b in plan["blocked"]))

    def test_out_of_diff_goes_to_body_and_exclusion(self):
        self.approve(fid="g", path=None, line=None, comment="Comentário geral")
        self.approve(fid="f2", line=8, comment="Por que 30?")
        plan = self.plan("COMMENT", body="Resumo")
        self.assertEqual(plan["body"], "Resumo\n\n---\n\nComentário geral")
        self.confirm(plan, exclude=[2])
        result = github.publish(self.run_dir, plan["plan_id"])
        self.assertTrue(result["ok"], result)
        submitted = self.gh()["submitted"][0]
        self.assertEqual((submitted["event"], submitted["comments"]), ("COMMENT", []))


class PopupTest(unittest.TestCase):
    """Popup do tmux: quando cabe e como o turn percebe que ele fechou."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        scripts = HERE.parent / "scripts"
        path = next(p for p in (scripts / "review.py", scripts / "executable_review.py") if p.exists())
        loader = importlib.machinery.SourceFileLoader("review_cmd", str(path))
        spec = importlib.util.spec_from_loader("review_cmd", loader)
        cls.cmd = importlib.util.module_from_spec(spec)
        loader.exec_module(cls.cmd)

    def test_popup_needs_room(self):
        self.assertTrue(self.cmd.popup_fits(152, 34))
        self.assertFalse(self.cmd.popup_fits(72, 24))

    def test_closed_panel_is_noticed_by_its_pid(self):
        run = new_run()
        self.assertTrue(self.cmd.ui_alive(run), "sem pid (abrindo ou no chat) presume aberto")
        (run / self.cmd.UI_PID).write_text(str(os.getpid()))
        self.assertTrue(self.cmd.ui_alive(run))
        import subprocess
        dead = subprocess.Popen(["true"])
        dead.wait()
        (run / self.cmd.UI_PID).write_text(str(dead.pid))
        self.assertFalse(self.cmd.ui_alive(run))


if __name__ == "__main__":
    unittest.main()
