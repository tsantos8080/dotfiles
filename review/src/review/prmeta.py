"""Autoria, revisões e checks de um PR, no formato que os painéis mostram.

Os dados vêm de duas consultas de leitura:
- a busca do painel 1 (GraphQL `search`), que traz só o resumo: quantas aprovações e pedidos de mudança;
- o `gh pr view --json` do painel 5, com os reviewers, os pedidos de revisão e os checks.
Campo que não veio (cache antigo, PR sem checks) some da tela em vez de aparecer vazio.
"""

from __future__ import annotations

# Fim de um check que conta como falha (CheckRun.conclusion ou StatusContext.state).
FAILED = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR", "STALE"}
PENDING = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}

# Marca de cada reviewer, na ordem em que aparecem.
REVIEW_MARK = {"approved": ("✓", "green"), "changes": ("!", "red"), "commented": ("💬", ""),
               "pending": ("○", "yellow")}
REVIEW_ORDER = list(REVIEW_MARK)

SEARCH_QUERY = """
query($q: String!, $n: Int!) {
  search(query: $q, type: ISSUE, first: $n) {
    issueCount
    nodes {
      ... on PullRequest {
        number title url isDraft
        author { login }
        repository { name owner { login } }
        latestReviews(first: 30) { nodes { state author { login } } }
      }
    }
  }
}
"""


def review_counts(reviews: list[dict]) -> tuple[int, int]:
    """(aprovações, pedidos de mudança) pela última review de cada pessoa."""
    states = [r.get("state") for r in reviews]
    return states.count("APPROVED"), states.count("CHANGES_REQUESTED")


def search_item(node: dict) -> dict | None:
    """Um PR da busca GraphQL no formato do cache do painel 1. Issue (sem número de PR) volta None."""
    if not node or "number" not in node:
        return None
    repo = node.get("repository") or {}
    approvals, changes = review_counts((node.get("latestReviews") or {}).get("nodes") or [])
    return {"owner": (repo.get("owner") or {}).get("login", ""), "repo": repo.get("name", ""),
            "number": node["number"], "title": node.get("title", ""), "url": node.get("url", ""),
            "author": (node.get("author") or {}).get("login", ""), "draft": bool(node.get("isDraft")),
            "approvals": approvals, "changes": changes}


def row_badges(approvals: int, changes: int) -> list[tuple[str, str]]:
    """O indicador compacto do painel 1: ✓2 (aprovações) e !1 (pedidos de mudança). Sem revisão, nada."""
    out = []
    if approvals:
        out.append(("class:review.approved", f"✓{approvals}"))
    if changes:
        out.append(("class:review.changes", f"!{changes}"))
    return out


def checks(rollup: list[dict] | None) -> dict[str, int] | None:
    """Quantos checks passam, falham e estão pendentes. None quando o campo não veio."""
    if rollup is None:
        return None
    total = {"passing": 0, "failing": 0, "pending": 0}
    for check in rollup:
        if check.get("__typename") == "StatusContext" or "state" in check and "status" not in check:
            state = (check.get("state") or "").upper()
            key = "failing" if state in FAILED else "pending" if state in PENDING else "passing"
        elif (check.get("status") or "").upper() != "COMPLETED":
            key = "pending"
        else:
            conclusion = (check.get("conclusion") or "").upper()
            key = "failing" if conclusion in FAILED else "passing"
        total[key] += 1
    return total


def checks_text(total: dict[str, int] | None) -> list[tuple[str, str]]:
    if total is None:
        return []
    if not any(total.values()):
        return [("sem checks", "dim")]
    parts = [(f"✓ {total['passing']} passando", "green"), (f"× {total['failing']} falhando", "red"),
             (f"○ {total['pending']} pendentes" if total["pending"] != 1 else "○ 1 pendente", "yellow")]
    return [part for part, count in zip(parts, (total["passing"], total["failing"], total["pending"])) if count]


def reviewers(view: dict) -> list[tuple[str, str]]:
    """(nome, estado) de cada reviewer: approved, changes, commented ou pending.

    Pendente é quem está em reviewRequests, mesmo que já tenha revisado antes: o autor pediu de novo. Quem só
    comentou na conversa do PR (sem review) também entra, menos o autor e bots.
    """
    author = (view.get("author") or {}).get("login", "")
    state: dict[str, str] = {}
    for review in view.get("latestReviews") or []:
        login = (review.get("author") or {}).get("login", "")
        kind = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes"}.get(review.get("state"), "commented")
        if login and login != author:
            state[login] = kind
    for comment in view.get("comments") or []:
        login = (comment.get("author") or {}).get("login", "")
        if login and login != author and not login.endswith("[bot]") and login not in state:
            state[login] = "commented"
    for request in view.get("reviewRequests") or []:
        name = request.get("login") or request.get("slug") or request.get("name")
        if name:
            state[name] = "pending"
    return sorted(state.items(), key=lambda pair: (REVIEW_ORDER.index(pair[1]), pair[0].lower()))


def author_line(view: dict, fallback: str = "") -> str:
    """@login · head → base."""
    login = (view.get("author") or {}).get("login") or fallback
    branch = f"{view['headRefName']} → {view['baseRefName']}" if view.get("headRefName") else ""
    return " · ".join(part for part in (f"@{login}" if login else "", branch) if part)
