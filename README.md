# Reinsurance Business Plan Model (demo_youtube)

MySQL + Python + Streamlit demo of a reinsurer business plan model.

```
ODS (MySQL inputs) → Python engine (lob.py, main.py) → DWD (MySQL outputs) → ADS views → Streamlit (app.py)
```

See [DESIGN.md](DESIGN.md) for the full technical design (schema, formulas, batch lifecycle, page specifications, assumptions, validation rules).

## Quick start

Use the virtual environment at `C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv`.

```powershell
cd C:\Users\actuaryalonso\Desktop\BusinessPlan_Youtube

# one-off: create DWD tables / ADS views and seed ods_batch (idempotent)
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\python.exe main.py --init-db

# calculate all batches (or: --batch-id 1)
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\python.exe main.py

# launch the Streamlit app
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\streamlit.exe run app.py
```

Database credentials live in `.env` (git-ignored); copy `.env.example` and fill in `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`. The database `demo_youtube` already contains the ODS data (batch `2026Q4 R1`, LOB `ABAA`).

## Pages

| # | Page | What it does |
|---|---|---|
| 1 | Batch Administration | Create a batch by copying an existing one (valuation quarter + round), delete a batch, review all batches |
| 2 | Business Plan | Batch A/B selection, update Batch B assumptions (EPI, LR, AcqR), UY-indexed EPI/LR/AcqR comparison (A, B, Delta) |
| 3 | Data Management | Download Excel template, upload inputs with validation, run calculation, view run log |
| 4 | Underwriting Year | Batch B UY-basis results (EPI, EAC, UL, UY Profit) by UY column; comparison for a selected UY |
| 5 | Financial Year | Batch B FY-basis results (GEP, GEC, GIL, FY Profit) by FY column; comparison for a selected FY with a UY source filter and source-of-profit-by-UY table |

Sidebar filters (Region, LOB, TYPE, NATURE; empty = All) apply across the comparison and results pages. Batch A / Batch B selectors appear at the top of Pages 2, 4 and 5 only.

## Key files

- `sql/schema.sql` — ODS batch master, DWD tables, ADS views
- `lob.py` — `LOB` class with UY and FY calculation steps
- `main.py` — engine orchestration (loops LOBs per batch, writes DWD, logs runs) + CLI
- `services.py` — batch admin, assumptions, uploads, ADS reads, aggregations
- `excel_io.py` — template builder and upload validation
- `app.py` + `page_*.py` — Streamlit shell, sidebar filters and the five pages
