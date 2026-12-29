#!/usr/bin/env -S uv run -q --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["rich>=13", "prompt_toolkit>=3.0.40"]
# ///
"""Comando do /learn-quiz: abre a interface e é o lado do agente no canal.

Uso (S = id da sessão do Claude Code; ver SKILL.md):
  quiz.py runs    --key PTB-7114                 rodadas interrompidas da chave
  quiz.py history --key PTB-7114 [--last 3]      diagnósticos anteriores (para --retry)
  quiz.py start   --session S --key PTB-7114 --mode padrão [--new | --resume <run>] [--no-ui]
  quiz.py plan    --session S < plano.json       guarda o plano (perguntas, critérios); --show mostra
  quiz.py turn    --session S [< mensagem.json]  manda a mensagem e espera a próxima ação do usuário
  quiz.py log     --session S < trocas.jsonl     registra uma troca feita no chat (quiz sem popup)
  quiz.py status  --session S                    o que já foi perguntado, respondido e avaliado
  quiz.py close   --session S                    fecha o popup

Mensagens que o `turn` aceita (formato completo no SKILL.md): question,
feedback, reply (resposta a uma dúvida), notice e end. Com `end`, o `turn` não espera: grava o histórico e
volta. O que ele imprime são as ações do usuário, um JSON por linha, sem os
campos internos do canal.

Saídas do `turn` além das ações: {"type": "timeout"} (ninguém agiu dentro do
--timeout; chame `turn` de novo sem mensagem) e {"type": "closed"} (o popup
foi fechado).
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

import quiz_channel as channel  # noqa: E402
import quiz_store as store  # noqa: E402

VERDICTS = {"correct", "partial", "incorrect", "not_recalled", "not_assessable"}
# Ações do usuário que pedem algo ao avaliador. "hint" só acompanha a resposta.
WAKES_AGENT = {"answer", "skip", "next", "retry", "quit", "ask", "closed"}

# O mesmo popup do /task-overview. Abaixo do mínimo fica apertado demais para
# ler e responder; aí o quiz vai para o chat.
POPUP_MAX_COLS = 100  # mais largo que isso, as linhas ficam longas demais para ler
POPUP_MIN_COLS, POPUP_MIN_ROWS = 70, 20
UV_FALLBACK = os.path.expanduser("~/.local/share/mise/shims/uv")
UI_PID = "ui.pid"


# --- popup ---------------------------------------------------------------------

def popup_fits(width: int, height: int) -> bool:
    """95% da janela ainda tem o mínimo? Ex.: 152x34 dá 144x32 (cabe); 72x24 dá 68x22 (não cabe)."""
    return width * 95 // 100 >= POPUP_MIN_COLS and height * 95 // 100 >= POPUP_MIN_ROWS


def ui_command(run: Path) -> str:
    script = os.path.realpath(__file__)
    uv = shutil.which("uv") or (UV_FALLBACK if os.access(UV_FALLBACK, os.X_OK) else None)
    base = [uv, "run", "-q", "--script", script] if uv else [sys.executable, script]
    return shlex.join(base + ["ui", "--dir", str(run)])


def open_popup(run: Path) -> str:
    """Abre a interface num popup do tmux. Devolve o tamanho; ValueError com o motivo se não der."""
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
    proc = subprocess.Popen(["tmux", "display-popup", "-E", "-w", str(cols), "-h", str(rows),
                             "-T", " learn-quiz ", ui_command(run)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    try:
        code = proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        return f"{cols}x{rows}"  # aberto, esperando o usuário
    raise ValueError(proc.stderr.read().decode(errors="replace").strip() or f"tmux saiu com {code}")


def ui_alive(run: Path) -> bool:
    """A interface ainda está rodando? Sem registro de pid (ainda abrindo, ou no chat), presume que sim."""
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
    except (OSError, IndexError):
        return True


# --- comandos do agente ----------------------------------------------------------

def emit(data) -> None:
    print(json.dumps(data, ensure_ascii=False))


def cmd_runs(args) -> None:
    for run in store.unfinished_runs(args.key):
        emit(run)


def cmd_history(args) -> None:
    entries = store.history(args.key, args.last)
    for entry in entries:
        emit(entry)
    if not entries:
        emit({"type": "empty", "key": args.key})


def cmd_start(args) -> None:
    if args.resume:
        run = Path(args.resume)
        if not (run / "meta.json").exists():
            sys.exit(f"start: rodada não encontrada: {run}")
        store.bind_session(args.session, run)
        store.update_meta(run, session=args.session)
        (run / UI_PID).unlink(missing_ok=True)
        # Eventos antigos (inclusive o "closed" do popup anterior) não devem
        # acordar o agente desta sessão; o que ficou pendente aparece no status.
        catch_up = channel.Reader(run / channel.TO_AGENT)
        catch_up.read()
        store.write_json(run / "agent_reader.json", catch_up.state())
    else:
        unfinished = store.unfinished_runs(args.key)
        if unfinished and not args.new:
            for item in unfinished:
                emit({"type": "unfinished", **item})
            sys.exit("start: há rodada interrompida desta chave; use --resume <run> ou --new")
        run = store.create_run(args.key, args.mode, args.session)
    print(f"run: {run}")
    if args.no_ui:
        print("ui: chat (--no-ui)")
        return
    try:
        print(f"ui: popup {open_popup(run)}")
    except ValueError as reason:
        print(f"ui: chat ({reason})")


def cmd_plan(args) -> None:
    run = store.session_run(args.session)
    if args.show:
        emit(store.read_json(run / "plan.json", {}))
        return
    store.write_json(run / "plan.json", json.load(sys.stdin))
    print("plano salvo")


def read_message() -> dict | None:
    if sys.stdin.isatty():
        return None
    raw = sys.stdin.read().strip()
    return json.loads(raw) if raw else None


def validate(message: dict) -> None:
    kind = message.get("type")
    problems = []
    if kind == "question":
        problems += [f for f in ("qid", "text", "number", "total") if f not in message]
    elif kind == "feedback":
        problems += [f for f in ("answer_id", "verdict") if f not in message]
        if message.get("verdict") not in VERDICTS:
            problems.append(f"verdict inválido: {message.get('verdict')!r}")
        if message.get("next"):
            validate(message["next"])
    elif kind == "end":
        problems += [] if "diagnosis" in message else ["diagnosis"]
    elif kind == "reply":
        problems += [] if message.get("text") else ["text"]
    elif kind != "notice":
        problems.append(f"tipo desconhecido: {kind!r}")
    if problems:
        sys.exit(f"turn: mensagem inválida ({kind}): {', '.join(problems)}")


def finish(run: Path, message: dict) -> dict:
    """Completa o diagnóstico com as contagens tiradas do registro e guarda no histórico."""
    progress = store.summarize(run)
    stats = store.counts(progress)
    stats["questions"] = [{k: q[k] for k in ("dimension", "kind", "assist", "verdict")}
                          for q in progress["questions"]]
    diagnosis = {**message["diagnosis"], "stats": stats}
    store.save_history(run, diagnosis)
    return {**message, "diagnosis": diagnosis}


def wait_user(run: Path, timeout: int) -> list[dict]:
    """Bloqueia até o usuário fazer algo que pede o avaliador. Guarda até onde leu."""
    state_file = run / "agent_reader.json"
    state = store.read_json(state_file, {})
    reader = channel.Reader(run / channel.TO_AGENT, state.get("offset", 0), state.get("seen"))
    deadline = time.monotonic() + timeout
    events: list[dict] = []
    last_action = state.get("last_action")
    while True:
        fresh = reader.read()
        events += fresh
        wakes = [e for e in fresh if e.get("type") in WAKES_AGENT]
        if wakes:
            # A próxima mensagem do agente responde a esta ação (reply_to).
            last_action = wakes[-1]["id"]
            break
        if not ui_alive(run):
            events.append({"type": "closed", "reason": "interface encerrada"})
            break
        if time.monotonic() > deadline:
            events.append({"type": "timeout"})
            break
        time.sleep(0.3)
    store.write_json(state_file, {**reader.state(), "last_action": last_action})
    return events


def last_user_action(run: Path) -> str | None:
    return store.read_json(run / "agent_reader.json", {}).get("last_action")


def cmd_turn(args) -> None:
    run = store.session_run(args.session)
    message = read_message()
    if message:
        validate(message)
        if last_user_action(run):
            message.setdefault("reply_to", last_user_action(run))
        if message["type"] == "end":
            channel.send(run / channel.TO_UI, finish(run, message))
            print("diagnóstico enviado e salvo no histórico")
            return
        channel.send(run / channel.TO_UI, message)
    for event in wait_user(run, args.timeout):
        emit({k: v for k, v in event.items() if k not in ("key", "at")})


def cmd_log(args) -> None:
    """Registra uma troca feita no chat (sem popup), para o quiz no chat ter o mesmo registro.

    Uma mensagem por linha, cada uma com "to": "agent" (o que o usuário fez:
    answer, skip, hint, quit) ou "ui" (o que o agente mandou: question,
    feedback, end). Feedback sem `answer_id` se refere à última resposta
    registrada antes dele. Imprime o id de cada ação do usuário registrada.
    """
    run = store.session_run(args.session)
    last_action = None
    for line in sys.stdin.read().splitlines():
        if not line.strip():
            continue
        message = json.loads(line)
        side = message.pop("to", None)
        if side == "agent":
            sent = channel.send(run / channel.TO_AGENT, message)
            if sent.get("type") in WAKES_AGENT:
                last_action = sent["id"]
                emit({"type": sent["type"], "id": sent["id"]})
            continue
        if side != "ui":
            sys.exit(f"log: falta \"to\" (agent ou ui) em: {line[:60]}")
        if message.get("type") == "feedback" and last_action:
            message.setdefault("answer_id", last_action)
        validate(message)
        if last_action:
            message.setdefault("reply_to", last_action)
        channel.send(run / channel.TO_UI, finish(run, message) if message["type"] == "end" else message)
        if message["type"] == "end":
            print("diagnóstico salvo no histórico")


def cmd_status(args) -> None:
    run = store.session_run(args.session)
    progress = store.summarize(run)
    emit({"run": str(run), "has_plan": (run / "plan.json").exists(), "latency": store.latency(run), **progress})


def cmd_close(args) -> None:
    """Encerra a interface; o popup fecha junto (ele roda com -E)."""
    pid_file = store.session_run(args.session) / UI_PID
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text()), signal.SIGTERM)
        except ProcessLookupError:
            pass
    print("ok")


# --- interface -----------------------------------------------------------------

def cmd_ui(args) -> None:
    from quiz_ui import QuizUi

    run = Path(args.dir)
    ui = QuizUi(run)
    # O agente acompanha este pid para saber se a interface fechou (ui_alive).
    fd = os.open(run / UI_PID, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(str(os.getpid()))

    # Fechar o popup manda SIGHUP. Não há mais terminal para mostrar nada:
    # avisa o avaliador e sai na hora, sem passar pelo "encerrar" do quiz,
    # que ficaria esperando o diagnóstico para sempre.
    def hang_up(*_):
        channel.send(run / channel.TO_AGENT, {"type": "closed"})
        os._exit(0)

    for hangup_signal in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(hangup_signal, hang_up)
    try:
        ui.run_quiz()
    except KeyboardInterrupt:
        pass
    finally:
        channel.send(run / channel.TO_AGENT, {"type": "closed"})


# --- entrada -------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(prog="quiz.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name, func, *, session=False, key=False):
        parsed = sub.add_parser(name)
        if session:
            parsed.add_argument("--session", default=os.environ.get("CLAUDE_SESSION_ID") or "manual")
        if key:
            parsed.add_argument("--key", required=True)
        parsed.set_defaults(func=func)
        return parsed

    command("runs", cmd_runs, key=True)
    command("history", cmd_history, key=True).add_argument("--last", type=int, default=3)
    start = command("start", cmd_start, session=True, key=True)
    start.add_argument("--mode", default="padrão")
    start.add_argument("--no-ui", action="store_true")
    start.add_argument("--new", action="store_true")
    start.add_argument("--resume")
    command("plan", cmd_plan, session=True).add_argument("--show", action="store_true")
    command("turn", cmd_turn, session=True).add_argument("--timeout", type=int, default=540)
    command("log", cmd_log, session=True)
    command("status", cmd_status, session=True)
    command("close", cmd_close, session=True)
    command("ui", cmd_ui).add_argument("--dir", required=True)

    args = parser.parse_args()
    try:
        args.func(args)
    except LookupError as error:
        sys.exit(f"{args.command}: {error}")


if __name__ == "__main__":
    main()
