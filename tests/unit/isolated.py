"""Pasta de estado temporária para os testes. Importe antes de criar qualquer rodada.

A variável PR_REVIEW_STATE só vale se ninguém importou review_store antes; como o
unittest importa todos os arquivos de teste de uma vez, o caminho é trocado direto
no módulo, e o teste se recusa a seguir se ele ainda apontar para a pasta real.
"""
import tempfile
from pathlib import Path

import review  # noqa: F401  (põe o núcleo no sys.path)
import review_store as store

REAL = Path.home() / ".local" / "state" / "pr-review"


def fresh_state() -> Path:
    store.STATE_ROOT = Path(tempfile.mkdtemp(prefix="review-test-"))
    assert store.STATE_ROOT.resolve() != REAL.resolve()
    return store.STATE_ROOT
