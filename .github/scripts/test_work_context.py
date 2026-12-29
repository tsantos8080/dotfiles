#!/usr/bin/env python3
"""Testes do work-context.py (skills work-overview e task-overview) com transcripts sintéticos.

Usa só a biblioteca padrão e um CLAUDE_CONFIG_DIR temporário; nunca lê as sessões reais.
Rodar: python3 -m unittest .github/scripts/test_work_context.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "dot_agents/skills/work-overview/scripts/executable_work-context.py"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def ts(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def user(text, hours_ago, cwd, branch="main", **extra):
    return {"type": "user", "timestamp": ts(hours_ago), "cwd": cwd, "gitBranch": branch,
            "message": {"role": "user", "content": text}, **extra}


def reply(text, hours_ago, cwd, branch="main", tools=()):
    content = [{"type": "text", "text": text}] + [
        {"type": "tool_use", "name": name, "input": args} for name, args in tools]
    return {"type": "assistant", "timestamp": ts(hours_ago), "cwd": cwd, "gitBranch": branch,
            "message": {"role": "assistant", "content": content}}


class WorkContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.work = "/home/u/Projects/acme/repo"
        self.other_repo = "/home/u/Projects/acme/repo-app"
        self.personal = "/home/u/Projects/hobby"

    def tearDown(self):
        self.tmp.cleanup()

    def session(self, sid, entries, folder="-home-u-Projects-acme-repo"):
        path = self.base / "projects" / folder / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
        return path

    def run_cli(self, *args):
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.base)}
        result = subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_groups_one_task_across_sessions_and_repositories(self):
        self.session("aaaa1111", [
            user("analise a ABC-12 no backend", 30, self.work),
            reply("A autenticação funciona; falta a idempotência.", 29.9, self.work),
        ])
        self.session("bbbb2222", [
            user("continua a ABC-12 no front", 5, self.other_repo),
            reply("Tela pronta.", 4.9, self.other_repo),
        ], folder="-home-u-Projects-acme-repo-app")
        out = self.run_cli("sessions", "--days", "3", "--scope", "acme")
        self.assertIn("1 atividades", out)
        self.assertIn("## ABC-12  (2 trechos", out)
        self.assertIn("~/Projects/acme/repo-app".replace("~", "/home/u"), out.replace("~", "/home/u"))

    def test_long_session_is_split_and_unkeyed_part_inherits(self):
        self.session("cccc3333", [
            user("comece a ABC-7", 50, self.work),
            reply("Comecei.", 49.9, self.work),
            user("e aquele ponto de ontem?", 26, self.work),  # pausa longa, mesma conversa
            reply("Ainda aberto.", 25.9, self.work),
            user("agora olhe a ABC-9", 2, self.work),
            reply("Olhei a ABC-9.", 1.9, self.work),
        ])
        out = self.run_cli("sessions", "--days", "5")
        self.assertIn("## ABC-7  (2 trechos", out)
        self.assertIn("herdou a do trecho anterior", out)
        self.assertIn("## ABC-9  (1 trechos", out)
        self.assertLess(out.index("## ABC-9"), out.index("## ABC-7"), "mais recente primeiro")

    def test_repository_branch_does_not_define_the_subject(self):
        self.session("dddd4444", [
            user("compare nossa API com a do concorrente", 3, self.work, branch="feat/ABC-1-x"),
            reply("Comparação pronta.", 2.9, self.work, branch="feat/ABC-1-x"),
        ])
        out = self.run_cli("sessions", "--days", "1")
        self.assertIn("## sem chave: dddd4444", out)
        self.assertIn("(git em feat/ABC-1-x)", out)

    def test_editing_repository_code_on_a_branch_counts_as_that_task(self):
        self.session("mmmm9012", [
            user("ajuste a mensagem de erro", 3, self.work, branch="feat/ABC-5-x"),
            reply("Ajustei.", 2.9, self.work, branch="feat/ABC-5-x",
                  tools=[("Edit", {"file_path": self.work + "/app/Erro.php"})]),
        ])
        self.session("nnnn3456", [
            user("corrija o teste instável", 2, self.work, branch="feat/ABC-5-x"),
            reply("Corrigi no worktree.", 1.9, self.work, branch="feat/ABC-5-x",
                  tools=[("Edit", {"file_path": self.work + "/.claude/worktrees/flaky/app/T.php"})]),
        ])
        out = self.run_cli("sessions", "--days", "1")
        self.assertIn("## ABC-5  (1 trechos", out)
        self.assertIn("## sem chave: nnnn3456", out)

    def test_scope_excludes_other_projects_tmp_and_current_session(self):
        self.session("eeee5555", [user("ABC-3 trabalho", 2, self.work), reply("ok", 1.9, self.work)])
        self.session("ffff6666", [user("projeto pessoal", 2, self.personal), reply("ok", 1.9, self.personal)],
                     folder="-home-u-Projects-hobby")
        self.session("gggg7777", [user("teste", 2, "/tmp/x/scratchpad"), reply("ok", 1.9, "/tmp/x/scratchpad")],
                     folder="-tmp-x")
        self.session("hhhh8888", [user("sessão atual ABC-4", 1, self.work), reply("ok", 0.9, self.work)])
        out = self.run_cli("sessions", "--days", "1", "--scope", "acme", "--exclude", "hhhh")
        self.assertIn("ABC-3", out)
        self.assertNotIn("pessoal", out)
        self.assertNotIn("gggg7777", out)
        self.assertNotIn("ABC-4", out)

    def test_masks_secrets_and_drops_noise(self):
        self.session("iiii9999", [
            user("/clear", 3, self.work),
            user("[Request interrupted by user]", 2.95, self.work),
            user("use token=abcdef123456 e a chave " + "x" * 40, 2.9, self.work),
            reply("Feito.", 2.8, self.work),
        ])
        out = self.run_cli("sessions", "--days", "1")
        self.assertNotIn("abcdef123456", out)
        self.assertNotIn("x" * 40, out)
        self.assertIn("token=***", out)
        self.assertIn("1 pedidos", out)
        self.assertNotIn("Request interrupted", out)

    def test_grep_finds_by_name_and_deep_searches_the_whole_transcript(self):
        self.session("jjjj0000", [
            user("investigue a api da transportadora", 4, self.work),
            reply("O campo externalRef não garante unicidade.", 3.9, self.work),
        ])
        self.assertIn("jjjj0000", self.run_cli("sessions", "--days", "1", "--grep", "transportadora"))
        self.assertIn("Nenhuma sessão", self.run_cli("sessions", "--days", "1", "--grep", "externalRef"))
        self.assertIn("jjjj0000", self.run_cli("sessions", "--days", "1", "--grep", "externalRef", "--deep"))

    def test_transcript_keeps_reasoning_and_skips_tool_output(self):
        self.session("kkkk1234", [
            user("o retry duplica o pedido?", 6, self.work),
            reply("Hipótese: sim, se a referência não for única.", 5.9, self.work,
                  tools=[("Bash", {"command": "curl ...", "description": "Chama o sandbox"}),
                         ("Edit", {"file_path": "/home/u/Projects/acme/repo/app/X.php"})]),
            {"type": "user", "timestamp": ts(5.8), "cwd": self.work,
             "message": {"role": "user", "content": [{"type": "tool_result", "content": "SAIDA-GRANDE"}]}},
            user("Resumo: a análise parou na idempotência.", 3, self.work, isCompactSummary=True),
            {"type": "pr-link", "prUrl": "https://example.test/pr/9", "prNumber": 9},
        ])
        out = self.run_cli("transcript", "kkkk")
        self.assertIn("usuário: o retry duplica o pedido?", out)
        self.assertIn("agente: Hipótese: sim", out)
        self.assertIn("Bash: Chama o sandbox", out)
        self.assertIn("resumo da compactação", out)
        self.assertIn("https://example.test/pr/9", out)
        self.assertNotIn("SAIDA-GRANDE", out)

    def test_days_counts_every_active_day_inside_the_window(self):
        self.session("llll5678", [
            user("ABC-1 começo", 24 * 9, self.work),  # fora da janela
            user("ABC-1 meio", 24 * 3, self.work),
            user("ABC-1 fim", 1, self.work), reply("ok", 0.5, self.work),
        ])
        out = self.run_cli("days", "--days", "5")
        lines = [line for line in out.splitlines() if " sessões  " in line]
        self.assertEqual(len(lines), 2, out)
        self.assertIn("cleanupPeriodDays", out)

    def test_no_sessions_is_reported_not_invented(self):
        (self.base / "projects").mkdir()
        self.assertIn("Nenhuma sessão", self.run_cli("sessions", "--days", "1"))


if __name__ == "__main__":
    unittest.main()
