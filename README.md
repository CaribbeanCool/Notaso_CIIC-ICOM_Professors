# Notaso_CIIC-ICOM_Professors
A Python web scraper for [Notaso](https://notaso.com/universities/urpm/) (UPR Mayagüez) that:
1. Lists every professor in CIIC/INSO (same Notaso department), ICOM or INEL with their letter grade, percentage and number of evaluations.
2. Shows each professor's detail scores (Responsabilidad, Personalidad, Dificultad, Trabajo) and every student comment with author and date.

## How to Run
Install the dependencies:
```
pip install -r requirements.txt
```
Interactive terminal UI:
```
python scraper.py
```
| Key | Action |
| --- | --- |
| `1` `2` `3` | Switch to CIIC/INSO, ICOM or INEL (or click the tabs) |
| `↑` `↓` | Move through professors; details and comments update on the right |
| `Enter` | Jump to the comments to scroll them (`Esc` to go back) |
| `/` | Search by name (accents optional: `schutz` finds Schütz) |
| `s` | Change sort order: name, grade, evaluations, latest review (or click a column header) |
| `a` | Switch between current professors only (default) and all professors |
| `o` | Open the professor's Notaso page in your browser |
| `j` | Export the current department to `<dept>.json` |
| `r` | Reload from Notaso |
| `q` | Quit |

Print one department's table and exit (`ciic` or `inso`, `icom`, `inel`):
```
python scraper.py ciic --sort nota
```
Save every professor and their comments as JSON:
```
python scraper.py icom --json icom.json
```
`--sort` accepts `nombre` (default), `nota`, `evaluaciones` or `ultima` (newest review first).

### Current professors only
By default, only professors with at least one review from **2020 or later** are shown, so professors who are probably no longer in the department are hidden. Professors with both old and new reviews stay. Notaso dates only written comments, so professors with ratings but no comments are hidden too.
```
python scraper.py ciic --desde 2022   # use a different cutoff year
python scraper.py ciic --todos        # show everyone
```
In the TUI, press `a` to switch between current and all professors.

### NOTE: THIS REPOSITORY TAKES IDEAS FROM [HERE](https://github.com/sotam1069/Notaso-Professor-Grade)
