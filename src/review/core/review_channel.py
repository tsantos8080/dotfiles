"""Canal entre o painel do review e o agente da sessão.

Cópia de `quiz_channel.py` do /learn-quiz (versão e9ffae30c013, ver
references/debt.md). Só mudou `default_key`, que conhece as mensagens do
review. Ao extrair a infraestrutura compartilhada, este arquivo volta a ser
um só para as duas skills.

São dois arquivos JSONL na pasta da rodada, cada um com um só escritor:

  to_ui.jsonl     agente -> painel   briefing, finding, withdraw, reply,
                                     proposal, check_result, publish_plan,
                                     publish_result, notice, end
  to_agent.jsonl  painel -> agente   ações do usuário (ver references/protocol.md)

Garantias:
- Cada mensagem vai numa única escrita, com trava (flock) e O_APPEND. Quem lê
  só considera linhas terminadas em "\\n", então nunca vê meia mensagem.
- Toda mensagem tem uma chave de idempotência (`key`). Quem lê descarta uma
  chave que já viu: se o agente repetir um envio, o painel não mostra a mesma
  coisa duas vezes.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from pathlib import Path

TO_UI = "to_ui.jsonl"
TO_AGENT = "to_agent.jsonl"


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def default_key(message: dict) -> str:
    """Chave de idempotência derivada do conteúdo.

    Briefing e fim: um por rodada. Achado: um por revisão que o agente numera
    (`rev`). Plano e resultado de publicação: um por plano. O resto: o próprio id.
    """
    kind = message.get("type")
    if kind in ("briefing", "end"):
        return kind
    if kind == "finding":
        return f"finding:{message['fid']}:{message['rev']}"
    if kind in ("publish_plan", "publish_result"):
        return f"{kind}:{message['plan_id']}"
    return message["id"]


def send(path: Path, message: dict) -> dict:
    """Grava a mensagem no fim do arquivo e devolve-a com `id`, `key` e `at` (epoch em ms)."""
    message = {"id": new_id(), **message}
    message.setdefault("key", default_key(message))
    message.setdefault("at", int(time.time() * 1000))
    line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, line)
    finally:
        os.close(fd)
    return message


class Reader:
    """Lê as mensagens novas de um arquivo do canal, sem repetir chave já vista.

    O estado (`offset` em bytes e chaves vistas) pode ser salvo e restaurado,
    para que um leitor que roda em comandos separados (o agente) continue de
    onde parou.
    """

    def __init__(self, path: Path, offset: int = 0, seen: list[str] | None = None):
        self.path = path
        self.offset = offset
        self.seen = set(seen or [])

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            data = fh.read()
        end = data.rfind(b"\n")
        if end < 0:
            return []
        chunk = data[: end + 1]
        self.offset += len(chunk)
        fresh = []
        for line in chunk.decode("utf-8").splitlines():
            if not line.strip():
                continue
            message = json.loads(line)
            key = message.get("key") or message.get("id")
            if key is not None:
                if key in self.seen:
                    continue
                self.seen.add(key)
            fresh.append(message)
        return fresh

    def state(self) -> dict:
        return {"offset": self.offset, "seen": sorted(self.seen)}
