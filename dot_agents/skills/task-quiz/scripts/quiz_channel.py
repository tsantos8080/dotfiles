"""Canal entre a interface do quiz e o avaliador (hoje, o agente da sessão).

São dois arquivos JSONL na pasta da rodada, cada um com um só escritor:

  to_ui.jsonl     avaliador -> interface   question, feedback, reply, notice, end
  to_agent.jsonl  interface -> avaliador   answer, skip, hint, next, retry,
                                           ask, quit, closed

Garantias:
- Cada mensagem vai numa única escrita, com trava (flock) e O_APPEND. Quem lê
  só considera linhas terminadas em "\\n", então nunca vê meia mensagem.
- Toda mensagem tem uma chave de idempotência (`key`). Quem lê descarta uma
  chave que já viu. Assim, se o agente repetir um envio (por exemplo, ao
  refazer um comando que falhou no meio), a interface não mostra a mesma
  pergunta duas vezes, e vice-versa.

O canal não sabe o que é pergunta nem avaliação: só entrega mensagens. Trocar
o avaliador (por exemplo, por um processo headless) não muda este arquivo nem
a interface.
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
    """Chave de idempotência derivada do conteúdo, para o avaliador não ter de inventar uma.

    Pergunta: uma por `qid`. Feedback: um por resposta avaliada (`answer_id`).
    Fim: um por rodada. O resto: o próprio id (nunca se repete).
    """
    kind = message.get("type")
    if kind == "question":
        return f"question:{message['qid']}"
    if kind == "feedback":
        return f"feedback:{message['answer_id']}"
    if kind == "end":
        return "end"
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
