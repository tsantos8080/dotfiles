"""review: painel de terminal para revisar PRs do GitHub com um agente do Claude.

O núcleo (`core/`) é uma cópia dos scripts da skill assist-review (ver
docs/debt.md). Os módulos dele se importam pelo nome curto (`import
review_store`), então a pasta entra no sys.path aqui, uma vez, antes de
qualquer import do pacote.
"""

import os
import sys

CORE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)
sys.dont_write_bytecode = True


def core_command():
    """O `review.py` do núcleo (validate, send_to_ui, line_text). Carregado pelo caminho porque o nome
    `review` já é deste pacote."""
    import importlib.util

    name = "review_core_command"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, os.path.join(CORE_DIR, "review.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main() -> None:
    from review.cli import main as cli_main

    cli_main()
