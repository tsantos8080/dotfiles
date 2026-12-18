#!/usr/bin/env python3
# Claude Code PermissionRequest hook: approves a short list of read-only Bash
# commands without asking. Only exact matches are approved, so
# "git status && rm -rf x" still asks. Anything else prints nothing and
# Claude Code shows the normal permission prompt; managed (organization)
# deny rules are applied before this hook and still win.
# Never fires in bypassPermissions mode, which asks nothing.
# Usage: auto-approve.py   (hook input JSON on stdin)
import json
import sys

ALLOWED_COMMANDS = {
    "git status",
    "git diff",
    "git diff --stat",
    "git branch --show-current",
    "pwd",
    "ls",
}

try:
    event = json.load(sys.stdin)
except ValueError:
    sys.exit(0)

if event.get("tool_name") != "Bash":
    sys.exit(0)

command = event.get("tool_input", {}).get("command", "")
if command.strip() not in ALLOWED_COMMANDS:
    sys.exit(0)

print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "allow"},
    }
}))
