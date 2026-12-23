# Reinsurance Business Plan Demo

A compact reinsurer business-plan model: **MySQL** holds the data, a **Python** engine performs the calculations, and **Streamlit** provides the front end.

```
ODS inputs → Python engine (per LOB) → DWD results → ADS views → Streamlit pages
```

Full technical design: [DESIGN.md](DESIGN.md).

## Quick start

1. Create `.env` from `.env.example` and fill in the MySQL connection details (`DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`). `.env` is git-ignored — never commit it.
2. Install dependencies (or use your existing virtual environment):

   ```
   pip install -r requirements.txt
   ```

3. Launch the app:

   ```
   streamlit run app.py
   ```

On first start the app creates any missing DWD tables and ADS views from `sql/schema.sql`. If the ODS tables are populated (`ods_lob`, `ods_data_nb`, `ods_pattern`), it seeds **Batch A** (from ODS) and **Batch B** (a copy of Batch A) and calculates both.

## Pages

| # | Page | What it does |
|---|---|---|
| 1 | **Batch Administration** | Create a batch (copy an existing batch or current ODS inputs), delete a batch, and see the batch summary table. |
| 2 | **Business Plan** | Select Batch A (old) / Batch B (new); edit Batch B's EPI, LR and AcqR; save to recalculate; compare Batch A, Batch B and Delta (B−A) by UY/UQ. |
| 3 | **Data Management** | Download the blank template or current ODS data, upload and validate an ODS workbook, run the calculation, inspect the run log. |
| 4 | **Underwriting Year** | UY-basis results (EPI, EAC, UL, UY Profit) per batch, a quarterly grid with UY across columns, and a batch comparison for a selected UY. |
| 5 | **Financial Year** | FY-basis results (GEP, GEC, GIL, FY Profit) with financial years across columns, a batch comparison for a selected FY, and a UY filter showing the source of FY profit by underwriting year. |

The sidebar holds the navigation and four global multi-select filters (**Region**, **LOB**, **TYPE**, **NATURE**; empty selection = All; applied on Pages 2, 4 and 5). Batch A / Batch B selectors live at the top of Pages 2, 4 and 5, not in the sidebar.

## Model summary

All amounts are USD 000. For each underwriting-year cohort (UY, UQ):

| Measure | Formula |
|---|---|
| UL | EPI × LR |
| UAC (shown as EAC) | EPI × AcqR |
| UY Profit | EPI − UL − UAC |
| GEP | EPI × Earned Pattern[DQ] |
| GIL | GEP × LR |
| GEC | GEP × AcqR |
| FY Profit | GEP − GIL − GEC |

The Earned Pattern is applied from the cohort's own quarter (`DQ = 1` lands in `UY/UQ`), through full run-off. Retro recoveries, ULAE, discounting, risk margin, written premium and claim payments are intentionally excluded; Written Pattern and Payment Pattern are stored but not used.

With the demo ODS data (ABAA only, 20 cohorts), both Batch A and Batch B start at **EPI 2,300.0**, **UL 1,355.0**, **UAC 460.0**, **UY/FY Profit 485.0**. The other 15 LOBs have no new-business data and are skipped with a note in the run log.

## Command line and tests

```
python main.py                     # recalculate all batches
python main.py --batch "Batch B"   # recalculate one batch by name or id
pytest -q                          # engine and Excel validation unit tests (no DB required)
```

## Project layout

```
app.py                  Streamlit shell (bootstrap, sidebar, page dispatch)
page_*.py               One module per page (batch admin, business plan, data management, UY, FY)
config.py               Environment loading + model/UI configuration
db.py                   MySQL engine, schema init, ODS/DWD/ADS reads & writes
lob.py                  LOB class: validation + UY and FY calculation steps
main.py                 Engine orchestration + CLI
services.py             Cached ADS reads + business workflows
excel_io.py             Template/export builders and upload validation
ui_common.py            Theme, sidebar, batch selectors, formatting helpers
ui_tables.py            Display-ready table and Styler builders
sql/schema.sql          ODS, DWD tables and ADS views
tests/                  Unit tests
DESIGN.md               Technical design document
```
