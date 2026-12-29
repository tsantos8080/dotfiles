"""Onde o quiz guarda as coisas, e o resumo do progresso a partir delas.

Tudo fica em ~/.local/state/task-quiz (pasta 700, arquivos 600), fora do git
e dos dotfiles, porque guarda respostas sobre tarefas da empresa:

  runs/<data>-<chave>-<sessão>/   uma rodada
    meta.json                     chave, modo, sessão, início, popup
    plan.json                     plano do avaliador (perguntas, critérios); a interface não lê
    to_ui.jsonl, to_agent.jsonl   o canal (quiz_channel), que também é o registro da rodada
    metrics.jsonl                 latência medida pela interface
    agent_reader.json             até onde o agente já leu
  sessions/<sessão>.json          qual rodada é a desta sessão do Claude Code
  history/<chave>.jsonl           um diagnóstico por rodada terminada, para --retry

Cada sessão do Claude Code aponta para a sua rodada, então duas sessões fazendo
quiz ao mesmo tempo (até da mesma tarefa) não se misturam.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import time
from pathlib import Path

from quiz_channel import TO_AGENT, TO_UI, Reader, new_id

STATE_ROOT = Path(os.environ.get("TASK_QUIZ_STATE", Path.home() / ".local" / "state" / "task-quiz"))
# Rodada sem diagnóstico e mais nova que isto conta como interrompida.
UNFINISHED_MAX_AGE_HOURS = 72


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


def append_jsonl(path: Path, entry: dict) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:40] or "atividade"


# --- rodadas -------------------------------------------------------------------

def create_run(key: str, mode: str, session: str) -> Path:
    for folder in (STATE_ROOT, STATE_ROOT / "runs", STATE_ROOT / "sessions", STATE_ROOT / "history"):
        private_dir(folder)
    # O sufixo aleatório separa duas rodadas abertas no mesmo segundo.
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{slug(key)}-{slug(session)[:8]}-{new_id()[:4]}"
    run = private_dir(STATE_ROOT / "runs" / name)
    write_json(run / "meta.json", {"key": key, "mode": mode, "session": session,
                                   "started": time.strftime("%Y-%m-%d %H:%M")})
    for name in (TO_UI, TO_AGENT, "metrics.jsonl"):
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


def unfinished_runs(key: str) -> list[dict]:
    """Rodadas da chave sem diagnóstico, das mais novas para as mais antigas."""
    folder = STATE_ROOT / "runs"
    if not folder.exists():
        return []
    limit = time.time() - UNFINISHED_MAX_AGE_HOURS * 3600
    found = []
    for run in sorted(folder.glob(f"*-{slug(key)}-*"), reverse=True):
        if run.stat().st_mtime < limit:
            continue
        progress = summarize(run)
        if not progress["finished"]:
            found.append({"run": str(run), "started": meta(run).get("started"),
                          "answered": progress["answered"], "asked": len(progress["questions"])})
    return found


# --- progresso -----------------------------------------------------------------

def summarize(run: Path) -> dict:
    """Estado da rodada, montado só a partir do registro do canal.

    Devolve as perguntas na ordem em que foram feitas, cada uma com a última
    resposta, como ela foi dada (`assist`) e o estado da avaliação, além do que
    está pendente (`waiting_for`: "answer", "feedback", "agent" ou None).
    """
    to_ui = read_jsonl(run / TO_UI)
    to_agent = read_jsonl(run / TO_AGENT)
    questions: dict[str, dict] = {}
    answers: dict[str, dict] = {}

    # Pergunta embutida num feedback só foi vista se o usuário seguiu para ela
    # (respondeu ou pulou); se ele pediu outra pergunta antes, ela não conta.
    reached = {e.get("qid") for e in to_agent if e.get("type") in ("answer", "skip")}
    for message in to_ui:
        embedded = message.get("next") if message.get("type") == "feedback" else None
        if embedded and embedded.get("qid") not in reached:
            embedded = None
        for question in filter(None, [message if message.get("type") == "question" else None, embedded]):
            questions.setdefault(question["qid"], {
                "qid": question["qid"], "dimension": question.get("dimension"),
                "text": question.get("text"), "kind": question.get("kind", "new"),
                "about": question.get("about"), "answer": None, "assist": None, "verdict": None,
            })
    for event in to_agent:
        if event.get("type") in ("answer", "skip") and event.get("qid") in questions:
            answers[event["id"]] = event
            entry = questions[event["qid"]]
            entry["answer"] = event.get("text") if event["type"] == "answer" else None
            entry["assist"] = event.get("assist")
            entry["verdict"] = None
    for message in to_ui:
        if message.get("type") == "feedback" and message.get("answer_id") in answers:
            questions[answers[message["answer_id"]]["qid"]]["verdict"] = message.get("verdict")

    ordered = list(questions.values())
    finished = any(m.get("type") == "end" for m in to_ui)
    return {
        "key": meta(run).get("key"),
        "mode": meta(run).get("mode"),
        "finished": finished,
        "questions": ordered,
        "answered": sum(1 for q in ordered if q["verdict"] or q["answer"]),
        "waiting_for": None if finished else waiting_for(to_ui, to_agent),
        "doubts": sum(1 for e in to_agent if e.get("type") == "ask"),
        "closed": bool(to_agent) and to_agent[-1].get("type") == "closed",
    }


USER_ACTIONS = {"answer", "skip", "next", "retry", "quit", "ask"}


def waiting_for(to_ui: list[dict], to_agent: list[dict]) -> str:
    """Quem precisa agir agora: "agent", "feedback" (o agente deve avaliar), "reply" (o agente
    deve responder uma dúvida), "answer" ou "user".

    Não usa o horário: a última ação do usuário está atendida quando alguma
    mensagem do avaliador responde a ela (`reply_to`, ou `answer_id` no feedback).
    """
    actions = [e for e in to_agent if e.get("type") in USER_ACTIONS]
    replied = {m.get("reply_to") for m in to_ui} | {m.get("answer_id") for m in to_ui}
    if actions and actions[-1]["id"] not in replied:
        pending = {"answer": "feedback", "skip": "feedback", "ask": "reply"}
        return pending.get(actions[-1]["type"], "agent")
    if not to_ui:
        return "agent"
    return "answer" if to_ui[-1].get("type") == "question" else "user"


def counts(progress: dict) -> dict:
    """Contagens determinísticas para o diagnóstico: estados e tipo de ajuda."""
    verdicts: dict[str, int] = {}
    assists: dict[str, int] = {}
    for question in progress["questions"]:
        if question["verdict"]:
            verdicts[question["verdict"]] = verdicts.get(question["verdict"], 0) + 1
        if question["assist"]:
            assists[question["assist"]] = assists.get(question["assist"], 0) + 1
    dimensions = list(dict.fromkeys(q["dimension"] for q in progress["questions"] if q["dimension"]))
    return {"verdicts": verdicts, "assists": assists, "dimensions": dimensions,
            "answered": sum(verdicts.values()), "asked": len(progress["questions"]),
            "doubts": progress.get("doubts", 0)}


# --- métricas e histórico ------------------------------------------------------

def record_latency(run: Path, qid: str, kind: str, ms: int) -> None:
    append_jsonl(run / "metrics.jsonl", {"qid": qid, "kind": kind, "ms": ms, "at": int(time.time() * 1000)})


def latency(run: Path) -> dict | None:
    """Tempo entre a interface mandar uma ação e receber a resposta do avaliador, em segundos."""
    values = [m["ms"] / 1000 for m in read_jsonl(run / "metrics.jsonl") if m.get("kind") == "evaluation"]
    if not values:
        return None
    return {"n": len(values), "median": round(statistics.median(values), 1), "max": round(max(values), 1)}


def save_history(run: Path, diagnosis: dict) -> None:
    info = meta(run)
    progress = summarize(run)
    entry = {
        "key": info.get("key"), "mode": info.get("mode"), "started": info.get("started"),
        "ended": time.strftime("%Y-%m-%d %H:%M"), "run": str(run),
        "questions": [{k: q[k] for k in ("qid", "dimension", "text", "kind", "assist", "verdict")}
                      for q in progress["questions"]],
        "diagnosis": diagnosis, "latency": latency(run),
    }
    private_dir(STATE_ROOT / "history")
    append_jsonl(STATE_ROOT / "history" / f"{slug(info.get('key', 'sem-chave'))}.jsonl", entry)


def history(key: str, last: int) -> list[dict]:
    return read_jsonl(STATE_ROOT / "history" / f"{slug(key)}.jsonl")[-last:]
