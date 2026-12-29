#!/usr/bin/env -S uv run -q --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["rich>=13", "prompt_toolkit>=3.0.40"]
# ///
"""Comando do /assist-review: prepara a rodada, abre o painel e é o lado do agente no canal.

Uso (S = id da sessão do Claude Code; ver SKILL.md):
  review.py runs    --pr <n|url>                    rodadas interrompidas do PR
  review.py start   --session S [--pr <n|url>] --mode padrão [--new | --resume <run>] [--worktree DIR]
  review.py lines   --session S [--path P]          onde o GitHub aceita comentário
  review.py open    --session S [--no-ui]           abre o painel (depois do briefing e dos achados prontos)
  review.py turn    --session S [< mensagens.jsonl] manda mensagens e espera a próxima ação do usuário
  review.py log     --session S < trocas.jsonl      registra trocas feitas no chat (review sem painel)
  review.py status  --session S                     achados, decisões, o que está pendente
  review.py refresh --session S                     PR recebeu commits: atualiza o diff e lista achados afetados
  review.py preflight --session S                   monta o plano da última publish_request (não envia nada)
  review.py publish --session S --plan ID           envia o plano confirmado com "enviar"
  review.py close   --session S                     fecha o popup do painel

O painel abre num popup do tmux, o mesmo mecanismo do /learn-quiz (cópia, ver references/debt.md).
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
# Sem __pycache__ na pasta da skill (ela é gerada pelo chezmoi a partir dos dotfiles).
sys.dont_write_bytecode = True

import review_channel as channel  # noqa: E402
import review_diff  # noqa: E402
import review_github as github  # noqa: E402
import review_store as store  # noqa: E402

SEVERITIES = ("critical", "high", "medium", "low", "nit")
CONFIDENCES = ("high", "medium", "low")
UI_TYPES = {"briefing", "finding", "withdraw", "reply", "proposal", "check_result", "publish_plan",
            "publish_result", "notice", "end"}

# Popup do tmux, como o do /learn-quiz (cópia, ver references/debt.md). Abaixo do
# mínimo fica apertado demais para ler e decidir; aí o review vai para o chat.
POPUP_MAX_COLS = 104  # o texto do painel vai até 100 colunas, mais as margens e a borda
POPUP_MIN_COLS, POPUP_MIN_ROWS = 70, 20
UI_PID = "ui.pid"


# --- popup (cópia do learn-quiz) --------------------------------------------------

def popup_fits(width: int, height: int) -> bool:
    """95% da janela ainda tem o mínimo? Ex.: 152x34 dá 144x32 (cabe); 72x24 dá 68x22 (não cabe)."""
    return width * 95 // 100 >= POPUP_MIN_COLS and height * 95 // 100 >= POPUP_MIN_ROWS


def ui_command(run: Path) -> str:
    script = os.path.realpath(__file__)
    uv = shutil.which("uv")
    base = [uv, "run", "-q", "--script", script] if uv else [sys.executable, script]
    # O painel precisa achar a mesma pasta de estado (nos testes ela é temporária).
    return shlex.join(["env", f"PR_REVIEW_STATE={store.STATE_ROOT}", *base, "ui", "--dir", str(run)])


def open_popup(run: Path) -> str:
    """Abre o painel num popup do tmux. Devolve o tamanho; ValueError com o motivo se não der."""
    if not os.environ.get("TMUX") or not shutil.which("tmux"):
        raise ValueError("fora do tmux")
    size = subprocess.run(["tmux", "display", "-p", "#{client_width} #{client_height}"],
                          capture_output=True, text=True)
    try:
        width, height = map(int, size.stdout.split())
    except ValueError:
        raise ValueError(f"não consegui ler o tamanho da janela: {size.stderr.strip()}") from None
    if not popup_fits(width, height):
        raise ValueError(f"janela pequena demais ({width}x{height})")
    cols = min(width * 95 // 100, POPUP_MAX_COLS)
    rows = height * 95 // 100
    # O pid de um painel anterior já fechado faria o turn achar que este fechou.
    (run / UI_PID).unlink(missing_ok=True)
    proc = subprocess.Popen(["tmux", "display-popup", "-E", "-w", str(cols), "-h", str(rows),
                             "-T", " assist-review ", ui_command(run)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    try:
        code = proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        return f"{cols}x{rows}"  # aberto, esperando o usuário
    raise ValueError(proc.stderr.read().decode(errors="replace").strip() or f"tmux saiu com {code}")


def ui_alive(run: Path) -> bool:
    """O painel ainda está rodando? Sem registro de pid (ainda abrindo, ou no chat), presume que sim."""
    pid_file = run / UI_PID
    if not pid_file.exists():
        return True
    pid = int(pid_file.read_text())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Processo zumbi (morto, esperando o pai recolher) conta como fechado.
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return True


# --- comandos do agente ----------------------------------------------------------

def emit(data) -> None:
    print(json.dumps(data, ensure_ascii=False))


def cmd_runs(args) -> None:
    for run in store.unfinished_runs(github.resolve_pr(args.pr)):
        emit(run)


def cmd_start(args) -> None:
    if args.resume:
        run = Path(args.resume)
        if not (run / "meta.json").exists():
            sys.exit(f"start: rodada não encontrada: {run}")
        store.bind_session(args.session, run)
        store.update_meta(run, session=args.session)
        # Eventos antigos (inclusive o "closed" do painel anterior) não acordam o
        # agente desta sessão; o que ficou pendente aparece no status.
        catch_up = channel.Reader(run / channel.TO_AGENT)
        catch_up.read()
        last = store.read_json(run / "agent_reader.json", {}).get("last_action")
        store.write_json(run / "agent_reader.json", {**catch_up.state(), "last_action": last})
        info = store.meta(run)
        head = github.current_head(info)
        emit({"run": str(run), "head_changed": head != info["head"], "reviewed": info["head"], "now": head})
        return
    pr = github.resolve_pr(args.pr)
    unfinished = store.unfinished_runs(pr)
    if unfinished and not args.new:
        for item in unfinished:
            emit({"type": "unfinished", **item})
        sys.exit("start: há rodada interrompida deste PR; use --resume <run> ou --new")
    run = store.create_run({**pr, "worktree": args.worktree}, args.mode, args.session)
    index = review_diff.parse(github.fetch_diff(pr))
    store.write_json(run / "diff.json", index)
    emit({"run": str(run), **{k: pr[k] for k in ("owner", "repo", "number", "title", "head", "base", "author",
                                                  "own", "draft")}, **review_diff.stats(index)})


def cmd_lines(args) -> None:
    index = store.diff_index(store.session_run(args.session))
    for path, entry in index.items():
        if args.path and path != args.path:
            continue
        emit({"path": path, "status": entry["status"], "binary": entry["binary"],
              "comment_on": review_diff.ranges(index, path)})


def cmd_open(args) -> None:
    run = store.session_run(args.session)
    if args.no_ui:
        print("ui: chat (--no-ui)")
        return
    try:
        print(f"ui: popup {open_popup(run)}")
    except ValueError as reason:
        print(f"ui: chat ({reason})")


def read_messages() -> list[dict]:
    """Uma mensagem JSON, uma lista JSON ou várias, uma por linha (JSONL)."""
    if sys.stdin.isatty():
        return []
    raw = sys.stdin.read().strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        return [json.loads(line) for line in raw.splitlines() if line.strip()]


def validate(run: Path, message: dict) -> None:
    """Recusa mensagem malformada antes de ela chegar ao painel (o agente corrige e reenvia)."""
    kind = message.get("type")
    problems = []
    if kind not in UI_TYPES:
        problems.append(f"tipo desconhecido: {kind!r}")
    elif kind == "finding":
        required = ("fid", "rev", "title", "severity", "confidence", "category", "comment")
        problems += [f for f in required if message.get(f) in (None, "")]
        if message.get("severity") not in SEVERITIES:
            problems.append(f"severity inválida: {message.get('severity')!r} (use {', '.join(SEVERITIES)})")
        if message.get("confidence") not in CONFIDENCES:
            problems.append(f"confidence inválida: {message.get('confidence')!r}")
        if message.get("path"):
            problem = review_diff.validate(store.diff_index(run), message["path"], message.get("line"),
                                           message.get("side"), message.get("start_line"))
            if problem:
                problems.append(f"{problem}. Ajuste a linha ou mande sem path (comentário geral)")
    elif kind == "proposal":
        problems += [f for f in ("fid", "comment") if not message.get(f)]
    elif kind in ("reply", "notice"):
        problems += [] if message.get("text") else ["text"]
    elif kind == "check_result":
        problems += [f for f in ("fid", "ok", "text") if f not in message]
    elif kind == "withdraw":
        problems += [] if message.get("fid") else ["fid"]
    elif kind in ("publish_plan", "publish_result"):
        if not message.get("plan_id") or not (run / "plans" / f"{message.get('plan_id')}.json").exists():
            problems.append("plan_id de um plano gerado por preflight")
    elif kind == "end":
        problems += [] if "diagnosis" in message else ["diagnosis"]
    if problems:
        sys.exit(f"turn: mensagem inválida ({kind}): {'; '.join(problems)}")


def enrich(run: Path, message: dict) -> dict:
    """Completa o que o agente não precisa redigitar: o plano e o resultado vêm dos arquivos."""
    kind = message.get("type")
    if kind == "publish_plan":
        return {**message, "plan": store.read_json(run / "plans" / f"{message['plan_id']}.json")}
    if kind == "publish_result":
        attempts = store.read_json(run / "publish.json", {"attempts": []})["attempts"]
        result = next((a for a in reversed(attempts) if a["plan_id"] == message["plan_id"]), None)
        return {**message, "result": result}
    if kind == "end":
        current = store.state(run)
        return {**message, "diagnosis": {**message["diagnosis"], "counts": current["counts"],
                                         "published": [p.get("result") for p in current["published"]]}}
    return message


def last_action(run: Path) -> str | None:
    return store.read_json(run / "agent_reader.json", {}).get("last_action")


def send_to_ui(run: Path, messages: list[dict]) -> None:
    for message in messages:
        validate(run, message)
    reply_to = last_action(run)
    for message in messages:
        if reply_to:
            message.setdefault("reply_to", reply_to)
        channel.send(run / channel.TO_UI, enrich(run, message))


def wait_user(run: Path, timeout: int) -> list[dict]:
    """Bloqueia até o usuário fazer algo que pede o agente. Guarda até onde leu."""
    state_file = run / "agent_reader.json"
    saved = store.read_json(state_file, {})
    reader = channel.Reader(run / channel.TO_AGENT, saved.get("offset", 0), saved.get("seen"))
    deadline = time.monotonic() + timeout
    events: list[dict] = []
    action = saved.get("last_action")
    while True:
        fresh = reader.read()
        events += fresh
        wakes = [e for e in fresh if e.get("type") in store.WAKES_AGENT]
        if wakes:
            action = wakes[-1]["id"]
            break
        if not ui_alive(run):
            events.append({"type": "closed", "reason": "painel fechado"})
            break
        if time.monotonic() > deadline:
            events.append({"type": "timeout"})
            break
        time.sleep(0.3)
    store.write_json(state_file, {**reader.state(), "last_action": action})
    return events


def cmd_turn(args) -> None:
    run = store.session_run(args.session)
    messages = read_messages()
    send_to_ui(run, messages)
    if any(m.get("type") == "end" for m in messages):
        emit({"type": "sent", "end": True})
        return
    for event in wait_user(run, args.timeout):
        emit({k: v for k, v in event.items() if k not in ("key", "at")})


def cmd_log(args) -> None:
    """Registra trocas feitas no chat (sem painel), com o mesmo registro do painel.

    Uma mensagem por linha, com "to": "agent" (o que o usuário fez) ou "ui" (o
    que o agente mostrou). A última ação que acorda o agente fica salva entre
    chamadas, para as respostas seguintes apontarem para ela (`reply_to`).
    """
    run = store.session_run(args.session)
    state_file = run / "agent_reader.json"
    for line in sys.stdin.read().splitlines():
        if not line.strip():
            continue
        message = json.loads(line)
        side = message.pop("to", None)
        if side == "agent":
            sent = channel.send(run / channel.TO_AGENT, message)
            if sent["type"] in store.WAKES_AGENT:
                saved = store.read_json(state_file, {})
                reader = channel.Reader(run / channel.TO_AGENT, saved.get("offset", 0), saved.get("seen"))
                reader.read()
                store.write_json(state_file, {**reader.state(), "last_action": sent["id"]})
            emit({"type": sent["type"], "id": sent["id"]})
        elif side == "ui":
            send_to_ui(run, [message])
        else:
            sys.exit(f"log: falta \"to\" (agent ou ui) em: {line[:60]}")


def cmd_status(args) -> None:
    run = store.session_run(args.session)
    current = store.state(run)
    findings = [{"fid": f["fid"], "status": f["status"], "source": f["source"], "merit_ok": f["merit_ok"],
                 "text_ok": f["text_ok"], "invalidated": f["invalidated"], "withdrawn": f["withdrawn"],
                 "vid": f["current"]["vid"], "versions": len(f["versions"]),
                 **{k: f["current"].get(k) for k in ("title", "severity", "confidence", "blocking", "path",
                                                       "line", "side", "start_line", "comment")}}
                for f in current["findings"]]
    emit({"run": str(run), "pr": current["meta"].get("url"), "head": current["meta"].get("head"),
          "has_briefing": bool(current["briefing"]), "finished": current["finished"],
          "waiting_for": current["waiting_for"], "counts": current["counts"], "findings": findings,
          "published": [p.get("result") for p in current["published"]]})


def cmd_refresh(args) -> None:
    run = store.session_run(args.session)
    info = store.meta(run)
    head = github.current_head(info)
    if head == info["head"]:
        emit({"changed": False, "head": head})
        return
    files = set(github.changed_between(info, info["head"], head))
    old_index = store.diff_index(run)
    index = review_diff.parse(github.fetch_diff(info))
    store.write_json(run / "diff.json", index)
    store.update_meta(run, head=head, previous_heads=[*info.get("previous_heads", []), info["head"]])
    affected = []
    for entry in store.state(run)["findings"]:
        version = entry["current"]
        path = version.get("path")
        if not path:
            continue
        problem = review_diff.validate(index, path, version.get("line"), version.get("side"),
                                       version.get("start_line"))
        before = line_text(old_index, version)
        after = line_text(index, version)
        if problem or before != after:
            affected.append({"fid": entry["fid"], "status": entry["status"], "path": path,
                             "line": version.get("line"), "problem": problem, "before": before, "after": after})
    emit({"changed": True, "from": info["head"], "to": head, "files_changed": sorted(files),
          "affected": affected, **review_diff.stats(index)})


def line_text(index: dict, version: dict) -> list[str] | None:
    """Texto das linhas comentadas, para saber se o trecho mudou entre dois commits."""
    rows = review_diff.snippet(index, version["path"], version.get("line"), version.get("side") or "RIGHT",
                               version.get("start_line"), around=0)
    return [row["text"] for row in rows if row["mark"]] or None


def cmd_preflight(args) -> None:
    run = store.session_run(args.session)
    request = next((e for e in reversed(store.read_jsonl(run / channel.TO_AGENT))
                    if e.get("type") == "publish_request"), None)
    if not request:
        sys.exit("preflight: não há publish_request do usuário")
    try:
        plan = github.preflight(run, request)
    except github.GitHubError as error:
        emit({"ok": False, "error": str(error)})
        return
    emit({"ok": True, **plan})


def cmd_publish(args) -> None:
    run = store.session_run(args.session)
    try:
        emit(github.publish(run, args.plan))
    except (PermissionError, ValueError) as error:
        sys.exit(f"publish: {error}")


def cmd_close(args) -> None:
    """Encerra o painel; o popup fecha junto (ele roda com -E)."""
    pid_file = store.session_run(args.session) / UI_PID
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text()), signal.SIGTERM)
        except ProcessLookupError:
            pass
    print("ok")


# --- interface -----------------------------------------------------------------

def cmd_ui(args) -> None:
    from review_ui import ReviewUi

    run = Path(args.dir)
    ui = ReviewUi(run)
    # O agente acompanha este pid para saber se o painel fechou (ui_alive).
    fd = os.open(run / UI_PID, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(str(os.getpid()))

    # Fechar o popup manda SIGHUP. Não há mais terminal: avisa o agente e sai na hora.
    def hang_up(*_):
        channel.send(run / channel.TO_AGENT, {"type": "closed"})
        os._exit(0)

    for hangup_signal in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(hangup_signal, hang_up)
    try:
        ui.main()
    except KeyboardInterrupt:
        pass
    finally:
        channel.send(run / channel.TO_AGENT, {"type": "closed"})


# --- entrada -------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(prog="review.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name, func, *, session=True):
        parsed = sub.add_parser(name)
        if session:
            parsed.add_argument("--session", default=os.environ.get("CLAUDE_SESSION_ID") or "manual")
        parsed.set_defaults(func=func)
        return parsed

    command("runs", cmd_runs, session=False).add_argument("--pr")
    start = command("start", cmd_start)
    start.add_argument("--pr")
    start.add_argument("--mode", default="padrão")
    start.add_argument("--new", action="store_true")
    start.add_argument("--resume")
    start.add_argument("--worktree")
    command("lines", cmd_lines).add_argument("--path")
    command("open", cmd_open).add_argument("--no-ui", action="store_true")
    command("turn", cmd_turn).add_argument("--timeout", type=int, default=540)
    command("log", cmd_log)
    command("status", cmd_status)
    command("refresh", cmd_refresh)
    command("preflight", cmd_preflight)
    command("publish", cmd_publish).add_argument("--plan", required=True)
    command("close", cmd_close)
    command("ui", cmd_ui, session=False).add_argument("--dir", required=True)

    args = parser.parse_args()
    try:
        args.func(args)
    except LookupError as error:
        sys.exit(f"{args.command}: {error}")
    except github.GitHubError as error:
        sys.exit(f"{args.command}: GitHub: {error}")


if __name__ == "__main__":
    main()
