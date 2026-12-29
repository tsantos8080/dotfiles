"""Vagas de análise sem daemon: um arquivo por vaga, ocupado com flock.

A trava é do kernel: ocupar a vaga é atômico (duas análises disparadas juntas
não pegam a mesma) e ela se solta sozinha quando o processo morre, então não
sobra vaga presa por processo que caiu. Quem espera segura antes a trava da
fila (`queue.lock`), para só um processo por vez disputar as vagas; assim a
ordem de chegada costuma ser respeitada (o Linux não garante FIFO no flock).
"""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path
from typing import IO, Callable

import review_store as store


def _open(path: Path) -> IO:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    return os.fdopen(fd, "r+")


def try_slot(folder: Path, limit: int) -> IO | None:
    """Tenta ocupar uma vaga livre. Devolve o arquivo aberto (a vaga dura enquanto ele estiver aberto)."""
    store.private_dir(folder)
    for number in range(limit):
        handle = _open(folder / f"slot-{number}.lock")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            continue
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        return handle
    return None


def acquire(folder: Path, limit: int, *, poll: float = 1.0, cancelled: Callable[[], bool] = lambda: False) -> IO | None:
    """Espera uma vaga. Devolve None se `cancelled()` ficar verdadeiro antes."""
    store.private_dir(folder)
    queue = _open(folder / "queue.lock")
    try:
        while True:
            try:
                fcntl.flock(queue, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if cancelled():
                    return None
                time.sleep(poll)
        while True:
            slot = try_slot(folder, limit)
            if slot:
                return slot
            if cancelled():
                return None
            time.sleep(poll)
    finally:
        queue.close()  # solta a trava da fila; a vaga continua com quem a pegou


def busy(folder: Path, limit: int) -> int:
    """Quantas vagas estão ocupadas agora (só para mostrar)."""
    used = 0
    for number in range(limit):
        path = folder / f"slot-{number}.lock"
        if not path.exists():
            continue
        handle = _open(path)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(handle, fcntl.LOCK_UN)
        except BlockingIOError:
            used += 1
        finally:
            handle.close()
    return used
