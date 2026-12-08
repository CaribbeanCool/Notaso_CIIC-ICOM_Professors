"""
Notaso scraper for the Universidad de Puerto Rico, Mayagüez (UPRM).

Scrapes https://notaso.com/universities/urpm/ to list a department's
professors with their grade, and to show each professor's details and
student comments.

Usage:
    python scraper.py                    # interactive menu
    python scraper.py ciic               # print the CIIC table and exit
    python scraper.py icom --sort nota   # sort by percentage
    python scraper.py ciic --json profs.json   # also save everything as JSON
    python scraper.py --list             # list every UPRM department on Notaso
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://notaso.com"
UNIVERSITY_URL = f"{BASE_URL}/universities/urpm/"
TIMEOUT = 15  # seconds per request
MAX_WORKERS = 8  # concurrent profile requests; keep low to be polite

# Short names accepted in addition to the department slugs found on Notaso.
DEPARTMENT_ALIASES = {
    "ciic": "ciencias-de-computadora",
    "icom": "ingenieria-de-computadoras",
    "inel": "ingenieria-electrica",
    "mate": "matematicas",
}

# Notaso encodes grades in CSS classes: gradeAlrg, gradeBsml, rate1sml, ...
GRADE_CLASS = re.compile(r"^grade([A-F]?)(?:lrg|sml)$")
RATE_CLASS = re.compile(r"^rate(\d+)sml$")


# --------------------------------------------------------------------------- #
# Data models
# --------------------------------------------------------------------------- #
@dataclass
class Comment:
    author: str
    date: str
    text: str


@dataclass
class Professor:
    name: str
    url: str
    letter: str = ""  # A-F letter grade shown on the department page
    percent: Optional[float] = None
    comment_count: Optional[int] = None
    evaluation_count: Optional[int] = None
    details: dict = field(default_factory=dict)  # Responsabilidad, Dificultad...
    comments: list = field(default_factory=list)

    @property
    def slug(self) -> str:
        return self.url.rstrip("/").rsplit("/", 1)[-1]


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def make_session() -> requests.Session:
    """A session with connection reuse, retries and a descriptive User-Agent."""
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=MAX_WORKERS)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers["User-Agent"] = "Notaso-UPRM-Scraper/2.0 (+python-requests)"
    return session


def get_soup(session: requests.Session, url: str) -> BeautifulSoup:
    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #
def clean(text: str) -> str:
    """Collapse runs of whitespace (fixes names like 'Marko  Schütz')."""
    return " ".join(text.split())


def first_int(text: str) -> Optional[int]:
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None


def grade_letter(tag) -> str:
    """Extract the A-F letter from a tag's 'gradeXlrg'/'gradeXsml' class."""
    for cls in tag.get("class", []) if tag else []:
        match = GRADE_CLASS.match(cls)
        if match:
            return match.group(1)
    return ""


# --------------------------------------------------------------------------- #
# Scrapers
# --------------------------------------------------------------------------- #
def scrape_departments(session: requests.Session) -> dict[str, str]:
    """Return {slug: display name} for every UPRM department on Notaso."""
    soup = get_soup(session, UNIVERSITY_URL)
    departments = {}
    for a in soup.find_all("a", href=True):
        match = re.fullmatch(r"/universities/urpm/([\w-]+)/", a["href"])
        if match:
            # The slip is "<span><b>count</b></span><p><b>Name</b></p>".
            name_tag = a.select_one("p b") or a
            departments[match.group(1)] = clean(name_tag.get_text()) or match.group(1)
    return dict(sorted(departments.items()))


def scrape_department(session: requests.Session, slug: str) -> list[Professor]:
    """Return the professors listed on a department page (one request)."""
    soup = get_soup(session, f"{UNIVERSITY_URL}{slug}/")
    professors = []
    for slip in soup.select("div.professor-slip"):
        link = slip.find_parent("a", href=True)
        name_tag = slip.find("b")
        if not link or not name_tag:
            continue
        professors.append(
            Professor(
                name=clean(name_tag.get_text()),
                url=urljoin(BASE_URL, link["href"]),
                letter=grade_letter(slip.find("span")),
            )
        )
    return professors


def scrape_professor(session: requests.Session, prof: Professor) -> Professor:
    """Fill in percent, counts, detail scores and comments from the profile."""
    soup = get_soup(session, prof.url)

    # The <h1> holds the full name; the listing truncates long names with "…".
    heading = soup.select_one(".jumbotron h1")
    if heading:
        prof.name = clean(heading.get_text())

    percent = soup.select_one("p.professor-percent")
    if percent:
        match = re.search(r"[\d.]+", percent.get_text())
        prof.percent = float(match.group()) if match else None

    for detail in soup.select("div.professor-details"):
        count = detail.select_one("span.count")
        if count:
            text = count.get_text().lower()
            if "comentario" in text:
                prof.comment_count = first_int(text)
            elif "evaluaci" in text:
                prof.evaluation_count = first_int(text)
            continue
        label = detail.find("p")
        if not label:
            continue
        value = grade_letter(detail)
        if not value:
            for cls in detail.get("class", []):
                match = RATE_CLASS.match(cls)
                if match:
                    value = match.group(1)
        prof.details[clean(label.get_text())] = value or "N/A"

    prof.comments = parse_comments(soup)
    return prof


def parse_comments(soup: BeautifulSoup) -> list[Comment]:
    """
    Each comment is: <h4 class="submited-by">author</h4> <p>date</p>
    <p class="break-word">text</p>. Long comments come as a truncated
    'break-word show' paragraph followed by the full 'break-word hide'
    one; only the full text is kept.
    """
    comments = []
    for author_tag in soup.select("h4.submited-by"):
        date_tag = author_tag.find_next("p")
        body = author_tag.find_next("p", class_="break-word")
        if body is None:
            continue
        if "show" in body.get("class", []):
            full = body.find_next_sibling("p", class_="break-word")
            if full is not None and "hide" in full.get("class", []):
                body = full
        for link in body.select("a.showMore, a.showLess"):
            link.decompose()
        comments.append(
            Comment(
                author=clean(author_tag.get_text()),
                date=clean(date_tag.get_text()) if date_tag else "",
                text=body.get_text().strip(),
            )
        )
    return comments


def scrape_all_profiles(session: requests.Session, professors: list[Professor]) -> None:
    """Fetch every profile concurrently; failures leave that entry partial."""

    def work(prof: Professor) -> None:
        try:
            scrape_professor(session, prof)
        except requests.RequestException as exc:
            print(f"  ! No se pudo cargar {prof.url}: {exc}", file=sys.stderr)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        list(pool.map(work, professors))


# --------------------------------------------------------------------------- #
# Presentation
# --------------------------------------------------------------------------- #
def clear() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def fmt_percent(value: Optional[float]) -> str:
    return f"{value:6.2f}%" if value is not None else "    N/A"


def sort_professors(professors: list[Professor], key: str) -> list[Professor]:
    if key == "nota":
        return sorted(professors, key=lambda p: (p.percent is None, -(p.percent or 0)))
    if key == "evaluaciones":
        return sorted(professors, key=lambda p: -(p.evaluation_count or 0))
    return sorted(professors, key=lambda p: p.name.lower())


def print_table(professors: list[Professor]) -> None:
    print(f"{'Num.':>4}  {'Profesor':<34} {'Letra':^5} {'Nota':>7}  {'Evals':>5}")
    print("-" * 62)
    for i, prof in enumerate(professors, start=1):
        evals = prof.evaluation_count if prof.evaluation_count is not None else "-"
        print(
            f"{i:>3}.  {prof.name[:34]:<34} {prof.letter or '-':^5} "
            f"{fmt_percent(prof.percent)}  {evals:>5}"
        )


def print_professor(prof: Professor) -> None:
    print("===      PROFESOR      ===")
    evals = prof.evaluation_count if prof.evaluation_count is not None else "N/A"
    rows = {
        "Nombre": prof.name,
        "Perfil": prof.url,
        "Promedio": f"{fmt_percent(prof.percent).strip()}  (letra {prof.letter or 'N/A'})",
        "Evaluaciones": evals,
        **prof.details,
    }
    for label, value in rows.items():
        print(f"{label + ':':<17}{value}")
    print(f"\n===      COMENTARIOS ({len(prof.comments)})      ===\n")
    if not prof.comments:
        print("No hay comentarios para este profesor.")
    for i, comment in enumerate(prof.comments, start=1):
        print(f"{i}. {comment.author} — {comment.date}")
        print(comment.text)
        print("-" * 50)


def save_json(professors: list[Professor], path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump([asdict(p) for p in professors], fh, ensure_ascii=False, indent=2)
    print(f"Guardado en {path}")


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #
def resolve_department(name: str, departments: dict[str, str]) -> Optional[str]:
    key = name.strip().lower()
    slug = DEPARTMENT_ALIASES.get(key, key)
    return slug if slug in departments else None


def load_department(session: requests.Session, slug: str, sort: str) -> list[Professor]:
    print(f"Buscando profesores en {UNIVERSITY_URL}{slug}/ ...")
    professors = scrape_department(session, slug)
    print(f"{len(professors)} profesores encontrados. Cargando perfiles...")
    scrape_all_profiles(session, professors)
    return sort_professors(professors, sort)


def interactive(session: requests.Session, departments: dict[str, str], sort: str) -> None:
    while True:
        clear()
        print("/" * 70)
        print(f"{'!!!!!BIENVENIDO!!!!!':^70}")
        print("/" * 70 + "\n")
        print("Atajos: " + ", ".join(a.upper() for a in DEPARTMENT_ALIASES))
        inp = input("Departamento (atajo o slug, 'lista' para ver todos, 'q' para salir): ")
        if inp.strip().lower() in {"q", "salir", "exit"}:
            return
        if inp.strip().lower() == "lista":
            for slug, name in departments.items():
                print(f"  {slug:<32} {name}")
            input("\nPresiona Enter para continuar...")
            continue
        slug = resolve_department(inp, departments)
        if slug is None:
            input("Departamento no encontrado. Presiona Enter para continuar...")
            continue

        professors = load_department(session, slug, sort)
        while True:
            clear()
            print(f"Departamento: {departments[slug]}\n")
            print_table(professors)
            choice = input("\nNumero de profesor para ver comentarios ('m' menu, 'q' salir): ")
            choice = choice.strip().lower()
            if choice == "q":
                return
            if choice == "m":
                break
            if not choice.isdigit() or not 1 <= int(choice) <= len(professors):
                input("Ingresa un numero valido. Presiona Enter...")
                continue
            clear()
            print_professor(professors[int(choice) - 1])
            input("\nPresiona Enter para regresar a la lista...")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scraper de Notaso para UPRM.")
    parser.add_argument("department", nargs="?", help="ciic, icom, ... o el slug del departamento")
    parser.add_argument("--list", action="store_true", help="lista todos los departamentos")
    parser.add_argument(
        "--sort", choices=("nombre", "nota", "evaluaciones"), default="nombre",
        help="orden de la tabla (default: nombre)",
    )
    parser.add_argument("--json", metavar="ARCHIVO", help="guarda profesores y comentarios en JSON")
    args = parser.parse_args(argv)

    session = make_session()
    try:
        departments = scrape_departments(session)
    except requests.RequestException as exc:
        print(f"No se pudo conectar a Notaso: {exc}", file=sys.stderr)
        return 1

    if args.list:
        for slug, name in departments.items():
            print(f"{slug:<32} {name}")
        return 0

    if args.department is None:
        try:
            interactive(session, departments, args.sort)
        except (KeyboardInterrupt, EOFError):
            print()
        return 0

    slug = resolve_department(args.department, departments)
    if slug is None:
        print(f"Departamento desconocido: {args.department}. Usa --list.", file=sys.stderr)
        return 2
    professors = load_department(session, slug, args.sort)
    print()
    print_table(professors)
    if args.json:
        save_json(professors, args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
