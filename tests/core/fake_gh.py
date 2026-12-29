#!/usr/bin/env python3
"""`gh` falso para os testes: responde pelo cenário em FAKE_GH_STATE e registra cada chamada.

Imita só o que a skill usa, com os comportamentos vistos no GitHub real em
29/12/2026 (references/github.md): thread nula para linha fora do diff, uma
review pendente por pessoa, recusa de COMMENT vazio.
"""

import json
import os
import re
import sys

path = os.environ["FAKE_GH_STATE"]
state = json.load(open(path))
args = sys.argv[1:]
state.setdefault("calls", []).append(args)
stdin = sys.stdin.read() if "--input" in args else ""


def save():
    json.dump(state, open(path, "w"))


def out(data, code=0):
    save()
    print(json.dumps(data))
    sys.exit(code)


def fail(message):
    save()
    print(json.dumps({"message": "Unprocessable Entity", "errors": [message], "status": "422"}))
    sys.exit(1)


if state.get("offline"):
    save()
    sys.stderr.write("error connecting to api.github.com\n")
    sys.exit(1)

if args[:2] == ["pr", "view"]:
    out({"headRefOid": state["head"]})

if args[:2] == ["api", "graphql"]:
    fields = dict(a.split("=", 1) for a in args[2:] if "=" in a)
    query = fields.get("query", "")
    if "reviews(states:PENDING" in query:
        pending = state.get("pending")
        nodes = [] if not pending else [{
            "id": pending["node_id"], "databaseId": pending["id"], "body": pending.get("body", ""),
            "author": {"login": state.get("viewer", "eu")},
            "comments": {"totalCount": len(pending["comments"]), "nodes": pending["comments"]}}]
        out({"data": {"repository": {"pullRequest": {"id": "PR_1", "reviews": {"nodes": nodes}}}}})
    if "addPullRequestReviewThread" in query:
        line = int(fields["line"])
        if line in state.get("bad_lines", []):
            out({"data": {"addPullRequestReviewThread": {"thread": None}}})
        state["pending"]["comments"].append({"path": fields["path"], "line": line,
                                             "startLine": int(fields["startLine"]) if "startLine" in fields else None,
                                             "body": fields["body"]})
        out({"data": {"addPullRequestReviewThread": {"thread": {"id": f"T{len(state['pending']['comments'])}"}}}})

if args[0] == "api":
    endpoint = args[1]
    method = args[args.index("--method") + 1] if "--method" in args else "GET"
    if endpoint.endswith("/comments") and method == "GET":
        out(state.get("published", []))
    if re.search(r"/reviews$", endpoint) and method == "POST":
        if state.get("fail_create"):
            fail(state["fail_create"])
        if state.get("pending"):
            fail("User can only have one pending review per pull request")
        body = json.loads(stdin)
        state["pending"] = {"id": 900, "node_id": "PRR_900", "body": body.get("body", ""), "comments": []}
        out({"id": 900, "node_id": "PRR_900", "state": "PENDING"})
    match = re.search(r"/reviews/(\d+)$", endpoint)
    if match and method == "PUT":
        body = next(a.split("=", 1)[1] for a in args if a.startswith("body="))
        state["pending"]["body"] = body
        out({"id": int(match.group(1)), "state": "PENDING"})
    if re.search(r"/reviews/\d+/events$", endpoint):
        body = json.loads(stdin)
        if body["event"] == "COMMENT" and not body.get("body") and not state["pending"]["comments"]:
            fail("You need to leave a comment indicating the requested changes.")
        state.setdefault("submitted", []).append({**state.pop("pending"), "event": body["event"]})
        out({"state": {"COMMENT": "COMMENTED", "APPROVE": "APPROVED",
                       "REQUEST_CHANGES": "CHANGES_REQUESTED"}[body["event"]]})

save()
sys.stderr.write(f"fake gh: chamada não prevista: {args}\n")
sys.exit(2)
