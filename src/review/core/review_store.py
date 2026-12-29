"""Onde o review guarda as coisas, e o estado dele montado a partir do registro.

As funções de pasta e arquivo são cópia de `quiz_store.py` do /learn-quiz
(versão e9ffae30c013, ver references/debt.md). O resto (`timeline`, `state`)
é do review.

Tudo fica em ~/.local/state/pr-review (pasta 700, arquivos 600), fora do git
e dos dotfiles, porque guarda código e discussão de PRs da empresa:

  runs/<data>-<owner>-<repo>-<n>-<sessão>-<rnd>/   uma rodada
    meta.json                     PR, commit revisado, modo, sessão, painel
    diff.json                     índice do diff (review_diff.parse) do commit revisado
    to_ui.jsonl, to_agent.jsonl   o canal, que também é o registro da rodada
    agent_reader.json             até onde o agente já leu e a última ação atendida
    plans/<id>.json               planos de publicação (o que exatamente iria ao GitHub)
    publish.json                  o que já foi enviado, item a item
  sessions/<sessão>.json          qual rodada é a desta sessão do Claude Code

Nenhum token ou credencial é gravado: o `gh` cuida da autenticação.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from review_channel import TO_AGENT, TO_UI, Reader, new_id

STATE_ROOT = Path(os.environ.get("PR_REVIEW_STATE", Path.home() / ".local" / "state" / "pr-review"))
# Rodada sem `end` e mais nova que isto conta como interrompida.
UNFINISHED_MAX_AGE_DAYS = 14

# Ações do usuário que pedem algo ao agente. As outras (decide, edit, restore,
# adopt, create) só ficam registradas: o painel segue sem esperar.
WAKES_AGENT = {"chat", "perspective", "learn", "refine", "check", "publish_request",
               "publish_confirm", "quit", "closed"}


# --- arquivos (cópia do learn-quiz) ---------------------------------------------

def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def write_json(path: Path, data) -> None:
    """Escrita atômica: grava ao lado e renomeia. Quem lê vê o arquivo antigo ou o novo, nunca meio."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict]:
    return Reader(path).read()


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")[:40] or "pr"


# --- rodadas -------------------------------------------------------------------

def pr_slug(pr: dict) -> str:
    return f"{slug(pr['owner'])}-{slug(pr['repo'])}-{pr['number']}"


def create_run(pr: dict, mode: str, session: str) -> Path:
    for folder in (STATE_ROOT, STATE_ROOT / "runs", STATE_ROOT / "sessions"):
        private_dir(folder)
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{pr_slug(pr)}-{slug(session)[:8]}-{new_id()[:4]}"
    run = private_dir(STATE_ROOT / "runs" / name)
    private_dir(run / "plans")
    write_json(run / "meta.json", {**pr, "mode": mode, "session": session,
                                   "started": time.strftime("%Y-%m-%d %H:%M")})
    for name in (TO_UI, TO_AGENT):
        os.close(os.open(run / name, os.O_WRONLY | os.O_CREAT, 0o600))
    bind_session(session, run)
    return run


def bind_session(session: str, run: Path) -> None:
    private_dir(STATE_ROOT / "sessions")
    write_json(STATE_ROOT / "sessions" / f"{slug(session)}.json", {"run": str(run)})


def session_run(session: str) -> Path:
    data = read_json(STATE_ROOT / "sessions" / f"{slug(session)}.json")
    if not data:
        raise LookupError(f"nenhuma rodada ligada à sessão {session}; rode start antes")
    return Path(data["run"])


def meta(run: Path) -> dict:
    return read_json(run / "meta.json", {})


def update_meta(run: Path, **fields) -> None:
    write_json(run / "meta.json", {**meta(run), **fields})


def diff_index(run: Path) -> dict:
    return read_json(run / "diff.json", {})


def unfinished_runs(pr: dict) -> list[dict]:
    """Rodadas do PR sem `end`, das mais novas para as mais antigas."""
    folder = STATE_ROOT / "runs"
    if not folder.exists():
        return []
    limit = time.time() - UNFINISHED_MAX_AGE_DAYS * 86400
    found = []
    for run in sorted(folder.glob(f"*-{pr_slug(pr)}-*"), reverse=True):
        if run.stat().st_mtime < limit:
            continue
        current = state(run)
        if not current["finished"]:
            found.append({"run": str(run), "started": meta(run).get("started"), "head": meta(run).get("head"),
                          "counts": current["counts"]})
    return found


# --- estado --------------------------------------------------------------------

def timeline(run: Path) -> list[tuple[str, dict]]:
    """Os dois arquivos do canal numa ordem só, sem usar relógio.

    Cada mensagem do agente responde a uma ação do usuário (`reply_to`) e entra
    logo depois dela. As que não respondem a nada (briefing e achados iniciais)
    vêm primeiro. Funciona porque o painel espera o agente responder a uma ação
    que o acorda antes de registrar a próxima.
    """
    to_ui = read_jsonl(run / TO_UI)
    to_agent = read_jsonl(run / TO_AGENT)
    replies: dict[str, list] = {}
    ordered: list[tuple[str, dict]] = []
    known = {event["id"] for event in to_agent}
    for message in to_ui:
        target = message.get("reply_to")
        if target in known:
            replies.setdefault(target, []).append(("ui", message))
        else:
            ordered.append(("ui", message))
    for event in to_agent:
        ordered.append(("agent", event))
        ordered += replies.pop(event["id"], [])
    return ordered


CONTENT_FIELDS = ("title", "category", "severity", "confidence", "blocking", "kind", "origin", "path", "line",
                  "side", "start_line", "explanation", "scenario", "impact", "evidence", "assumptions",
                  "comment", "requires_check", "humanized")


def state(run: Path) -> dict:
    """Estado da rodada: achados com versões e decisões, o que está pendente e a publicação.

    Regras de aprovação (seção 12 do pedido):
    - Aceitar (`decide` accept) aprova o mérito técnico e o texto da versão atual.
    - Versão nova `editorial` (só muda a redação) mantém o mérito e derruba a
      aprovação do texto. Versão nova não editorial derruba as duas.
    - Uma decisão sobre versão que já não é a atual é ignorada (painel atrasado).
    - Achado criado pelo usuário nasce aprovado: ele mesmo escreveu.
    """
    findings: dict[str, dict] = {}
    proposals: dict[str, dict] = {}
    order: list[str] = []
    briefing = None
    finished = None
    published: list[dict] = []

    def add_version(fid: str, vid: str, by: str, content: dict, editorial: bool, note: str | None = None):
        entry = findings.get(fid)
        if entry is None:
            entry = {"fid": fid, "versions": [], "status": "pending", "merit_ok": False, "text_ok": False,
                     "invalidated": False, "withdrawn": None, "source": by if by == "user" else "agent"}
            findings[fid] = entry
            order.append(fid)
        was_approved = entry["merit_ok"] and entry["text_ok"]
        entry["versions"].append({"vid": vid, "by": by, "editorial": editorial, "note": note, **content})
        if not editorial:
            entry["merit_ok"] = False
        entry["text_ok"] = False
        if was_approved:
            entry["invalidated"] = True
        if entry["status"] == "approved":
            entry["status"] = "pending"

    def current(fid: str) -> dict:
        return findings[fid]["versions"][-1]

    for side, message in timeline(run):
        kind = message.get("type")
        if side == "ui":
            if kind == "briefing":
                briefing = message
            elif kind == "finding":
                content = {k: message.get(k) for k in CONTENT_FIELDS if k in message}
                if message["fid"] in findings:
                    content = {**{k: v for k, v in current(message["fid"]).items() if k in CONTENT_FIELDS},
                               **content}
                add_version(message["fid"], message["id"], "agent", content,
                            bool(message.get("editorial")) and message["fid"] in findings, message.get("note"))
            elif kind == "withdraw" and message.get("fid") in findings:
                entry = findings[message["fid"]]
                entry["withdrawn"] = message.get("reason") or "retirado pelo agente"
                entry["status"] = "withdrawn"
                entry["merit_ok"] = entry["text_ok"] = False
            elif kind == "proposal":
                proposals[message["id"]] = message
            elif kind == "publish_result":
                published.append(message)
            elif kind == "end":
                finished = message
            continue

        fid = message.get("fid")
        if kind == "create":
            content = {k: message.get(k) for k in CONTENT_FIELDS if message.get(k) is not None}
            content.setdefault("title", "Comentário meu")
            content.setdefault("severity", "low")
            content.setdefault("kind", "comment")
            add_version(fid, message["id"], "user", content, False)
            entry = findings[fid]
            entry.update(merit_ok=True, text_ok=True, status="approved", invalidated=False)
        elif fid not in findings:
            continue
        elif kind == "edit":
            base = {k: v for k, v in current(fid).items() if k in CONTENT_FIELDS}
            add_version(fid, message["id"], "user", {**base, "comment": message.get("comment", "")}, True,
                        "edição manual")
        elif kind == "restore":
            source = next((v for v in findings[fid]["versions"] if v["vid"] == message.get("vid")), None)
            if source:
                base = {k: v for k, v in current(fid).items() if k in CONTENT_FIELDS}
                add_version(fid, message["id"], "user", {**base, "comment": source.get("comment")}, True,
                            f"versão {message.get('vid')} recuperada")
        elif kind == "adopt":
            proposal = proposals.get(message.get("proposal_id"))
            if proposal:
                base = {k: v for k, v in current(fid).items() if k in CONTENT_FIELDS}
                changes = {k: proposal[k] for k in CONTENT_FIELDS if k in proposal}
                add_version(fid, message["id"], "agent", {**base, **changes},
                            proposal.get("editorial", True), proposal.get("note") or "refino")
        elif kind == "decide":
            entry = findings[fid]
            decision = message.get("decision")
            if decision == "discard":
                entry.update(status="discarded", text_ok=False, merit_ok=False)
            elif decision == "reopen":
                entry.update(status="pending", withdrawn=None)
            elif decision == "accept" and message.get("vid") == current(fid)["vid"]:
                entry.update(status="approved", merit_ok=True, text_ok=True, invalidated=False, withdrawn=None)

    items = [findings[fid] for fid in order]
    for entry in items:
        entry["current"] = entry["versions"][-1]
    return {
        "meta": meta(run),
        "briefing": briefing,
        "findings": items,
        "counts": counts(items),
        "waiting_for": None if finished else waiting_for(run),
        "finished": bool(finished),
        "published": published,
    }


def counts(items: list[dict]) -> dict:
    result = {"approved": 0, "pending": 0, "discarded": 0, "withdrawn": 0, "blocking_approved": 0,
              "own": 0, "invalidated": 0, "total": len(items)}
    for entry in items:
        result[entry["status"]] += 1
        result["own"] += entry["source"] == "user"
        result["invalidated"] += entry["invalidated"] and entry["status"] == "pending"
        if entry["status"] == "approved" and entry["current"].get("blocking"):
            result["blocking_approved"] += 1
    return result


def waiting_for(run: Path) -> dict | None:
    """A última ação que acorda o agente e ainda não teve resposta, ou None.

    Atendida quer dizer: alguma mensagem do agente tem `reply_to` igual ao id dela.
    """
    to_ui = read_jsonl(run / TO_UI)
    replied = {m.get("reply_to") for m in to_ui}
    actions = [e for e in read_jsonl(run / TO_AGENT) if e.get("type") in WAKES_AGENT - {"closed"}]
    if actions and actions[-1]["id"] not in replied:
        return {k: v for k, v in actions[-1].items() if k not in ("key", "at")}
    return None


def approved(current_state: dict) -> list[dict]:
    """Achados aprovados (mérito e texto da versão atual), na ordem em que apareceram."""
    return [entry for entry in current_state["findings"] if entry["status"] == "approved"]
