"""Lê o diff unificado de um PR e diz onde o GitHub aceita comentário.

O GitHub só aceita comentário em linha que aparece no diff (testado em
29/12/2026 no sandbox: uma linha fora do diff faz a criação da review inteira
falhar com 422 "Line could not be resolved"). Regras usadas aqui:

- RIGHT: linha adicionada (+) ou de contexto ( ), numerada pela versão nova.
- LEFT: linha removida (-) ou de contexto ( ), numerada pela versão antiga.
  A documentação fala só em removidas, mas o GitHub aceitou LEFT 22-24 com a
  24 sendo contexto (sandbox, 29/12/2026).
- Várias linhas: início e fim no mesmo hunk e do mesmo lado.

Ex.: no hunk "@@ -18,12 +19,13 @@", a primeira linha de contexto é a 19 do
lado RIGHT; uma linha "-" logo depois é a 19 do lado LEFT (contando da 18).
"""

from __future__ import annotations

import re

HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse(diff_text: str) -> dict:
    """Índice do diff: {caminho: {"hunks": [...], "status": ..., "old_path": ...}}.

    Cada hunk tem `header` e `lines`, uma lista de
    {"kind": "+"|"-"|" ", "old": int|None, "new": int|None, "text": str}.
    Arquivo binário fica com `binary: True` e sem hunks.
    """
    files: dict[str, dict] = {}
    current: dict | None = None
    hunk: dict | None = None
    old_no = new_no = 0
    old_path = new_path = None
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            match = re.match(r"diff --git a/(.*) b/(.*)$", raw)
            old_path, new_path = (match.group(1), match.group(2)) if match else (None, None)
            current = {"hunks": [], "status": "modified", "old_path": old_path, "binary": False}
            files[new_path or old_path or raw] = current
            hunk = None
            continue
        if current is None:
            continue
        if hunk is None or not raw[:1] in ("+", "-", " ", "\\"):
            if raw.startswith("new file mode"):
                current["status"] = "added"
            elif raw.startswith("deleted file mode"):
                current["status"] = "deleted"
            elif raw.startswith("rename from "):
                current["status"] = "renamed"
            elif raw.startswith("Binary files "):
                current["binary"] = True
        if raw.startswith("--- ") and hunk is None:
            continue
        if raw.startswith("+++ ") and hunk is None:
            target = raw[4:]
            if target != "/dev/null" and target.startswith("b/"):
                path = target[2:]
                if path != new_path:
                    files[path] = files.pop(new_path or old_path)
                    new_path = path
            continue
        match = HUNK.match(raw)
        if match:
            old_no, new_no = int(match.group(1)), int(match.group(2))
            hunk = {"header": raw, "lines": []}
            current["hunks"].append(hunk)
            continue
        if hunk is None:
            continue
        kind, text = raw[:1], raw[1:]
        if kind == "\\":  # "\ No newline at end of file"
            continue
        if kind == "+":
            hunk["lines"].append({"kind": "+", "old": None, "new": new_no, "text": text})
            new_no += 1
        elif kind == "-":
            hunk["lines"].append({"kind": "-", "old": old_no, "new": None, "text": text})
            old_no += 1
        elif kind == " " or raw == "":
            hunk["lines"].append({"kind": " ", "old": old_no, "new": new_no, "text": text})
            old_no += 1
            new_no += 1
        else:
            hunk = None
    return files


def _hunk_of(index: dict, path: str, line: int, side: str) -> int | None:
    """Número do hunk em que a linha aceita comentário daquele lado, ou None."""
    entry = index.get(path)
    if not entry:
        return None
    for number, hunk in enumerate(entry["hunks"]):
        for item in hunk["lines"]:
            if side == "RIGHT" and item["kind"] in ("+", " ") and item["new"] == line:
                return number
            if side == "LEFT" and item["kind"] in ("-", " ") and item["old"] == line:
                return number
    return None


def validate(index: dict, path: str | None, line: int | None, side: str | None = "RIGHT",
             start_line: int | None = None) -> str | None:
    """None se o GitHub aceita comentário nesse lugar; senão, o motivo em português.

    `path` None quer dizer comentário geral (vai no corpo da review): sempre aceito.
    """
    if path is None:
        return None
    if path not in index:
        return f"{path} não está no diff do PR"
    if line is None:
        return "falta a linha"
    side = side or "RIGHT"
    if side not in ("LEFT", "RIGHT"):
        return f"lado inválido: {side}"
    end_hunk = _hunk_of(index, path, line, side)
    if end_hunk is None:
        kind = "removida ou de contexto" if side == "LEFT" else "adicionada ou de contexto"
        return f"{path}:{line} não é linha {kind} no diff ({side}); comentários válidos: {ranges(index, path)}"
    if start_line is not None:
        if start_line >= line:
            return "start_line precisa ser menor que line"
        if _hunk_of(index, path, start_line, side) != end_hunk:
            return f"{path}:{start_line}-{line} precisa estar num só hunk, do mesmo lado"
    return None


def ranges(index: dict, path: str) -> str:
    """Faixas comentáveis do arquivo, para mensagens de erro. Ex.: "R5-11 L5-10 R19-31 L18-29"."""
    parts = []
    for hunk in index.get(path, {}).get("hunks", []):
        for side, kinds, key in (("R", ("+", " "), "new"), ("L", ("-", " "), "old")):
            numbers = [item[key] for item in hunk["lines"] if item["kind"] in kinds]
            for start, end in _runs(numbers):
                parts.append(f"{side}{start}" if start == end else f"{side}{start}-{end}")
    return " ".join(parts) or "nenhuma"


def _runs(numbers: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], number)
        else:
            runs.append((number, number))
    return runs


def snippet(index: dict, path: str, line: int, side: str = "RIGHT", start_line: int | None = None,
            around: int = 2) -> list[dict]:
    """Linhas do hunk em volta do trecho, com `mark` nas linhas comentadas."""
    number = _hunk_of(index, path, line, side or "RIGHT")
    if number is None:
        return []
    lines = index[path]["hunks"][number]["lines"]
    first = start_line or line

    def commented(item: dict) -> bool:
        if side == "LEFT":
            return item["kind"] != "+" and first <= item["old"] <= line
        return item["kind"] != "-" and first <= item["new"] <= line

    positions = [i for i, item in enumerate(lines) if commented(item)]
    if not positions:
        return []
    low, high = max(0, positions[0] - around), min(len(lines), positions[-1] + around + 1)
    return [{**item, "mark": i in positions} for i, item in enumerate(lines[low:high], low)]


def stats(index: dict) -> dict:
    """Arquivos, linhas adicionadas e removidas."""
    added = removed = 0
    for entry in index.values():
        for hunk in entry["hunks"]:
            for item in hunk["lines"]:
                added += item["kind"] == "+"
                removed += item["kind"] == "-"
    return {"files": len(index), "additions": added, "deletions": removed}


def parse_spec(spec: str) -> tuple[int, str, int | None]:
    """Lê o trecho que o usuário digita no painel: "24", "R22-24", "L23".

    Sem letra é o lado novo (RIGHT). Devolve (line, side, start_line).
    ValueError se não entender.
    """
    match = re.fullmatch(r"\s*([LRlr])?\s*(\d+)(?:\s*-\s*(\d+))?\s*", spec or "")
    if not match:
        raise ValueError("use 24, R22-24 (lado novo) ou L23 (linha removida)")
    side = "LEFT" if (match.group(1) or "R").upper() == "L" else "RIGHT"
    first, last = int(match.group(2)), match.group(3)
    if last is None:
        return first, side, None
    return int(last), side, first
