# Reinsurance Business Plan Model

A compact, end-to-end business plan model for a reinsurer:

```
ODS (MySQL inputs) ──► Python engine (main.py + lob.py) ──► DWD (MySQL outputs) ──► ADS views ──► Streamlit (app.py)
```

- **Database:** MySQL schema `demo_youtube` (connection read from `.env`).
- **Engine:** `lob.py` defines the `LOB` calculation class; `main.py` creates one `LOB` instance per line of business in `ods_lob` and loops the calculation over all instances.
- **Front end:** `app.py` is the Streamlit shell (navigation, sidebar filters, dispatch) and each of the five pages lives in its own `page_*.py` module, using the `ads_*` views. Batch A / Batch B selectors are at the top of the comparison pages (pages 2, 4 and 5), not in the sidebar.

---

## 1. Project layout

| File | Purpose |
|---|---|
| `config.py` | Configuration: DB connection (from `.env`), model constants, page names, earned-pattern rule. |
| `db.py` | SQLAlchemy engine, SQL helpers, idempotent schema bootstrapping, run-log writer. |
| `lob.py` | `LOB` calculation class (one instance per line of business is created by `main.py`). |
| `main.py` | Calculation engine entry point (`python main.py`): builds a `LOB` instance per `ods_lob` row, loops all instances, batch runner, CLI. |
| `services.py` | Batch administration, assumption edits, upload writes, ODS exports. |
| `excel_io.py` | Excel template generation and upload parsing/validation. |
| `app.py` | Streamlit front end shell: page config, CSS, sidebar navigation, portfolio filters, dispatch. |
| `ui_common.py` | Shared UI helpers, cached ADS reads, flash messages, portfolio filtering and the top-of-page Batch A / Batch B selectors. |
| `page_batch_admin.py` | Page 1 · Batch Administration. |
| `page_business_plan.py` | Page 2 · Business Plan. |
| `page_data_management.py` | Page 3 · Data Management. |
| `page_underwriting_year.py` | Page 4 · Underwriting Year. |
| `page_financial_year.py` | Page 5 · Financial Year. |
| `ui_tables.py` | Shared table styling and Batch A / Batch B comparison builders. |
| `sql/schema.sql` | DWD tables and ADS views (run automatically by `ensure_schema()`). |
| `.env.example` | Template for DB connection settings. Copy to `.env`; `.env` is git-ignored. |

---

## 2. Setup

The project is developed against the existing environment
`C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv` (Python 3.12) but is self-contained and portable.

```powershell
# 1. Activate the virtual environment (or create your own and pip install -r requirements.txt)
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\Activate.ps1

# 2. Configure the database connection
Copy-Item .env.example .env   # then edit DB_HOST / DB_USER / DB_PASSWORD / DB_NAME

# 3. Run the calculation engine (also creates DWD tables and ADS views on first run)
python main.py

# 4. Launch the front end
streamlit run app.py
```

The existing `.env` in the working folder already points at `demo_youtube`; it is ignored by git.

Useful engine commands:

```powershell
python main.py                      # calculate every batch (oldest first)
python main.py --batch 2026Q4 1     # calculate one batch
```

---

## 3. Database design

### 3.1 Naming convention

- `ods_*` — raw input tables
- `dwd_*` — calculated outputs written by the engine
- `ads_*` — views built on DWD (and dimensions) used by Streamlit

### 3.2 ODS inputs

The three delivered input tables are used as-is; `ensure_schema()` only adds
`AUTO_INCREMENT` ids and batch indexes so inserts work.

| Table | Content |
|---|---|
| `ods_lob` | LOB dimension: `bp_code`, `region`, `lob`, `type`, `nature` (16 lines of business). |
| `ods_data_nb` | Assumptions per `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type` (`EPI`, `LR`, `AcqR`), `UY`, `UQ`. |
| `ods_pattern` | Patterns per batch/bp_code/`assumption_type`/`ri_basis`/`DQ`: `Written Pattern`, `Earned Pattern`, `Payment Pattern`. Only `Earned Pattern` (with `ri_basis = 'ALL'`) is used in this demo. |
| `ods_batch` | Added batch register. A **batch** is identified by `(valuation_quarter, valuation_round)`; stores optional name, description, source batch, creation metadata. Existing ODS batch keys are auto-registered. |

### 3.3 DWD outputs

| Table | Grain | Key measures |
|---|---|---|
| `dwd_uy_result` | batch × bp_code × UY × UQ | `epi`, `lr`, `acq_r`, `ul`, `uac`, `uy_profit` |
| `dwd_fy_result` | batch × bp_code × UY × UQ × DQ (positive weights only) | `epi`, `earned_pattern`, `gep`, `lr`, `gil`, `acq_r`, `gec`, `fy_profit`, plus derived `FY`, `FQ` |
| `dwd_run_log` | one row per event | calculation/upload/batch events, status, timings, rows, message, warnings |

A calculation replaces all DWD rows for the batch in one transaction; if
validation fails the previous results are kept and a `FAILED` run-log row is written.

### 3.4 ADS views

| View | Use |
|---|---|
| `ads_batch_summary` | Page 1 batch summary, KPI tiles, default selectors. |
| `ads_uy_detail` | UY results at UQ grain (weighted-rate building block). |
| `ads_uy_result` | UY-level EPI, EAC, UL, UY Profit, effective LR/AcqR. Pages 2 and 4. |
| `ads_fy_result` | FY-level GEP, GIL, GEC, FY Profit. Page 5. |
| `ads_fy_by_uy` | FY result by source UY. Page 5 profit-source analysis. |
| `ads_run_log` | Page 3 run log. |

---

## 4. Calculation engine

`lob.py` defines a single `LOB` class containing the calculation steps. For each
batch, `main.py` reads all rows from `ods_lob`, creates one `LOB` instance per
line of business (passing its inputs, pattern rows and dimension metadata), and
then loops over all instances, collecting the UY and FY rows. LOB instances
without input rows are skipped and reported in the run message; a new `bp_code`
added to `ods_lob` is picked up automatically on the next run.

### 4.1 Formulas

For every batch, bp_code, underwriting year `UY` and quarter `UQ`:

| Measure | Formula |
|---|---|
| `UL` | `EPI × LR` |
| `UAC` (shown as **EAC** on the UY page) | `EPI × AcqR` |
| `UY Profit` | `EPI − UL − UAC` |
| `GEP` | `EPI × Earned Pattern[DQ]` |
| `GIL` | `GEP × LR` |
| `GEC` | `GEP × AcqR` |
| `FY Profit` | `GEP − GIL − GEC` |

Out of scope for this demo: retro recoveries, ULAE, discounting, risk margin,
written premium and claim payments.

### 4.2 Calendar mapping (UQ + DQ → FY, FQ)

Duration quarter `DQ` 1 is the calendar quarter in which the underwriting
quarter (`UY`, `UQ`) begins:

```
calendar_index = UY × 4 + (UQ − 1) + (DQ − 1)
FY = calendar_index // 4      FQ = calendar_index % 4 + 1
```

Example: UY 2027 UQ 4 with DQ 2 earns in 2028 Q1. Financial years are therefore
calendar years.

### 4.3 Earned pattern normalisation (important)

An earned pattern is a distribution of premium over duration quarters and
should sum to **1.0**. The delivered `ods_pattern` Earned Pattern values
(`0.003, 0.002, 0.002, 0.002, 0.001`) sum to **0.01**, while Written and
Payment patterns sum to 1.0. Using 0.01 directly would make total FY profit
differ from total UY profit by a factor of 100.

The engine therefore checks the sum:

- If `|sum − 1| ≤ PATTERN_SUM_TOLERANCE` (0.0001): use as provided.
- Otherwise, when `NORMALIZE_EARNED_PATTERN = True` (default): rescale all
  weights proportionally to sum to 1.0 and write an explicit warning to the run
  log. For the current data the factor is ×100, giving weights
  `0.30, 0.20, 0.20, 0.20, 0.10` — and total FY profit reconciles exactly to
  total UY profit.
- Set `NORMALIZE_EARNED_PATTERN = False` in `config.py` to make a non-unit sum a
  hard validation failure instead.

The ODS table is never modified by the engine; the warning appears on the batch
summary, the calculation result and in the run log.

### 4.4 Seed batch results (2026Q4 R1, ABAA)

| Measure | Total |
|---|---:|
| EPI | 2,300.00 |
| UL | 1,355.00 |
| EAC / UAC | 460.00 |
| UY Profit | 485.00 |
| GEP | 2,300.00 |
| GIL | 1,355.00 |
| GEC | 460.00 |
| FY Profit | 485.00 |

---

## 5. Front end (`streamlit run app.py`)

**Sidebar**
- Navigation across the five pages.
- Portfolio filters: **Region**, **LOB**, **TYPE**, **NATURE** multi-selects; empty selection = All. Filters apply to pages 2, 4 and 5.
- Batch selection is **not** shown in the sidebar.

**Batch selection (top of pages 2, 4 and 5 only)**
- Two selection boxes at the top of each comparison page: **Batch A (old)** and **Batch B (new)**.
- Batch comparison is enabled on pages 2, 4 and 5. Batch B is the current/editable plan; Batch A is the comparison base.

**Page 1 · Batch Administration**
- KPI tiles and a summary table of all batches (inputs, LOBs, UY/FY ranges, totals, last calculation status, data-quality warnings).
- Create a new valuation batch: choose an existing quarter (round auto-suggests next) or a new quarter; optionally copy assumptions and patterns from any existing batch. Copied batches are calculated immediately.
- Delete a batch with confirmation (inputs, outputs and results are removed; logs are retained; at least one batch must remain).

**Page 2 · Business Plan**
- Top-of-page **Batch A (old)** and **Batch B (new)** selectors.
- Editable assumption grid for **Batch B** at bp_code × UY × UQ grain: change `EPI`, `LR`, `AcqR`; "Save changes & recalculate Batch B" writes to ODS and reruns the engine.
- Batch comparison for selected inputs `EPI`, `LR`, `AcqR`: UY row index, columns ordered **Batch A**, **Batch B**, **Delta (B-A)** for each selected input, with a weighted Total row.
- UY effective `LR` / `AcqR` are EPI-weighted across underwriting quarters and filtered LOBs.

**Page 3 · Data Management**
- **Download template:** prefilled from a selected batch, or blank headers-only, with instructions and data validation lists.
- **Upload inputs:** select target batch, upload `.xlsx`, review validation errors/warnings and sheet previews, then apply (replaces `ods_data_nb` / `ods_pattern` for the batch, upserts `ods_lob`) and optionally recalculate.
- **Run calculation:** run one batch or all batches; latest outcome, row counts and warnings.
- **Run log:** filterable log of calculations, uploads, batch creation/deletion and assumption updates.

**Page 4 · Underwriting Year**
- Top-of-page **Batch A (old)** and **Batch B (new)** selectors.
- UY basis result for Batch B: `EPI`, `EAC` (= `UAC = EPI × AcqR`), `UL`, `UY Profit`.
- Batch comparison for selected UYs with selectable metrics and a Total row.

**Page 5 · Financial Year**
- Top-of-page **Batch A (old)** and **Batch B (new)** selectors.
- FY basis result for Batch B: `GEP`, `GIL`, `GEC`, `FY Profit` by financial year.
- Batch comparison for selected FYs and metrics, with an additional **UY filter (profit source)**.
- "Source of FY profit by UY" table shows each underwriting year's contribution to FY profit for Batch A, Batch B and the delta.

---

## 6. Data quality notes

- **Earned Pattern sum:** see §4.3. Rescaled automatically with a logged warning.
- **Only ABAA has inputs** in the seed data; the other 15 LOBs are present in
  `ods_lob`, are looped by the engine, reported as skipped, and produce no rows.
  Use the upload template to add inputs for other LOBs (new bp_codes present in
  `ods_lob` are supported automatically).
- **UY and FY are complete:** because the normalised earned pattern sums to
  1.0, total FY profit equals total UY profit (485.00 in the seed batch).
- **Assumption units:** `EPI` is a monetary amount; `LR` and `AcqR` are decimals
  (`0.60` = 60 %, `0.20` = 20 %).

---

## 7. Verification checklist

```powershell
python -m py_compile config.py db.py lob.py main.py excel_io.py services.py app.py ui_common.py ui_tables.py page_*.py
python main.py                 # SUCCESS + one rescaled-pattern warning
streamlit run app.py
```

The engine, ADS views, batch copy/edit/delete, template round-trip, upload
validation and all five Streamlit pages were exercised against `demo_youtube`.
