"""Tudo o que fala com o GitHub, pelo `gh`. Nenhuma IA aqui: só regras.

Comportamentos da API confirmados no sandbox em 29/12/2026 (references/github.md):
- Criar review sem `event` deixa a review PENDING (só o autor vê).
- Só pode haver uma review pendente por pessoa em cada PR (422 na segunda).
- Linha fora do diff faz o REST recusar a review inteira (422), sem gravar
  nada; no GraphQL, `addPullRequestReviewThread` devolve `thread: null` sem
  erro. Por isso cada comentário é validado antes e conferido depois.
- O REST não acrescenta comentário a uma review pendente existente; o GraphQL
  (`addPullRequestReviewThread`) acrescenta e preserva os que já estavam lá.
- COMMENT sem corpo e sem comentários é recusado (422).
- Ninguém aprova nem pede mudanças no próprio PR (422).

Publicação: cria a review pendente vazia (ou usa a que já existe), acrescenta
os comentários um a um pelo GraphQL e, só se o usuário escolheu um evento,
envia. Comentário por comentário dá o resultado de cada um e permite refazer
depois de uma falha sem duplicar o que já foi.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

import review_diff
import review_store as store

GH = os.environ.get("PR_REVIEW_GH", "gh")
EVENTS = ("PENDING", "COMMENT", "APPROVE", "REQUEST_CHANGES")


class GitHubError(RuntimeError):
    """Falha ao falar com o GitHub (rede, permissão, validação). A mensagem vem do gh."""


def gh(*args: str, input_data: dict | None = None) -> dict | list | str | None:
    proc = subprocess.run([GH, *args], input=json.dumps(input_data) if input_data is not None else None,
                          capture_output=True, text=True, timeout=120)
    out = proc.stdout.strip()
    try:
        data = json.loads(out) if out else None
    except json.JSONDecodeError:
        data = out
    if proc.returncode != 0:
        detail = data.get("errors") or data.get("message") if isinstance(data, dict) else None
        raise GitHubError(f"{' '.join(args[:3])}: {detail or proc.stderr.strip() or out or proc.returncode}")
    return data


def graphql(query: str, **variables) -> dict:
    args = ["api", "graphql", "-f", f"query={query}"]
    for name, value in variables.items():
        if value is None:
            continue
        # -F converte número; texto vai com -f para "@arquivo" nunca ser lido como arquivo.
        args += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
    data = gh(*args)
    if isinstance(data, dict) and data.get("errors"):
        raise GitHubError(f"graphql: {data['errors']}")
    return data["data"]


# --- PR ------------------------------------------------------------------------

def resolve_pr(ref: str | None) -> dict:
    """Identifica o PR por número, URL ou, sem nada, pela branch atual."""
    fields = "number,url,title,headRefOid,baseRefName,headRefName,author,isDraft"
    data = gh("pr", "view", *([ref] if ref else []), "--json", fields)
    match = re.match(r"https://github\.com/([^/]+)/([^/]+)/pull/(\d+)", data["url"])
    viewer = gh("api", "user", "--jq", ".login")
    return {"owner": match.group(1), "repo": match.group(2), "number": data["number"], "url": data["url"],
            "title": data["title"], "head": data["headRefOid"], "base": data["baseRefName"],
            "head_ref": data["headRefName"], "author": (data.get("author") or {}).get("login"),
            "draft": data.get("isDraft"), "viewer": viewer,
            "own": viewer == (data.get("author") or {}).get("login")}


def repo_arg(pr: dict) -> str:
    return f"{pr['owner']}/{pr['repo']}"


def fetch_diff(pr: dict) -> str:
    proc = subprocess.run([GH, "pr", "diff", str(pr["number"]), "-R", repo_arg(pr)],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise GitHubError(f"pr diff: {proc.stderr.strip()}")
    return proc.stdout


def current_head(pr: dict) -> str:
    return gh("pr", "view", str(pr["number"]), "-R", repo_arg(pr), "--json", "headRefOid")["headRefOid"]


def changed_between(pr: dict, old: str, new: str) -> list[str]:
    data = gh("api", f"repos/{repo_arg(pr)}/compare/{old}...{new}")
    return [item["filename"] for item in data.get("files", [])]


def existing_comments(pr: dict) -> list[dict]:
    """Comentários de review já publicados no PR, de qualquer pessoa."""
    data = gh("api", f"repos/{repo_arg(pr)}/pulls/{pr['number']}/comments", "--paginate")
    return [{"author": (c.get("user") or {}).get("login"), "path": c.get("path"), "line": c.get("line"),
             "start_line": c.get("start_line"), "side": c.get("side"), "body": c.get("body"),
             "url": c.get("html_url")} for c in data or []]


PENDING_QUERY = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n){
id reviews(states:PENDING,first:5){nodes{id databaseId body author{login}
comments(first:100){totalCount nodes{path line startLine body}}}}}}}"""


def pending_review(pr: dict) -> dict | None:
    """A review pendente do usuário neste PR, se houver (o GitHub só mostra a própria)."""
    data = graphql(PENDING_QUERY, o=pr["owner"], r=pr["repo"], n=int(pr["number"]))
    nodes = data["repository"]["pullRequest"]["reviews"]["nodes"]
    mine = [n for n in nodes if (n.get("author") or {}).get("login") == pr.get("viewer")] or nodes
    if not mine:
        return None
    review = mine[0]
    return {"id": review["databaseId"], "node_id": review["id"], "body": review.get("body") or "",
            "comments": [{"path": c["path"], "line": c["line"], "start_line": c.get("startLine"),
                          "body": c["body"]} for c in review["comments"]["nodes"]],
            "total": review["comments"]["totalCount"]}


# --- plano ---------------------------------------------------------------------

def file_url(pr: dict, path: str, line: int | None = None, side: str = "RIGHT") -> str:
    """Link para o trecho na aba de arquivos do PR (âncora = sha256 do caminho)."""
    anchor = hashlib.sha256(path.encode()).hexdigest()
    suffix = f"{'L' if side == 'LEFT' else 'R'}{line}" if line else ""
    return f"{pr['url']}/files#diff-{anchor}{suffix}"


def overlaps(item: dict, other: dict) -> bool:
    if not other.get("path") or other.get("path") != item.get("path") or other.get("line") is None:
        return False
    first, last = item.get("start_line") or item["line"], item["line"]
    other_first = other.get("start_line") or other["line"]
    return other_first <= last and first <= other["line"]


def sent_items(run: Path) -> dict[str, dict]:
    """Itens já enviados nesta rodada, por (fid, vid): para refazer sem duplicar."""
    sent = {}
    for attempt in store.read_json(run / "publish.json", {"attempts": []})["attempts"]:
        for item in attempt.get("items", []):
            if item.get("status") == "sent":
                sent[f"{item['fid']}:{item['vid']}"] = item
    return sent


def compose_body(request_body: str, items: list[dict], excluded: set[int] | None = None) -> str:
    """Corpo da review: o texto que o usuário escreveu e os comentários que não cabem numa linha."""
    parts = [request_body] if request_body else []
    for item in items:
        if item["target"] == "body" and item["n"] not in (excluded or set()):
            where = f"`{item['path']}:{item['line']}`\n\n" if item["path"] else ""
            parts.append(f"{where}{item['body']}")
    return "\n\n---\n\n".join(parts)


def build_plan(run: Path, request: dict, *, head: str, existing: list[dict], pending: dict | None) -> dict:
    """Monta, sem enviar nada, exatamente o que iria ao GitHub.

    Possíveis duplicados (mesmo arquivo e linhas que se cruzam) são só avisos:
    nada é retirado por semelhança de texto. Só fica de fora, com aviso, um
    item desta rodada com a mesma versão já enviada antes.
    """
    current = store.state(run)
    info = current["meta"]
    index = store.diff_index(run)
    event = request.get("event", "PENDING")
    sent = sent_items(run)
    items, warnings, blocked = [], [], []

    if event not in EVENTS:
        blocked.append(f"evento desconhecido: {event}")
    if head != info["head"]:
        blocked.append(f"o PR mudou: revisado {info['head'][:7]}, agora {head[:7]}. Rode refresh e revalide.")
    if info.get("own") and event in ("APPROVE", "REQUEST_CHANGES"):
        blocked.append("o GitHub não deixa aprovar nem pedir mudanças no próprio PR")

    for number, entry in enumerate(store.approved(current), 1):
        version = entry["current"]
        item = {"n": number, "fid": entry["fid"], "vid": version["vid"], "title": version.get("title"),
                "path": version.get("path"), "line": version.get("line"), "side": version.get("side") or "RIGHT",
                "start_line": version.get("start_line"), "body": (version.get("comment") or "").strip(),
                "blocking": bool(version.get("blocking")), "target": "inline", "notes": []}
        if not item["body"]:
            item["notes"].append("comentário vazio: fica de fora")
            item["target"] = "skip"
        elif item["path"] is None:
            item["target"] = "body"
        else:
            problem = review_diff.validate(index, item["path"], item["line"], item["side"], item["start_line"])
            if problem:
                item["target"] = "body"
                item["notes"].append(f"vai para o corpo da review: {problem}")
        if f"{item['fid']}:{item['vid']}" in sent:
            item["target"] = "skip"
            item["notes"].append("esta versão já foi enviada nesta rodada")
        elif any(s["fid"] == item["fid"] for s in sent.values()):
            item["notes"].append("uma versão anterior já está no GitHub; apague-a lá se não quiser as duas")
        if item["path"]:
            item["url"] = file_url(info, item["path"], item["line"], item["side"])
        item["similar"] = [c for c in existing + (pending or {}).get("comments", [])
                           if item["path"] and overlaps(item, c)]
        items.append(item)

    to_send = [i for i in items if i["target"] in ("inline", "body")]
    request_body = (request.get("body") or "").strip()
    body = compose_body(request_body, items)

    if pending:
        warnings.append(f"já existe uma review pendente sua com {pending['total']} comentário(s): ela será "
                        "mantida e os novos comentários entram nela")
        if event != "PENDING":
            warnings.append("ao enviar, os comentários que já estavam na review pendente também vão junto")
        if body and pending.get("body"):
            warnings.append("o texto novo será acrescentado ao fim do corpo que a review pendente já tem")
    if event == "COMMENT" and not to_send and not body and not (pending and pending["total"]):
        blocked.append("Comment sem comentários precisa de um texto no corpo da review")
    if event == "APPROVE" and any(i["blocking"] for i in to_send):
        warnings.append("há comentário bloqueante aprovado, e o evento escolhido é Approve")
    pending_count = current["counts"]["pending"]
    if pending_count:
        warnings.append(f"{pending_count} achado(s) ainda sem decisão não serão enviados")
    if not to_send and event == "PENDING" and not body:
        warnings.append("nada a enviar: não há comentário aprovado")

    plan = {"plan_id": store.new_id(), "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "repo": repo_arg(info), "number": info["number"], "url": info["url"], "head": head, "event": event,
            "body": body, "request_body": request_body, "own": info.get("own"), "items": items,
            "pending": {k: pending[k] for k in ("id", "total", "body")} if pending else None,
            "warnings": warnings, "blocked": blocked,
            "request_id": request.get("id")}
    store.private_dir(run / "plans")
    store.write_json(run / "plans" / f"{plan['plan_id']}.json", plan)
    return plan


def preflight(run: Path, request: dict) -> dict:
    info = store.meta(run)
    head = current_head(info)
    return build_plan(run, request, head=head, existing=existing_comments(info), pending=pending_review(info))


# --- publicação ----------------------------------------------------------------

ADD_THREAD = """mutation($review:ID!,$path:String!,$line:Int!,$side:DiffSide!,$startLine:Int,$startSide:DiffSide,
$body:String!){addPullRequestReviewThread(input:{pullRequestReviewId:$review,path:$path,line:$line,side:$side,
startLine:$startLine,startSide:$startSide,body:$body}){thread{id}}}"""


def confirmation(run: Path, plan_id: str) -> dict | None:
    """A confirmação do usuário para este plano: `publish_confirm` com o texto `enviar` digitado."""
    for event in reversed(store.read_jsonl(run / "to_agent.jsonl")):
        if event.get("type") == "publish_confirm" and event.get("plan_id") == plan_id:
            return event if (event.get("typed") or "").strip().lower() == "enviar" else None
    return None


def publish(run: Path, plan_id: str) -> dict:
    """Envia o plano confirmado. Nunca apaga nem sobrescreve review pendente existente.

    Devolve o resultado item a item. Uma falha no meio não perde nada: o que
    não foi enviado continua aprovado na rodada e pode ser enviado depois.
    """
    plan = store.read_json(run / "plans" / f"{plan_id}.json")
    if not plan:
        raise ValueError(f"plano não encontrado: {plan_id}")
    confirm = confirmation(run, plan_id)
    if not confirm:
        raise PermissionError("sem confirmação: o usuário precisa digitar enviar para este plano")
    if plan["blocked"]:
        raise ValueError("plano bloqueado: " + "; ".join(plan["blocked"]))
    info = store.meta(run)
    excluded = set(confirm.get("exclude") or [])
    items = [i for i in plan["items"] if i["target"] == "inline" and i["n"] not in excluded]
    result = {"plan_id": plan_id, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "event": plan["event"],
              "items": [], "ok": False, "review_id": None, "error": None, "state": None}

    def record():
        log = store.read_json(run / "publish.json", {"attempts": []})
        log["attempts"].append(result)
        store.write_json(run / "publish.json", log)

    try:
        if current_head(info) != plan["head"]:
            raise GitHubError("o PR recebeu commits depois do plano; nada foi enviado")
        pending = pending_review(info)
        body = compose_body(plan["request_body"], plan["items"], excluded)
        if pending:
            review_id, node_id = pending["id"], pending["node_id"]
            if body:
                joined = f"{pending['body']}\n\n{body}" if pending["body"] else body
                gh("api", f"repos/{plan['repo']}/pulls/{plan['number']}/reviews/{review_id}", "--method", "PUT",
                   "-f", f"body={joined}")
                body = joined
            else:
                body = pending["body"]
        elif items or body or plan["event"] != "PENDING":
            created = gh("api", f"repos/{plan['repo']}/pulls/{plan['number']}/reviews", "--method", "POST",
                         "--input", "-", input_data={"commit_id": plan["head"], "body": body})
            review_id, node_id = created["id"], created["node_id"]
        else:
            result.update(ok=True, state="nada enviado")
            record()
            return result
        result["review_id"] = review_id
        for item in items:
            outcome = {k: item[k] for k in ("n", "fid", "vid", "path", "line", "side", "start_line")}
            try:
                data = graphql(ADD_THREAD, review=node_id, path=item["path"], line=int(item["line"]),
                               side=item["side"], startLine=item["start_line"],
                               startSide=item["side"] if item["start_line"] else None, body=item["body"])
                thread = data["addPullRequestReviewThread"]["thread"]
                if not thread:
                    raise GitHubError("o GitHub não aceitou a linha (thread nula)")
                outcome.update(status="sent", thread=thread["id"])
            except GitHubError as error:
                outcome.update(status="failed", error=str(error))
            result["items"].append(outcome)
        for item in plan["items"]:
            if item["target"] == "body" and item["n"] not in excluded:
                result["items"].append({k: item[k] for k in ("n", "fid", "vid", "path", "line")} |
                                       {"status": "sent", "in_body": True})
        if plan["event"] != "PENDING":
            if any(i["status"] == "failed" for i in result["items"]):
                raise GitHubError("houve comentário recusado; a review ficou pendente e não foi enviada")
            submitted = gh("api", f"repos/{plan['repo']}/pulls/{plan['number']}/reviews/{review_id}/events",
                           "--method", "POST", "--input", "-",
                           input_data={"event": plan["event"], **({"body": body} if body else {})})
            result["state"] = submitted.get("state")
        else:
            result["state"] = "PENDING"
        result["ok"] = not any(i["status"] == "failed" for i in result["items"])
    except GitHubError as error:
        result["error"] = str(error)
    result["url"] = plan["url"]
    record()
    return result
