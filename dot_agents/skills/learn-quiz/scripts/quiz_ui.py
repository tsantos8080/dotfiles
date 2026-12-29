"""Interface do quiz: roda no popup do tmux, mostra e coleta. Não avalia nada.

Fala só com o canal (quiz_channel) e grava só métricas (quiz_store). Quem
gera perguntas e avalia respostas está do outro lado do canal.

Atalhos enquanto responde: enter responde, alt+enter quebra a linha, ctrl+t
mostra a dica, ctrl+s registra "não lembro", esc encerra. Depois do feedback:
enter segue, e mostra as evidências, p pergunta algo sobre o feedback, r pede
outra pergunta sobre a mesma lacuna, esc encerra. Em qualquer tela, ctrl+o
abre no less tudo o que foi dito até ali (o popup do tmux não rola para trás).
ctrl+h não serve para isso: para o terminal, é o mesmo que Backspace.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import time
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import FormattedTextControl, HSplit, Layout, Window
from prompt_toolkit.styles import Style
from prompt_toolkit.validation import Validator
from rich.box import Box
from rich.console import Console, Group
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

import quiz_channel as channel
import quiz_store as store

# Igual à largura máxima do popup (POPUP_MAX_COLS em quiz.py): o texto e o
# campo de digitação, que sempre usa a largura toda, terminam na mesma coluna.
MAX_WIDTH = 100

VERDICTS = {
    "correct": ("✓", "green", "Correto"),
    "partial": ("◐", "yellow", "Parcial"),
    "incorrect": ("✗", "red", "Incorreto"),
    "not_recalled": ("○", "bright_black", "Não recordado"),
    "not_assessable": ("?", "cyan", "Não avaliável"),
}
ASSISTS = {
    "none": "sem ajuda",
    "hint": "com dica",
    "after_feedback": "depois do feedback",
}
NEEDS_REVIEW = {"partial", "incorrect", "not_recalled"}

# Nomes ANSI (ansicyan, green...) seguem a paleta configurada no terminal.
STYLE = Style.from_dict({
    "bottom-toolbar": "noreverse ansibrightblack",
    "bottom-toolbar.text": "noreverse",
    "key": "ansiwhite",
    "sep": "ansibrightblack",
    "arrow": "ansicyan bold",
    "validation-toolbar": "noreverse ansiyellow",
})


def keys_bar(*pairs: tuple[str, str]) -> FormattedText:
    """Barra de atalhos. Quebra em mais linhas, entre atalhos, se não couber na largura."""
    width = shutil.get_terminal_size().columns - 1
    parts, used = [], 0
    for index, (key, label) in enumerate(pairs):
        size = len(key) + 1 + len(label)
        if index and used + 3 + size > width:
            parts.append(("", "\n"))
            used = 0
        elif index:
            parts.append(("class:sep", " · "))
            used += 3
        parts += [("class:key", key), ("", f" {label}")]
        used += size
    return FormattedText(parts)


def fit(console: Console) -> None:
    """Acompanha a largura do popup, até MAX_WIDTH, a cada bloco desenhado."""
    console.width = min(shutil.get_terminal_size().columns, MAX_WIDTH)


# O que o usuário escreveu vai entre uma barra à esquerda e um rótulo em cima;
# o que o agente escreve vai recuado sob um título. Assim dá para ver de
# relance quem disse o quê. (Box: 8 linhas de 4 caracteres; só a esquerda desenha.)
USER_BOX = Box("    \n│   \n│   \n│   \n│   \n│   \n│   \n    \n")
INDENT = (0, 0, 0, 2)


def print_user(console: Console, label: str, text: str, gap: bool = False) -> None:
    """Bloco do usuário: rótulo e texto atrás de uma barra ciano.

    Termina com uma linha vazia (a borda de baixo). `gap` põe outra antes, para
    quando o que vem acima não termina com uma (o feedback, antes de uma dúvida).
    """
    fit(console)
    if gap:
        console.print()
    console.print(Panel(Text(text), box=USER_BOX, title=Text(label, "cyan"), title_align="left",
                        border_style="cyan", padding=(0, 1), expand=True))


def print_agent(console: Console, header: Text | None, body: str | None = None,
                notes: list[tuple[str, str, str]] = ()) -> None:
    """Bloco do agente: título, texto recuado e notas com rótulo alinhado (rótulo, texto, estilo)."""
    fit(console)
    if header is not None:
        console.print(header)
    if body:
        console.print(Padding(Text(body), INDENT))
    if notes:
        grid = Table.grid(padding=(0, 1))
        grid.add_column(no_wrap=True)
        grid.add_column()
        for label, text, style in notes:
            grid.add_row(Text(label, style), Text(text))
        console.print(Padding(grid, INDENT))


def evidence_notes(items: list[dict], label: str) -> list[tuple[str, str, str]]:
    return [(label, item.get("label", "") + (f" · {item['ref']}" if item.get("ref") else ""), "bright_black")
            for item in items]


def verdict_label(verdict: str | None) -> tuple[str, str, str]:
    return VERDICTS.get(verdict, ("·", "bright_black", "Sem avaliação"))


def draw_header(console: Console, info: dict) -> None:
    fit(console)
    console.print(Text.assemble(("learn-quiz", "bold"), (f" / {info.get('key', '')}", "bright_black"),
                                (f"  {info.get('mode', '')}", "bright_black")))


def draw_question(console: Console, question: dict) -> None:
    fit(console)
    console.print()
    number, total = question.get("number", 0), question.get("total", 0)
    tag = " · revisão" if question.get("kind") == "retry" else ""
    console.print(Text.assemble((f"{number:02d}/{total:02d}  ", "bright_black"),
                                (question.get("dimension", ""), "cyan"), (tag, "bright_black")))
    console.print(Text(question["text"], "bold"))
    console.print()


def draw_hint(console: Console, hint: str | None) -> None:
    print_agent(console, None, notes=[("dica", hint or "Sem dica para esta pergunta.", "yellow")])
    console.print()


def draw_answer(console: Console, event: dict) -> None:
    print_user(console, "sua resposta", event.get("text") if event.get("type") == "answer" else "não lembro")


def draw_feedback(console: Console, feedback: dict) -> None:
    symbol, color, label = verdict_label(feedback.get("verdict"))
    notes = [("lacuna", feedback["gap"], "yellow")] if feedback.get("gap") else []
    print_agent(console, Text(f"{symbol} {label}", f"bold {color}"), feedback.get("summary"), notes)


def draw_reply(console: Console, reply: dict) -> None:
    print_agent(console, Text("resposta", "bold"), reply.get("text", ""),
                evidence_notes(reply.get("evidence") or [], "fonte"))


def render_transcript(run: Path) -> str:
    """Tudo o que foi dito na rodada, na ordem, desenhado como na tela (texto com cores ANSI).

    Remonta a partir do registro do canal, então inclui o que já saiu da tela
    e o que veio de uma abertura anterior da rodada. Ficam de fora só as
    evidências que o usuário abriu com `e` (elas não são registradas).
    """
    buffer = io.StringIO()
    console = Console(file=buffer, force_terminal=True, color_system="standard", highlight=False)
    draw_header(console, store.meta(run))
    timeline = sorted([("ui", m) for m in store.read_jsonl(run / channel.TO_UI)]
                      + [("user", e) for e in store.read_jsonl(run / channel.TO_AGENT)],
                      key=lambda item: item[1].get("at", 0))
    questions: dict[str, dict] = {}
    shown: set[str] = set()

    def show(question: dict) -> None:
        if question["qid"] not in shown:
            shown.add(question["qid"])
            draw_question(console, question)

    for side, message in timeline:
        kind = message.get("type")
        if side == "ui":
            if kind == "question":
                questions[message["qid"]] = message
                show(message)
            elif kind == "feedback":
                if message.get("next"):
                    questions[message["next"]["qid"]] = message["next"]
                draw_feedback(console, message)
            elif kind == "reply":
                draw_reply(console, message)
            elif kind == "end":
                render_diagnosis(console, message.get("diagnosis", {}), store.meta(run).get("key", ""),
                                 store.latency(run))
            elif message.get("text"):
                console.print(Text(message["text"], "bright_black"))
        elif kind in ("answer", "skip"):
            # Pergunta que veio embutida no feedback aparece só quando o usuário chegou nela.
            if message.get("qid") in questions:
                show(questions[message["qid"]])
            draw_answer(console, message)
        elif kind == "hint" and message.get("qid") in questions:
            draw_hint(console, questions[message["qid"]].get("hint"))
        elif kind == "ask":
            print_user(console, "sua pergunta", message.get("text", ""), gap=True)
    return buffer.getvalue()


def open_history(run: Path) -> None:
    """Abre o histórico da rodada no less, já no fim. q volta para o quiz."""
    text = render_transcript(run)
    if not shutil.which("less"):
        print(text)
        input("Enter volta ao quiz.")
        return
    subprocess.run(["less", "-R", "+G", "-Pshistórico do quiz · ↑ sobe · q volta"], input=text.encode())


def render_diagnosis(console: Console, diagnosis: dict, key: str, latency: dict | None) -> None:
    """Diagnóstico final ou parcial.

    `diagnosis` junta o que o avaliador escreveu (strong, gaps, misconceptions,
    refs, retry, partial_run) com as contagens que o comando calcula do
    registro da rodada (stats). Formato completo no SKILL.md.
    """
    fit(console)
    stats = diagnosis.get("stats") or {}
    title = "Diagnóstico parcial" if diagnosis.get("partial_run") else "Diagnóstico"
    console.print()
    console.rule(Text(f" {title} · {key} ", "bold"), style="bright_black", align="left")
    console.print(Text(f"{stats.get('answered', 0)} de {stats.get('asked', 0)} perguntas avaliadas",
                       "bright_black"))

    verdicts = stats.get("verdicts") or {}
    parts = []
    for verdict, (symbol, color, label) in VERDICTS.items():
        if verdicts.get(verdict):
            parts += [(f"{symbol} {verdicts[verdict]} {label.lower()}", color), ("  ", "")]
    if parts:
        console.print(Text.assemble(*parts[:-1]))
    help_parts = [f"{n} {ASSISTS.get(a, a)}" for a, n in (stats.get("assists") or {}).items()]
    doubts = stats.get("doubts", 0)
    if doubts:
        help_parts.append("1 dúvida tirada" if doubts == 1 else f"{doubts} dúvidas tiradas")
    if help_parts:
        console.print(Text(" · ".join(help_parts), "bright_black"))

    rows = stats.get("questions") or []
    if rows:
        console.print()
        for number, row in enumerate(rows, 1):
            symbol, color, _ = verdict_label(row.get("verdict"))
            retry = " · revisão" if row.get("kind") == "retry" else ""
            console.print(Text.assemble(
                (f"{number:02d} ", "bright_black"), (f"{symbol} ", color),
                (f"{row.get('dimension') or ''}{retry}", ""),
                (f"  {ASSISTS.get(row.get('assist'), 'sem resposta')}", "bright_black"),
            ))

    def section(name: str, items: list, color: str) -> None:
        if not items:
            return
        console.print()
        console.print(Text(name, color))
        for item in items:
            console.print(Text.assemble(("  · ", "bright_black"), item))

    section("Compreendido", diagnosis.get("strong") or [], "green")

    gaps = diagnosis.get("gaps") or []
    if gaps:
        order = {"alto": 0, "médio": 1, "baixo": 2}
        console.print()
        console.print(Text("Lacunas, da que mais pesa", "yellow"))
        for gap in sorted(gaps, key=lambda g: order.get(g.get("impact"), 3)):
            impact = gap.get("impact", "")
            color = {"alto": "red", "médio": "yellow"}.get(impact, "bright_black")
            affects = f" · {gap['affects']}" if gap.get("affects") else ""
            console.print(Text.assemble(("  ", ""), (f"{impact}{affects}", color)))
            console.print(Text.assemble(("    ", ""), gap.get("text", "")))
            if gap.get("review"):
                console.print(Text.assemble(("    revisar · ", "bright_black"), gap["review"]))
            if gap.get("ref"):
                console.print(Text.assemble(("    fonte · ", "bright_black"), gap["ref"]))

    section("Equívocos", diagnosis.get("misconceptions") or [], "red")
    section("Referências", diagnosis.get("refs") or [], "bold")
    if diagnosis.get("retry"):
        console.print()
        console.print(Text.assemble(("Reavaliar  ", "bright_black"), diagnosis["retry"]))
    console.print()
    footer = "Estados dados pelo agente: são julgamento, não nota."
    if latency:
        seconds = lambda value: f"{value:.1f}".replace(".", ",")
        footer = (f"Espera pelo agente: mediana {seconds(latency['median'])} s, máximo "
                  f"{seconds(latency['max'])} s ({latency['n']} medições). {footer}")
    console.print(Text(footer, "bright_black"))


def quick_escape(app) -> None:
    """Esc sozinho vale em 0,2 s, não em 1 s.

    Alt+Enter chega como Esc seguido de Enter, então o prompt espera um pouco
    depois do Esc para ver se vem Enter. O padrão (1 s) fazia o Esc parecer
    ignorado; quem apertava de novo caía no menu seguinte, onde Esc encerra.
    Os dois bytes do Alt+Enter chegam juntos, então 0,2 s sobra.
    """
    app.timeoutlen = 0.2
    app.ttimeoutlen = 0.05


class QuizUi:
    """Um quiz numa pasta de rodada. Pode ser reaberto: retoma de onde parou."""

    def __init__(self, run: Path):
        self.run = run
        self.inbox = channel.Reader(run / channel.TO_UI)
        self.queue: list[dict] = []
        self.console = Console(highlight=False)
        self.hinted: set[str] = set()
        # (qid, tipo, início) da última ação mandada ao avaliador, para medir a espera.
        self.pending: tuple[str, str, float] | None = None

    # canal ---------------------------------------------------------------------

    def tell(self, message: dict, measure: str | None = None) -> None:
        channel.send(self.run / channel.TO_AGENT, message)
        if measure:
            self.pending = (message.get("qid", ""), measure, time.monotonic())

    def receive(self, label: str, gap: bool = False) -> dict:
        """Próxima mensagem do avaliador. Mostra quanto tempo está esperando.

        `gap` põe uma linha em branco acima do aviso, para quando o que está na
        tela não termina com uma (o feedback). Ela some junto com o aviso.
        """
        if not self.queue:
            started = time.monotonic()
            fit(self.console)
            spinner = Spinner("dots", Text(label, "bright_black"), style="bright_black")
            view = Group(Text(""), spinner) if gap else spinner
            with Live(view, console=self.console, transient=True, refresh_per_second=10):
                while not self.queue:
                    self.queue = self.inbox.read()
                    if not self.queue:
                        elapsed = int(time.monotonic() - started)
                        spinner.update(text=Text(f"{label} · {elapsed}s", "bright_black"))
                        time.sleep(0.2)
        if self.pending:
            qid, kind, started = self.pending
            store.record_latency(self.run, qid, kind, int((time.monotonic() - started) * 1000))
            self.pending = None
        return self.queue.pop(0)

    # teclado -------------------------------------------------------------------

    def ask(self, question: dict) -> str:
        """Lê a resposta. Devolve o texto, "\\0skip" ou "\\0quit"."""
        qid = question["qid"]
        bindings = KeyBindings()

        @bindings.add("enter")
        def _submit(event):
            event.current_buffer.validate_and_handle()

        # Alt+Enter chega como Esc seguido de Enter; por isso o Esc sozinho
        # espera um instante antes de valer como "encerrar".
        @bindings.add("escape", "enter")
        def _newline(event):
            event.current_buffer.insert_text("\n")

        @bindings.add("c-t")
        def _hint(event):
            hint = question.get("hint")
            if hint and qid not in self.hinted:
                self.hinted.add(qid)
                self.tell({"type": "hint", "qid": qid})
            run_in_terminal(lambda: draw_hint(self.console, hint))

        @bindings.add("c-s")
        def _skip(event):
            event.app.exit(result="\0skip")

        @bindings.add("escape")
        def _quit(event):
            event.app.exit(result="\0quit")

        self.bind_history(bindings)
        session = PromptSession(
            key_bindings=bindings, style=STYLE, multiline=True, prompt_continuation="  ",
            bottom_toolbar=keys_bar(("enter", "responder"), ("alt+enter", "nova linha"), ("ctrl+t", "dica"),
                                    ("ctrl+s", "não lembro"), ("ctrl+o", "histórico"), ("esc", "encerrar")),
            validator=Validator.from_callable(lambda t: t.strip() != "",
                                              error_message="escreva algo, ou ctrl+s se não lembrar"),
            validate_while_typing=False, reserve_space_for_menu=0,
            # A linha digitada some ao enviar e volta como bloco do usuário.
            erase_when_done=True,
        )
        quick_escape(session.app)
        try:
            answer = session.prompt([("class:arrow", "❯ ")])
        except EOFError:
            return "\0quit"
        if answer == "\0skip":
            draw_answer(self.console, {"type": "skip"})
        elif answer != "\0quit":
            draw_answer(self.console, {"type": "answer", "text": answer})
        return answer

    def read_doubt(self) -> str | None:
        """Lê uma dúvida sobre o feedback. None se o usuário desistir (esc ou vazio)."""
        bindings = KeyBindings()

        @bindings.add("enter")
        def _submit(event):
            event.current_buffer.validate_and_handle()

        @bindings.add("escape", "enter")
        def _newline(event):
            event.current_buffer.insert_text("\n")

        @bindings.add("escape")
        def _cancel(event):
            event.app.exit(result="")

        self.bind_history(bindings)
        session = PromptSession(
            key_bindings=bindings, style=STYLE, multiline=True, prompt_continuation="  ",
            bottom_toolbar=keys_bar(("enter", "perguntar"), ("alt+enter", "nova linha"), ("ctrl+o", "histórico"),
                                    ("esc", "desistir")),
            reserve_space_for_menu=0, erase_when_done=True,
        )
        quick_escape(session.app)
        try:
            # A linha em branco faz parte do prompt: some junto com ele ao enviar
            # ou desistir, e o bloco "sua pergunta" põe a sua.
            text = session.prompt([("", "\n"), ("class:arrow", "? ")]).strip()
        except EOFError:
            return None
        if text:
            print_user(self.console, "sua pergunta", text, gap=True)
        return text or None

    def bind_history(self, bindings: KeyBindings) -> None:
        """ctrl+o abre o histórico no less; ao sair dele, a tela volta como estava."""
        @bindings.add("c-o")
        def _history(event):
            run_in_terminal(lambda: open_history(self.run))

    def choose(self, options: dict[str, str], bar: FormattedText) -> str:
        bindings = KeyBindings()
        for key, result in options.items():
            bindings.add(key, eager=True)(lambda event, r=result: event.app.exit(result=r))
        self.bind_history(bindings)
        app = Application(
            # Linha em branco acima da barra: separa do texto e some junto com ela.
            layout=Layout(HSplit([Window(height=1),
                                  Window(FormattedTextControl(bar), style="class:bottom-toolbar",
                                         dont_extend_height=True)])),
            key_bindings=bindings, style=STYLE, full_screen=False, erase_when_done=True,
        )
        quick_escape(app)
        return app.run()

    # telas ---------------------------------------------------------------------

    def show_evidence(self, feedback: dict) -> None:
        items = feedback.get("evidence") or []
        notes = evidence_notes(items, "fonte") or [("fonte", "nenhuma citada para esta pergunta", "bright_black")]
        print_agent(self.console, None, notes=notes)

    # fluxo ---------------------------------------------------------------------

    def run_quiz(self) -> None:
        info = store.meta(self.run)
        draw_header(self.console, info)
        message, question = self.resume()
        if message is None:
            message = self.receive("preparando as perguntas" if question is None else "aguardando o agente")
        while True:
            kind = message.get("type")
            if kind == "question":
                question = message
                draw_question(self.console, question)
                message = self.answer(question)
            elif kind == "feedback":
                draw_feedback(self.console, message)
                message = self.after_feedback(question or {}, message)
            elif kind == "end":
                render_diagnosis(self.console, message.get("diagnosis", {}), info.get("key", ""),
                                 store.latency(self.run))
                self.choose({"q": "close", "enter": "close", "escape": "close", "c-c": "close"},
                            keys_bar(("q", "fecha o popup"), ("ctrl+o", "histórico")))
                return
            else:
                if message.get("text"):
                    self.console.print(Text(message["text"], "bright_black"))
                message = self.receive("aguardando o agente")

    def resume(self) -> tuple[dict | None, dict | None]:
        """Ao reabrir uma rodada, mostra o que já foi avaliado e diz de onde continuar.

        Devolve (mensagem a tratar agora, pergunta em andamento). Mensagem None
        quer dizer que a vez é do avaliador: a interface espera por ele.
        Rodada nova devolve (None, None).
        """
        history = self.inbox.read()
        if not history:
            return None, None
        events = store.read_jsonl(self.run / channel.TO_AGENT)
        progress = store.summarize(self.run)
        self.hinted = {e["qid"] for e in events if e.get("type") == "hint"}
        self.console.print(Text("retomando a rodada", "bright_black"))
        for number, entry in enumerate(progress["questions"], 1):
            if entry["verdict"]:
                symbol, color, label = verdict_label(entry["verdict"])
                self.console.print(Text.assemble((f"{number:02d} ", "bright_black"), (f"{symbol} {label}", color),
                                                 (f"  {entry['dimension'] or ''}", "bright_black")))

        questions = {}
        for message in history:
            for item in (message, message.get("next")):
                if item and item.get("type") == "question":
                    questions[item["qid"]] = item
        answered_qid = {e["id"]: e.get("qid") for e in events if e.get("type") in ("answer", "skip")}
        # Resposta a uma dúvida pertence ao feedback anterior: volta a ele.
        last = next(m for m in reversed(history) if m.get("type") != "reply")
        if last.get("type") == "feedback":
            current = questions.get(answered_qid.get(last.get("answer_id")))
        else:
            current = next((m for m in reversed(history) if m.get("type") == "question"), None)
        if last.get("type") == "end" or progress["waiting_for"] in ("answer", "user"):
            return last, current
        return None, current

    def answer(self, question: dict) -> dict:
        qid = question["qid"]
        result = self.ask(question)
        if result == "\0quit":
            return self.quit()
        if question.get("kind") == "retry":
            assist = "after_feedback"
        else:
            assist = "hint" if qid in self.hinted else "none"
        if result == "\0skip":
            self.tell({"type": "skip", "qid": qid, "assist": assist}, measure="evaluation")
        else:
            self.tell({"type": "answer", "qid": qid, "assist": assist, "text": result}, measure="evaluation")
        return self.receive("avaliando")

    def after_feedback(self, question: dict, feedback: dict) -> dict:
        last = feedback.get("last")
        review = feedback.get("verdict") in NEEDS_REVIEW
        pairs = [("enter", "diagnóstico" if last else "próxima"), ("e", "evidências"), ("p", "perguntar")]
        options = {"enter": "next", "e": "evidence", "p": "ask", "escape": "quit", "c-c": "quit"}
        if review:
            pairs.append(("r", "outra pergunta"))
            options["r"] = "retry"
        pairs += [("ctrl+o", "histórico"), ("esc", "encerrar")]
        while True:
            action = self.choose(options, keys_bar(*pairs))
            if action == "evidence":
                self.show_evidence(feedback)
                continue
            if action == "ask":
                reply = self.ask_about_feedback(question)
                if reply is None or reply.get("type") == "reply":
                    continue
                return reply  # o avaliador mandou outra coisa; segue o fluxo com ela
            if action == "quit":
                return self.quit(gap=True)
            if action == "retry":
                self.tell({"type": "retry", "qid": question.get("qid")}, measure="question")
                return self.receive("preparando outra pergunta", gap=True)
            if feedback.get("next"):
                return feedback["next"]
            self.tell({"type": "next", "qid": question.get("qid")}, measure="diagnosis" if last else "question")
            return self.receive("montando o diagnóstico" if last else "preparando a próxima", gap=True)

    def ask_about_feedback(self, question: dict) -> dict | None:
        """Manda uma dúvida sobre o feedback e mostra a resposta. None se o usuário desistiu.

        A dúvida não muda a avaliação da pergunta; só fica registrada.
        """
        doubt = self.read_doubt()
        if doubt is None:
            return None
        self.tell({"type": "ask", "qid": question.get("qid"), "text": doubt}, measure="reply")
        message = self.receive("respondendo")
        if message.get("type") == "reply":
            draw_reply(self.console, message)
        return message

    def quit(self, gap: bool = False) -> dict:
        self.tell({"type": "quit"}, measure="diagnosis")
        return self.receive("montando o diagnóstico parcial (ctrl+c sai sem ele)", gap=gap)
