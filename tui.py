"""
Interactive terminal UI for the Notaso scraper, built with Textual.

Run it with `python scraper.py` (no arguments) or `python tui.py`.
"""

from __future__ import annotations

import unicodedata
import webbrowser
from typing import Optional

import requests
from rich.console import Group
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Footer, Header, Input, Static, Tab, Tabs

from scraper import (
    DEFAULT_SINCE_YEAR,
    DEPARTMENTS,
    SORT_KEYS,
    Professor,
    make_session,
    scrape_all_profiles,
    scrape_department,
    sort_professors,
    write_json,
)

# One tab per Notaso page; CIIC and INSO share one.
TABS = {
    "ciic": "CIIC / INSO",
    "icom": "ICOM",
    "inel": "INEL",
}

GRADE_COLORS = {
    "A": "bold green",
    "B": "bold chartreuse3",
    "C": "bold yellow",
    "D": "bold dark_orange",
    "F": "bold red",
}



def fold(text: str) -> str:
    """Lowercase and strip accents so 'schutz' matches 'Schütz'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def grade_text(letter: str, justify: str = "center") -> Text:
    return Text(letter or "-", style=GRADE_COLORS.get(letter, "dim"), justify=justify)


def percent_color(percent: Optional[float]) -> str:
    if percent is None:
        return "dim"
    for threshold, letter in ((90, "A"), (80, "B"), (70, "C"), (60, "D")):
        if percent >= threshold:
            return GRADE_COLORS[letter]
    return GRADE_COLORS["F"]


def percent_bar(percent: Optional[float], width: int = 24) -> Text:
    if percent is None:
        return Text("sin evaluaciones", style="dim")
    filled = round(percent / 100 * width)
    bar = Text("█" * filled, style=percent_color(percent))
    bar.append("░" * (width - filled), style="grey35")
    bar.append(f" {percent:.2f}%", style="bold")
    return bar


def render_professor(prof: Professor) -> Group:
    """Build the right-hand detail panel for one professor."""
    title = Text(prof.name, style="bold underline")

    info = Table.grid(padding=(0, 2))
    info.add_column(style="bold cyan", no_wrap=True)
    info.add_column()
    info.add_row("Promedio", percent_bar(prof.percent))
    info.add_row("Letra", grade_text(prof.letter, "left"))
    info.add_row("Evaluaciones", str(prof.evaluation_count or 0))
    info.add_row("Comentarios", str(prof.comment_count or 0))
    last = prof.last_review
    info.add_row("Ultima resena", last.isoformat() if last else Text("sin fecha", style="dim"))
    for label, value in prof.details.items():
        cell = grade_text(value, "left") if value in GRADE_COLORS else Text(value)
        info.add_row(label, cell)
    info.add_row("Perfil", Text(prof.url, style="underline blue"))

    parts = [title, Text(), info, Text(), Rule(f"Comentarios ({len(prof.comments)})")]
    if not prof.comments:
        parts.append(Text("No hay comentarios para este profesor.", style="dim italic"))
    for comment in prof.comments:
        header = Text(comment.author, style="bold magenta")
        header.append(f"  {comment.date}", style="dim")
        # Text() never interprets markup, so comment text is shown literally.
        parts += [Text(), header, Text(comment.text), Rule(style="grey23")]
    return Group(*parts)


class NotasoApp(App):
    TITLE = "Notaso UPRM"
    SUB_TITLE = "Profesores de CIIC/INSO, ICOM e INEL"

    CSS = """
    #search { margin: 0 1; }
    #body { height: 1fr; }
    #professors { width: 3fr; min-width: 50; }
    #detail-scroll { width: 4fr; border-left: tall $accent; padding: 0 1; }
    #status { height: 1; padding: 0 1; background: $boost; color: $text-muted; }
    """

    BINDINGS = [
        Binding("1", "department('ciic')", "CIIC/INSO"),
        Binding("2", "department('icom')", "ICOM"),
        Binding("3", "department('inel')", "INEL"),
        Binding("slash", "focus_search", "Buscar"),
        Binding("s", "cycle_sort", "Ordenar"),
        Binding("a", "toggle_current", "Activos/Todos"),
        Binding("o", "open_profile", "Abrir perfil"),
        Binding("r", "reload", "Recargar"),
        Binding("j", "export_json", "Exportar JSON"),
        Binding("escape", "focus_table", "Tabla", show=False),
        Binding("q", "quit", "Salir"),
    ]

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        sort: str = "nombre",
        since_year: int = DEFAULT_SINCE_YEAR,
        only_current: bool = True,
    ):
        super().__init__()
        self.session = session or make_session()
        self.sort_key = sort
        self.since_year = since_year
        self.only_current = only_current
        self.cache: dict[str, list[Professor]] = {}
        self.current_dept = "ciic"
        self.shown: list[Professor] = []

    # ------------------------------------------------------------------ UI
    def compose(self) -> ComposeResult:
        yield Header()
        yield Tabs(*(Tab(label, id=key) for key, label in TABS.items()), id="tabs")
        yield Input(placeholder="Buscar profesor...  ( / )", id="search")
        with Horizontal(id="body"):
            yield DataTable(id="professors", cursor_type="row", zebra_stripes=True)
            with VerticalScroll(id="detail-scroll"):
                yield Static("Selecciona un profesor.", id="detail")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_column("Profesor", key="nombre")
        table.add_column("Letra", key="letra")
        table.add_column("Nota", key="nota")
        table.add_column("Evals", key="evaluaciones")
        table.add_column("Ultima", key="ultima")
        table.focus()
        # Activating the first tab triggers the first load.

    def set_status(self, message: str) -> None:
        self.query_one("#status", Static).update(message)

    # ------------------------------------------------------------- loading
    @on(Tabs.TabActivated)
    def tab_changed(self, event: Tabs.TabActivated) -> None:
        self.current_dept = event.tab.id
        if self.current_dept in self.cache:
            self.refresh_table()
        else:
            self.load_department(self.current_dept)

    @work(thread=True, exclusive=True, group="load")
    def load_department(self, dept: str) -> None:
        table = self.query_one(DataTable)
        self.call_from_thread(setattr, table, "loading", True)
        slug = DEPARTMENTS[dept][0]
        try:
            self.call_from_thread(self.set_status, f"Buscando profesores de {TABS[dept]}...")
            professors = scrape_department(self.session, slug)

            def progress(done: int, total: int) -> None:
                self.call_from_thread(
                    self.set_status, f"Cargando perfiles de {TABS[dept]}: {done}/{total}"
                )

            errors = scrape_all_profiles(self.session, professors, progress)
        except requests.RequestException as exc:
            self.call_from_thread(self.set_status, f"Error conectando a Notaso: {exc}")
            self.call_from_thread(setattr, table, "loading", False)
            return

        def finish() -> None:
            self.cache[dept] = professors
            table.loading = False
            if dept == self.current_dept:
                self.refresh_table()
            if errors:
                self.notify(f"{len(errors)} perfiles no cargaron.", severity="warning")

        self.call_from_thread(finish)

    # ------------------------------------------------------------- table
    def department_professors(self) -> list[Professor]:
        """Cached professors of the current tab, after the activity filter."""
        professors = self.cache.get(self.current_dept, [])
        if self.only_current:
            professors = [p for p in professors if p.is_current(self.since_year)]
        return professors

    def refresh_table(self) -> None:
        professors = self.department_professors()
        hidden = len(self.cache.get(self.current_dept, [])) - len(professors)
        query = fold(self.query_one("#search", Input).value.strip())
        if query:
            professors = [p for p in professors if query in fold(p.name)]
        self.shown = sort_professors(professors, self.sort_key)

        table = self.query_one(DataTable)
        previous = self.selected_professor()
        table.clear()
        for prof in self.shown:
            nota = Text(
                f"{prof.percent:.2f}%" if prof.percent is not None else "N/A",
                style=percent_color(prof.percent),
                justify="right",
            )
            evals = Text(str(prof.evaluation_count or 0), justify="right")
            last = prof.last_review
            last_cell = (
                Text(str(last.year), justify="right",
                     style="" if last.year >= self.since_year else "dim")
                if last else Text("-", style="dim", justify="right")
            )
            table.add_row(
                prof.name, grade_text(prof.letter), nota, evals, last_cell, key=prof.url
            )

        if previous in self.shown:
            table.move_cursor(row=self.shown.index(previous))
        self.show_professor(self.selected_professor())

        total = len(professors)
        shown = f"{len(self.shown)} de {total}" if query else str(total)
        if self.only_current:
            scope = f"activos desde {self.since_year}"
            if hidden:
                scope += f" ({hidden} ocultos, 'a' para verlos)"
        else:
            scope = "todos"
        self.set_status(
            f"{TABS[self.current_dept]}: {shown} profesores {scope} · orden: {self.sort_key}"
        )

    def selected_professor(self) -> Optional[Professor]:
        table = self.query_one(DataTable)
        if not self.shown or table.cursor_row is None:
            return None
        if 0 <= table.cursor_row < len(self.shown):
            return self.shown[table.cursor_row]
        return None

    def show_professor(self, prof: Optional[Professor]) -> None:
        detail = self.query_one("#detail", Static)
        if prof is None:
            detail.update("No hay profesores que coincidan." if self.cache else "Cargando...")
        else:
            detail.update(render_professor(prof))
        self.query_one("#detail-scroll").scroll_home(animate=False)

    @on(DataTable.RowHighlighted)
    def row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self.show_professor(self.selected_professor())

    @on(DataTable.RowSelected)
    def row_selected(self, event: DataTable.RowSelected) -> None:
        # Enter on a row moves focus to the comments so they can be scrolled.
        self.query_one("#detail-scroll").focus()

    @on(DataTable.HeaderSelected)
    def header_clicked(self, event: DataTable.HeaderSelected) -> None:
        key = event.column_key.value
        self.sort_key = "nombre" if key == "letra" else key
        self.refresh_table()

    @on(Input.Changed, "#search")
    def search_changed(self) -> None:
        self.refresh_table()

    @on(Input.Submitted, "#search")
    def search_submitted(self) -> None:
        self.action_focus_table()

    # ------------------------------------------------------------- actions
    def action_department(self, dept: str) -> None:
        self.query_one(Tabs).active = dept

    def action_focus_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_focus_table(self) -> None:
        self.query_one(DataTable).focus()

    def action_cycle_sort(self) -> None:
        keys = list(SORT_KEYS)
        self.sort_key = keys[(keys.index(self.sort_key) + 1) % len(keys)]
        self.refresh_table()

    def action_open_profile(self) -> None:
        prof = self.selected_professor()
        if prof:
            webbrowser.open(prof.url)
            self.notify(f"Abriendo {prof.url}")

    def action_reload(self) -> None:
        self.cache.pop(self.current_dept, None)
        self.query_one(DataTable).clear()
        self.show_professor(None)
        self.load_department(self.current_dept)

    def action_export_json(self) -> None:
        professors = self.department_professors()
        if not professors:
            self.notify("Nada que exportar todavia.", severity="warning")
            return
        path = f"{self.current_dept}.json"
        write_json(professors, path)
        self.notify(f"Guardado en {path} ({len(professors)} profesores)")

    def action_toggle_current(self) -> None:
        self.only_current = not self.only_current
        if self.only_current:
            self.notify(f"Solo profesores con resenas desde {self.since_year}")
        else:
            self.notify("Mostrando todos los profesores")
        self.refresh_table()

    def check_action(self, action: str, parameters: tuple) -> Optional[bool]:
        # Letter keys type into the search box instead of triggering actions.
        if self.query_one("#search", Input).has_focus and action != "focus_table":
            return False
        return True


def run_tui(
    session: Optional[requests.Session] = None,
    sort: str = "nombre",
    since_year: int = DEFAULT_SINCE_YEAR,
    only_current: bool = True,
) -> None:
    NotasoApp(session, sort, since_year, only_current).run()


if __name__ == "__main__":
    run_tui()
