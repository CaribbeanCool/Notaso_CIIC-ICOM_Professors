# Notaso_CIIC-ICOM_Professors
A Python web scraper for [Notaso](https://notaso.com/universities/urpm/) (UPR Mayagüez) that:
1. Lists every professor in CIIC/INSO (same Notaso department), ICOM or INEL with their letter grade, percentage and number of evaluations.
2. Shows each professor's detail scores (Responsabilidad, Personalidad, Dificultad, Trabajo) and every student comment with author and date.

## How to Run
Install the dependencies:
```
pip install -r requirements.txt
```
Interactive menu:
```
python scraper.py
```
Print one department's table and exit (`ciic` or `inso`, `icom`, `inel`):
```
python scraper.py ciic --sort nota
```
Save every professor and their comments as JSON:
```
python scraper.py icom --json icom.json
```
`--sort` accepts `nombre` (default), `nota` or `evaluaciones`.

### NOTE: THIS REPOSITORY TAKES IDEAS FROM [HERE](https://github.com/sotam1069/Notaso-Professor-Grade)
