"""Rodadas de review e o estado que a tela inicial mostra.

Uma rodada é uma pasta em <estado>/runs (formato da skill assist-review). O
`review` acrescenta ao meta.json:
  agent_session   id da sessão do Claude desta rodada (retomada com resume)
  agent_started   a sessão já existe no Claude (usa resume em vez de criar)
  status          queued, analyzing, ready ou failed (gravado pelo worker)
  error           motivo da falha, quando houver

O estado exibido junta esse campo, o registro da rodada e se o worker está vivo.
O worker vivo é detectado pela trava `worker.lock` (flock), não por pid: um pid
reaproveitado pelo sistema não engana.
"""

from __future__ import annotations

import fcntl
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import review_channel as channel
import review_store as store

NOT_ANALYZED, QUEUED, ANALYZING, WAITING, REVIEWING, PUBLISHED, FAILED = (
    "not_analyzed", "queued", "analyzing", "waiting", "reviewing", "published", "failed")
LABELS = {NOT_ANALYZED: "Não analisado", QUEUED: "Na fila", ANALYZING: "Analisando",
          WAITING: "Aguardando sua revisão", REVIEWING: "Em revisão", PUBLISHED: "Publicado", FAILED: "Falha"}
USER_DECISIONS = {"decide", "edit", "restore", "adopt", "create"}


@dataclass
class RunStatus:
    code: str
    detail: str = ""

    @property
    def label(self) -> str:
        return LABELS[self.code]


def runs_root() -> Path:
    return store.STATE_ROOT / "runs"


def pr_key(info: dict) -> str:
    return f"{info.get('owner')}/{info.get('repo')}#{info.get('number')}"


def latest_runs() -> dict[str, Path]:
    """A rodada mais nova de cada PR (o nome da pasta começa pela data)."""
    found: dict[str, Path] = {}
    if not runs_root().exists():
        return found
    for run in sorted(runs_root().iterdir()):
        if (run / "meta.json").exists():
            found[pr_key(store.meta(run))] = run
    return found


def create(pr: dict, mode: str) -> Path:
    session = str(uuid.uuid4())
    run = store.create_run(pr, mode, f"review-{session}")
    store.update_meta(run, agent_session=session, agent_started=False, status=QUEUED, created_by="review")
    return run


def worker_alive(run: Path) -> bool:
    lock = run / "worker.lock"
    if not lock.exists():
        return False
    with open(lock, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
    return False


def worker_pid(run: Path) -> int | None:
    try:
        return int((run / "worker.pid").read_text())
    except (FileNotFoundError, ValueError):
        return None


def status(run: Path | None) -> RunStatus:
    if run is None:
        return RunStatus(NOT_ANALYZED)
    info = store.meta(run)
    current = store.state(run)
    alive = worker_alive(run)
    saved = info.get("status")
    if any((p.get("result") or {}).get("ok") for p in current["published"]):
        return RunStatus(PUBLISHED)
    if saved in (QUEUED, ANALYZING):
        if alive:
            return RunStatus(saved)
        return RunStatus(FAILED, "interrompida")
    if saved == FAILED:
        return RunStatus(FAILED, info.get("error", ""))
    if not current["briefing"]:
        return RunStatus(NOT_ANALYZED) if not alive else RunStatus(ANALYZING)
    counts = current["counts"]
    detail = f"{counts['pending']} pendentes" if counts["pending"] else "nada pendente"
    acted = any(e.get("type") in USER_DECISIONS for e in store.read_jsonl(run / channel.TO_AGENT))
    return RunStatus(REVIEWING if acted else WAITING, detail)
