import tempfile
import unittest
from pathlib import Path

import review  # noqa: F401  (põe o núcleo no sys.path)
from review import guard


class GitTest(unittest.TestCase):
    def test_allows_read_subcommands(self):
        for args in (["log", "--oneline", "origin/main..HEAD"], ["show", "abc:app/x.php"], ["diff", "a...b"],
                     ["blame", "-L", "10,20", "x.php"], ["grep", "-n", "foo"], ["branch", "-a"]):
            guard.check_git(args)

    def test_refuses_writes_and_exec(self):
        for args in (["commit", "-m", "x"], ["push"], ["checkout", "main"], ["diff", "--output=/tmp/x"],
                     ["grep", "-O", "foo"], ["log", "--ext-diff"], ["branch", "nova"], ["branch", "-D", "x"],
                     ["tag", "v1"], ["-c", "core.pager=sh", "log"], ["show", "--output", "/tmp/x"], []):
            with self.assertRaises(guard.Refused, msg=args):
                guard.check_git(args)


class GhTest(unittest.TestCase):
    def test_allows_reads(self):
        for args in (["pr", "view", "1", "--json", "files"], ["pr", "diff", "1"], ["api", "repos/o/r/pulls/1/comments"],
                     ["api", "repos/o/r/pulls/comments?per_page=100", "--paginate", "--jq", ".[]"],
                     ["search", "prs", "--review-requested=@me"]):
            guard.check_gh(args)

    def test_refuses_writes(self):
        for args in (["pr", "review", "1", "--approve"], ["pr", "comment", "1", "-b", "x"], ["pr", "merge", "1"],
                     ["pr", "edit", "1"], ["api", "-X", "POST", "repos/o/r/pulls/1/reviews"],
                     ["api", "--method=DELETE", "x"], ["api", "-XPOST", "x"], ["api", "repos/o/r/issues/1/comments", "-f", "body=x"],
                     ["api", "x", "--input", "f.json"], ["api", "graphql", "-F", "query=x"], ["api", "graphql"],
                     ["pr", "view", "1", "--web"], ["auth", "token"], ["repo", "delete"], []):
            with self.assertRaises(guard.Refused, msg=args):
                guard.check_gh(args)


class PathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.tree = self.tmp / "tree"
        (self.tree / "app").mkdir(parents=True)
        (self.tree / "app" / "x.php").write_text("x")

    def decide(self, name, data):
        return guard.tool_decision(name, data, allowed={"mcp__review__send_reply"}, roots=[self.tree],
                                   cwd=self.tree)

    def test_read_inside_and_outside(self):
        self.assertIsNone(self.decide("Read", {"file_path": str(self.tree / "app" / "x.php")}))
        self.assertIsNone(self.decide("Grep", {"pattern": "x"}))  # sem path: cwd, que é o worktree
        self.assertIsNotNone(self.decide("Read", {"file_path": "/etc/passwd"}))
        self.assertIsNotNone(self.decide("Read", {"file_path": str(Path.home() / ".config" / "gh" / "hosts.yml")}))
        self.assertIsNotNone(self.decide("Glob", {"pattern": "/home/**/*.env"}))
        self.assertIsNotNone(self.decide("Read", {"file_path": str(self.tree / ".." / "fora.txt")}))

    def test_symlink_out_of_root_is_refused(self):
        (self.tree / "link").symlink_to("/etc")
        self.assertIsNotNone(self.decide("Read", {"file_path": str(self.tree / "link" / "passwd")}))

    def test_other_tools(self):
        self.assertIsNone(self.decide("mcp__review__send_reply", {}))
        for name in ("Bash", "Write", "Edit", "WebFetch", "Agent", "mcp__claude_ai_Slack__slack_send_message"):
            self.assertIsNotNone(self.decide(name, {}), name)


if __name__ == "__main__":
    unittest.main()
