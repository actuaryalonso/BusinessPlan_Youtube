# Technical Design — Reinsurance Business Plan Demo

**Stack:** MySQL 8 (database) · Python (calculation engine) · Streamlit (front end)

This document describes the architecture, database design, calculation logic, workflows and front-end behaviour of the demo. The previous implementation was discarded and this version is a clean rebuild; `Design/711 Re Business Plan Demo.xlsx` is kept only as reference material for the input shape and formulas.

---

## 1. Architecture

```
 Excel template / upload
        │  validate (excel_io.py)
        ▼
┌──────────────────────────────────────────────┐
│ ODS — raw inputs (MySQL)                     │
│   ods_lob · ods_data_nb · ods_pattern       │
└───────────────────────┬──────────────────────┘
                        │ snapshot copy on batch creation
                        ▼
┌──────────────────────────────────────────────┐
│ DWD — batch snapshots + results (MySQL)      │
│   dwd_batch · dwd_batch_lob · dwd_batch_nb   │
│   dwd_batch_pattern · dwd_uy_result          │
│   dwd_fy_result · dwd_run_log · dwd_meta     │
└───────────────────────┬──────────────────────┘
                        │ main.py → LOB class per line of business
                        │ (writes dwd_uy_result / dwd_fy_result)
                        ▼
┌──────────────────────────────────────────────┐
│ ADS — SQL views on DWD (MySQL)               │
│   ads_batch_summary · ads_lob_dimension      │
│   ads_assumption_detail · ads_uy_result      │
│   ads_fy_result · ads_fy_quarterly           │
│   ads_fy_by_source · ads_run_log             │
└───────────────────────┬──────────────────────┘
                        │ cached pandas reads (30 s TTL, cleared on writes)
                        ▼
┌──────────────────────────────────────────────┐
│ Streamlit front end                          │
│   app.py (shell) + page_*.py (five pages)    │
│   ui_common.py (layout, filters, format)     │
│   ui_tables.py (tables + Stylers)            │
└──────────────────────────────────────────────┘
```

Design principles:

- **ODS is never edited by the model.** Assumption edits and calculations work on per-batch snapshots in DWD, so "old vs new" comparisons are reproducible and an ODS upload cannot silently change an existing batch.
- **The front end reads only ADS views** for results and metadata (the Data Management page also reads the raw ODS tables to export/upload templates).
- **All writes go through `services.py`**, which keeps snapshots, results, batch status and the run log consistent and invalidates the read cache.
- **The calculation engine is pure Python + pandas** (`lob.py`, orchestration in `main.py`) and can run without Streamlit or Streamlit's database layer via the CLI.

### 1.1 File map

| File | Responsibility |
|---|---|
| `config.py` | Loads `.env`; DB settings; model conventions (bounds, pattern names, tolerances); page metadata; labels; run types; cache TTL. |
| `db.py` | SQLAlchemy engine (PyMySQL); idempotent schema creation from `sql/schema.sql`; all reads/writes for ODS, DWD and ADS; secret redaction in errors. |
| `lob.py` | `LOB` class: validation and calculation steps for one line of business. |
| `main.py` | Engine entry point: `calculate_snapshot` loops over LOBs, instantiates one `LOB` each; `run_batch_calculation` persists results and writes a run-log row; CLI (`python main.py`). |
| `services.py` | Cached ADS reads; seeding; create/delete batch; assumption update + recalculate; run calculation; ODS load + run log. |
| `excel_io.py` | Blank template, current-ODS export, upload parser and validation rules. No database writes. |
| `ui_common.py` | CSS theme, sidebar navigation + global filters, batch selectors, page headers, formatting, flash messages, metric tiles. |
| `ui_tables.py` | Display-ready tables: assumption comparison, UY/FY result tables, grids, comparisons, source-of-FY tables, batch summary, run log, Stylers. |
| `app.py` | Streamlit shell: page config, bootstrap (schema + seed), sidebar, flash, page dispatch, friendly error handling. |
| `page_batch_admin.py` | Page 1 — Batch Administration. |
| `page_business_plan.py` | Page 2 — Business Plan. |
| `page_data_management.py` | Page 3 — Data Management. |
| `page_underwriting_year.py` | Page 4 — Underwriting Year. |
| `page_financial_year.py` | Page 5 — Financial Year. |
| `sql/schema.sql` | Canonical DDL for ODS, DWD tables and ADS views. |
| `tests/` | Pure unit tests for engine and Excel validation (no DB required). |
| `.streamlit/config.toml` | Theme colours, font, minimal toolbar. |
| `.env` / `.env.example` | MySQL connection (`.env` is git-ignored). |

---

## 2. Database design

Database: `demo_youtube` (configured via `.env`). Naming convention: `ods_` raw inputs, `dwd_` batch data/results, `ads_` views for the front end.

### 2.1 ODS — raw inputs

| Table | Columns (besides `id`) | Notes |
|---|---|---|
| `ods_lob` | `bp_code`, `region`, `lob`, `type`, `nature` | LOB master (16 rows in the demo). `bp_code` is the join key. |
| `ods_data_nb` | `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type`, `UY`, `UQ`, `in_value` | New-business assumptions. `assumption_type` ∈ {`EPI`, `LR`, `AcqR`}. EPI in USD 000; LR and AcqR are decimals. 60 rows for ABAA (2027–2031 × Q1–Q4 × 3 measures). |
| `ods_pattern` | `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type`, `ri_basis`, `DQ`, `in_value` | Development patterns. `assumption_type` ∈ {`Written Pattern`, `Earned Pattern`, `Payment Pattern`}; `ri_basis` = `ALL`; 50 rows for ABAA (DQ 1–23). |

`replace_ods` regenerates surrogate `id` values sequentially (1..n) on each upload; the upload format does not require `id`.

### 2.2 DWD — batches, snapshots, results, run log

**Batch = an independent snapshot of inputs + its own calculated results.** Creating a batch copies the three input datasets into `dwd_batch_lob`, `dwd_batch_nb` and `dwd_batch_pattern`. Editing Batch B on Page 2 changes only that batch's `dwd_batch_nb` rows. Deleting a batch cascades to its snapshots and results; run-log rows are intentionally kept as history.

| Table | Key / columns | Purpose |
|---|---|---|
| `dwd_meta` | `meta_key` PK, `meta_value` | One-time seed marker (`seeded = 1`). |
| `dwd_batch` | `batch_id` PK AI, `batch_name` UNIQUE, `description`, `source_label`, `status`, `created_at`, `updated_at` | Batch registry. `status` ∈ `PENDING`, `RUNNING`, `READY`, `FAILED`. `source_label` records where the snapshot came from (e.g. `ODS raw inputs (current)`, `Copy of Batch A`). |
| `dwd_batch_lob` | PK (`batch_id`, `bp_code`), `region`, `lob`, `type`, `nature` | Snapshot of `ods_lob`; FK → `dwd_batch` ON DELETE CASCADE. |
| `dwd_batch_nb` | PK (`batch_id`, `bp_code`, `UY`, `UQ`, `assumption_type`), `in_value` | Snapshot of new-business assumptions; FK cascade. |
| `dwd_batch_pattern` | PK (`batch_id`, `bp_code`, `assumption_type`, `ri_basis`, `DQ`), `in_value` | Snapshot of patterns; FK cascade. |
| `dwd_uy_result` | PK (`batch_id`, `bp_code`, `UY`, `UQ`), LOB dimensions, `epi`, `lr`, `acq_r`, `ul`, `uac`, `uy_profit` | Underwriting-year ultimate results; one row per cohort quarter per LOB. FK cascade. |
| `dwd_fy_result` | PK (`batch_id`, `bp_code`, `UY`, `UQ`, `dq`), LOB dimensions, `fy_year`, `fy_q`, `fy_quarter`, `epi`, `lr`, `acq_r`, `earn_factor`, `gep`, `gec`, `gil`, `fy_profit` | Earned results at cohort × development-quarter granularity, so FY profit can be traced back to its originating UY/UQ. Index on (`batch_id`, `fy_year`, `fy_q`). FK cascade. |
| `dwd_run_log` | `run_id` PK AI, `run_type`, `batch_id` (no FK), `batch_name`, `trigger_source`, `status`, `started_at`, `finished_at`, `duration_ms`, `lobs_processed`, `lobs_skipped`, `n_rows_uy`, `n_rows_fy`, `message` | History of `BATCH_CALC` runs and `ODS_LOAD` events. `batch_id`/`batch_name` are snapshots, so rows survive batch deletion. |

Result rows also carry the LOB classification (`region`, `lob`, `type`, `nature`) snapshotted from `dwd_batch_lob`, so historical batches remain stable if the ODS LOB master later changes.

### 2.3 ADS — views consumed by the front end

| View | Source | Purpose |
|---|---|---|
| `ads_batch_summary` | `dwd_batch` + scalar aggregates of snapshots/results/run log | Batch registry with counts, totals (`total_epi`, `total_ul`, `total_uac`, `total_uy_profit`, `total_gep`, `total_gil`, `total_gec`, `total_fy_profit`) and latest run info. |
| `ads_lob_dimension` | `dwd_batch_lob` | Distinct Region / LOB / TYPE / NATURE values for sidebar filters. |
| `ads_assumption_detail` | `dwd_batch_nb` + `dwd_batch` + `dwd_batch_lob` | Long-form assumptions with LOB dimensions, used by Page 2 editor and comparison. |
| `ads_uy_result` | `dwd_uy_result` + `dwd_batch` | UY-basis rows; exposes `uac` and an `eac` alias. |
| `ads_fy_result` | `dwd_fy_result` + `dwd_batch` | FY-basis results aggregated to financial year × LOB. |
| `ads_fy_quarterly` | `dwd_fy_result` + `dwd_batch` | FY-basis results aggregated to financial quarter × LOB. |
| `ads_fy_by_source` | `dwd_fy_result` + `dwd_batch` | FY results grouped by originating `UY` × financial year × LOB — powers the Page 5 UY source view. |
| `ads_run_log` | `dwd_run_log` | Run-log history for Page 3. |

### 2.4 Initialisation and seeding

- `db.ensure_database()` executes `sql/schema.sql` statement by statement. All statements are idempotent (`CREATE TABLE IF NOT EXISTS`, `CREATE OR REPLACE VIEW`).
- On application bootstrap (`app.py` → cached `bootstrap()`), `services.seed_demo_if_needed()` runs once:
  - If `dwd_meta.seeded` is not set and no batches exist and ODS has LOB, NB and pattern rows, it creates **Batch A** from ODS and **Batch B** as a copy of Batch A, calculating each.
  - It then writes `seeded = 1`, so deleting all batches later does not recreate them.
- The demo database starts with `Batch A` and `Batch B` identical (EPI 2,300; UY/FY Profit 485).

---

## 3. Calculation engine

### 3.1 Formulas

All monetary values are in **USD 000**. Let EPI, LR and AcqR be the cohort assumptions at underwriting year `UY` and quarter `UQ`, and let the Earned Pattern factor at development quarter `DQ` be `w(DQ)`.

| Basis | Measure | Formula | Stored / shown as |
|---|---|---|---|
| Underwriting year (ultimate) | Ultimate Loss | `UL = EPI × LR` | `ul` |
| | Acquisition cost | `UAC = EPI × AcqR` | `uac` (also exposed as `eac`) |
| | UY Profit | `UY Profit = EPI − UL − UAC` | `uy_profit` |
| Financial year (earned) | Gross Earned Premium | `GEP = EPI × w(DQ)` | `gep` |
| | Gross Incurred Loss | `GIL = GEP × LR` | `gil` |
| | Gross Earned Commission / acquisition cost | `GEC = GEP × AcqR` | `gec` |
| | FY Profit | `FY Profit = GEP − GIL − GEC` | `fy_profit` |

**Naming note:** the brief uses `UAC` in the formula list and `EAC` on the Page 4 results list. They refer to the same quantity (`EPI × AcqR`). The engine and DWD column are `uac`; the ADS view exposes `eac` as an alias and Page 4 labels it **EAC (UAC)**.

**Explicitly out of scope (per brief):** retro recoveries, ULAE, discounting, risk margin, written premium, claim payments. Written Pattern and Payment Pattern are stored and lightly validated but not used. There is no UPR/DAC/reserve roll-forward.

### 3.2 Earned Pattern timing

The Earned Pattern is applied from the cohort's own quarter:

```
calendar_index = UY × 4 + (UQ − 1) + (DQ − 1)
fy_year        = calendar_index // 4
fy_quarter     = calendar_index % 4 + 1
```

- `DQ = 1` lands in `(UY, UQ)`; `DQ = 2` lands in the next calendar quarter, and so on.
- Only non-zero pattern factors are written to `dwd_fy_result`. For the demo pattern (`0.3, 0.2, 0.2, 0.2, 0.1`), each of the 20 cohorts produces 5 rows (100 FY rows for ABAA).
- The FY horizon is the **full run-off** of all cohorts. For the demo data that is 2027Q1 – 2032Q4; FY totals reconcile exactly to UY totals (`GEP = EPI`, `GIL = UL`, `GEC = UAC`, `FY Profit = UY Profit`). The reference workbook stops its template output at 2031Q4; the demo deliberately extends to full run-off so that earned and ultimate results reconcile.

Example (2027Q1 cohort, EPI 100, LR 0.5, AcqR 0.2, pattern 0.3 / 0.2 / 0.2 / 0.2 / 0.1):

| DQ | Calendar quarter | GEP | GIL | GEC | FY Profit |
|---|---|---|---|---|---|
| 1 | 2027Q1 | 30.0 | 15.0 | 6.0 | 9.0 |
| 2 | 2027Q2 | 20.0 | 10.0 | 4.0 | 6.0 |
| 3 | 2027Q3 | 20.0 | 10.0 | 4.0 | 6.0 |
| 4 | 2027Q4 | 20.0 | 10.0 | 4.0 | 6.0 |
| 5 | 2028Q1 | 10.0 | 5.0 | 2.0 | 3.0 |

### 3.3 `LOB` class (`lob.py`)

The class is constructed with `bp_code`, LOB attributes, the LOB's new-business assumption rows and pattern rows. Steps:

1. **Validate** (`validation_issues`): non-empty assumptions; supported types; numeric values; UQ 1–4; UY in range; complete `EPI / LR / AcqR` grid for every `(UY, UQ)` cohort; bounds (EPI ≥ 0, 0 ≤ LR ≤ 2, 0 ≤ AcqR ≤ 1); Earned Pattern on `ri_basis = 'ALL'` present, non-negative, positive integer DQ, and summing to 1.0 within `1e-6`.
2. **Pivot assumptions** into one row per `(UY, UQ)` cohort (`_pivot_assumptions`).
3. **UY ultimates** (`_calculate_uy`): compute `ul`, `uac`, `uy_profit` for each cohort quarter.
4. **FY earned results** (`_calculate_fy`): for each cohort and each non-zero Earned Pattern point, map `DQ` to the calendar quarter and compute `gep`, `gec`, `gil`, `fy_profit`; sort by financial year/quarter, then origin.
5. Return `LOBResult(bp_code, uy_rows, fy_rows)`. Any validation issue raises `LOBValidationError`.

`LOB.calendar_quarter(UY, UQ, DQ)` is a static helper implementing the calendar arithmetic.

### 3.4 Orchestration (`main.py`)

`calculate_snapshot(lobs, assumptions, patterns)`:

- Filters the LOB master from the batch snapshot (ordered by `bp_code`) and groups assumptions/patterns by `bp_code`.
- Instantiates **one `LOB` per LOB in the master** and calculates it.
- LOBs with no new-business assumptions are counted as skipped and listed in the run message (the demo has data only for ABAA, so 15 LOBs are skipped by design).
- A LOB with invalid inputs is skipped with its reason recorded in the message; it does not abort the batch.
- If at least one LOB produces results the outcome is OK; otherwise the run fails with a message.

`run_batch_calculation(batch_id, trigger)`:

1. Sets batch status `RUNNING`.
2. Clears existing `dwd_uy_result` / `dwd_fy_result` for the batch (no stale results can survive a failed run).
3. Loads the batch snapshot from `dwd_batch_lob` / `dwd_batch_nb` / `dwd_batch_pattern`.
4. Calls `calculate_snapshot`.
5. If OK: inserts results, sets batch status `READY`, log status `SUCCESS`. If not: batch `FAILED`, log `FAILED`.
6. On any exception: batch `FAILED`, results cleared, message `Calculation failed: …` with DB secrets redacted.
7. Appends a `BATCH_CALC` row to `dwd_run_log` (LOBs processed/skipped, rows written, duration, trigger).

### 3.5 Demo reference results (Batch A = ODS inputs)

**Underwriting-year basis**

| UY | EPI | EAC (UAC) | UL | UY Profit | Margin |
|---|---:|---:|---:|---:|---:|
| 2027 | 700.0 | 140.0 | 395.0 | 165.0 | 23.6% |
| 2028 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| 2029 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| 2030 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| 2031 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| **Total** | **2,300.0** | **460.0** | **1,355.0** | **485.0** | **21.1%** |

**Financial-year basis**

| FY | GEP | GEC | GIL | FY Profit | Margin |
|---|---:|---:|---:|---:|---:|
| 2027 | 380.0 | 76.0 | 211.5 | 92.5 | 24.3% |
| 2028 | 560.0 | 112.0 | 327.5 | 120.5 | 21.5% |
| 2029 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| 2030 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| 2031 | 400.0 | 80.0 | 240.0 | 80.0 | 20.0% |
| 2032 | 160.0 | 32.0 | 96.0 | 32.0 | 20.0% |
| **Total** | **2,300.0** | **460.0** | **1,355.0** | **485.0** | **21.1%** |

These totals are asserted in `tests/test_engine.py` on synthetic inputs with the same structure, and were verified against the seeded demo data.

### 3.6 Command line

```
python main.py                      # recalculate all batches
python main.py --batch "Batch B"    # by name
python main.py --batch 2            # by id
python main.py --batch "Batch B" --trigger "Nightly"
```

Output prints status, LOBs processed, rows and run id; exit code 0 only when every selected batch succeeded.

---

## 4. Business workflows

### 4.1 Create a batch (Page 1)

- **Source:** "ODS raw inputs (current)" (snapshot of live ODS) or any existing batch (snapshot of that batch, *including* its assumption edits — not the live ODS).
- Validations: unique name (case-insensitive), non-empty source with LOB/NB/pattern rows.
- The snapshot copy and the batch record are created, then the engine runs immediately. If copy or run fails before creation completes, the half-created batch is removed.
- On success the batch is `READY`; if no LOB could be calculated it remains `FAILED` with the engine message available on the run log.

### 4.2 Update Batch B assumptions (Page 2)

- The editor shows Batch B's snapshot rows for the current sidebar filters: `bp_code`, `UY`, `UQ`, `EPI` (USD 000), `LR (%)`, `AcqR (%)` (percent inputs, converted to decimals on save).
- Only `EPI`, `LR (%)` and `AcqR (%)` are editable; rows are fixed (`bp_code`, `UY`, `UQ` are disabled).
- "Save & recalculate Batch B" is enabled only when values changed. On save:
  1. `services.update_batch_assumptions` validates numeric values, finite values, bounds and that every key exists in the batch snapshot.
  2. Upserts `dwd_batch_nb` for Batch B only.
  3. Recalculates Batch B immediately and writes a `BATCH_CALC` run-log row with trigger `Business Plan`.
  4. Flashes a success **or** warning message; if the inputs are saved but the engine can no longer calculate any LOB (for example a broken assumption grid), the flash says so and Batch B shows `FAILED`.
- "Discard edits" resets the editor from the database.
- The ODS tables are never modified by this page.

### 4.3 Delete a batch (Page 1)

- Requires selecting a batch and ticking the confirmation checkbox.
- Deletes `dwd_batch`; snapshots and results cascade; run-log rows remain (they store `batch_id`/`batch_name` snapshots).
- The batch selectors on Pages 2/4/5 validate their stored selection and fall back to defaults if a batch disappears.

### 4.4 Run calculation (Page 3)

- Scope: all batches or one batch. Calls `main.run_batch_calculation` for the scope with trigger `Data Management`; results and run log update; batches keep their snapshots.

### 4.5 ODS upload (Page 3)

- The upload is parsed and validated completely in memory (`excel_io.parse_upload`). Preview tabs show the parsed rows.
- **Nothing is written unless there are zero errors.** "Load into ODS" additionally requires a confirmation checkbox.
- Loading replaces `ods_lob`, `ods_data_nb`, `ods_pattern` transactionally and writes an `ODS_LOAD` run-log row (success or failure).
- Existing batches are untouched (they hold snapshots). The success message tells the user to create a batch from ODS to use the new inputs.

---

## 5. Upload format and validation rules

Workbook: `.xlsx` with three data sheets named exactly `ods_lob`, `ods_data_nb`, `ods_pattern` (an `Instructions` sheet is ignored). Headers in row 1 (leading blank rows up to 10 are tolerated); data starts on row 2. An `id` column is ignored; unknown extra columns produce a warning and are ignored. Maximum 20,000 data rows per sheet.

| Sheet | Required columns | Rules |
|---|---|---|
| `ods_lob` | `bp_code`, `region`, `lob`, `type`, `nature` | At least one row; all fields required; `bp_code` trimmed and upper-cased, unique. |
| `ods_data_nb` | `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type`, `UY`, `UQ`, `in_value` | `valuation_quarter` format `YYYYQn`; `valuation_round` integer ≥ 1; `bp_code` must exist in `ods_lob`; `assumption_type` ∈ {EPI, LR, AcqR} (case-insensitive, canonicalised); `UY` 1990–2100; `UQ` 1–4; `in_value` numeric with EPI ≥ 0, 0 ≤ LR ≤ 2, 0 ≤ AcqR ≤ 1; duplicate keys rejected; at least one row; every `(bp_code, UY, UQ)` must have exactly one EPI, LR and AcqR. |
| `ods_pattern` | `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type`, `ri_basis`, `DQ`, `in_value` | `bp_code` in `ods_lob`; `assumption_type` ∈ {Written Pattern, Earned Pattern, Payment Pattern}; `ri_basis` required (upper-cased); `DQ` integer 1–200; `in_value` ≥ 0; duplicate keys rejected; Earned Pattern must use `ri_basis = ALL`; at least one row. |
| Cross-sheet | — | A single upload must use one `valuation_quarter` / `valuation_round` across all rows of `ods_data_nb` and `ods_pattern` (demo scope: one valuation basis at a time). Every `bp_code` with new-business rows must have an Earned Pattern (`ri_basis = ALL`) summing to 1.0 within `1e-4`. |

Errors are reported with sheet name and Excel row number (first 25 errors plus a count of any more). Warnings (ignored extra columns) do not block loading.

Two download buttons on Page 3:

- **Download blank template** — formatted headers + `Instructions` sheet.
- **Download current ODS data** — the current ODS rows in the same format (edit and re-upload).

---

## 6. Front end

### 6.1 Shell and global behaviour

- `app.py`: `st.set_page_config(layout="wide")`, CSS injection, cached bootstrap, sidebar render, flash display, page dispatch, friendly error panel (DB password redacted).
- **Sidebar navigation:** Batch Administration, Business Plan, Data Management, Underwriting Year, Financial Year.
- **Sidebar global filters:** multi-select **Region**, **LOB**, **TYPE**, **NATURE**. Empty selection = All. Options come from `ads_lob_dimension` (the union of batch snapshots). Filters apply to Pages 2, 4 and 5; Pages 1 and 3 are unaffected.
- **Batch selectors (Batch A (old) / Batch B (new))** appear **only on Pages 2, 4 and 5, at the top of the page** — never in the sidebar. Defaults are batches named `Batch A` and `Batch B`, otherwise the first/second batch. If both selectors point to the same batch, a caption says all deltas are zero. A warning is shown if a selected batch's status is not `READY`.
- Reads are cached with `st.cache_data` for 30 s; every write calls `st.cache_data.clear()`.
- Flash messages are time-windowed (8 s) so they survive the immediate follow-up rerun that `st.data_editor` can trigger after a save.
- Formatting: money 1 decimal with thousands separators; ratios as percentages; delta for ratio rows in percentage points (`pp`); missing values `—`. Delta cells use neutral colours (blue for positive, orange for negative, grey for zero).
- Batch comparison tables use the column order **Batch A**, **Batch B**, **Delta (B−A)** where `Delta = Batch B − Batch A`.

### 6.2 Page 1 — Batch Administration

- KPI tiles: Batches; Ready with results; Assumption rows stored; Latest calculation date.
- **Create a batch** form: batch name (required, unique, ≤ 100 chars), description (optional), "Copy inputs from" (default: first existing batch; also `ODS raw inputs (current)`). Submit creates the snapshot, calculates and flashes the result.
- **Delete a batch**: select batch, status/counts caption, explicit confirmation checkbox, delete button. Run log retained.
- **Current batches** table: Batch, Description, Status, Source, Total EPI, UY Profit, FY Profit, Last run, Run status (amounts USD 000).

### 6.3 Page 2 — Business Plan

1. Top-of-page Batch A (old) / Batch B (new) selectors.
2. **Update Batch B assumptions**: editable grid (`bp_code`, `UY`, `UQ`, `EPI`, `LR (%)`, `AcqR (%)`) filtered by sidebar filters; "Save & recalculate Batch B" + "Discard edits"; saving updates Batch B's snapshot and recalculates Batch B.
3. **Assumption comparison — Batch A vs Batch B**:
   - KPI tiles for Batch B: Total EPI, EPI-weighted LR, EPI-weighted AcqR, each with delta vs Batch A (grey `0.0` / `0.0 pp` with no arrow when unchanged; zero delta text is explicit so tiles stay aligned).
   - Comparison table: rows indexed by `UY` and `UQ`; column groups `EPI`, `LR`, `AcqR`; each group ordered Batch A, Batch B, Delta (B−A). EPI in USD 000; LR/AcqR in %, delta in pp. Where sidebar filters span multiple LOBs, EPI is summed and LR/AcqR are EPI-weighted at each UY/UQ.

### 6.4 Page 3 — Data Management

1. KPI tiles: ODS LOB master rows, ODS NB assumption rows, ODS pattern rows, Batches ready.
2. **1 · Download template**: blank template and current ODS export.
3. **2 · Upload inputs**: `.xlsx` uploader → validation errors or pass message → preview tabs (`ods_lob`, `ods_data_nb`, `ods_pattern`, first 200 rows) → confirmation checkbox → "Load into ODS". Uploader resets after a successful load.
4. **3 · Run calculation**: scope (All batches or a specific batch) and run button; flashes a per-batch summary.
5. **4 · Run log**: most recent 100 runs newest first — Run, Time, Type, Batch, Trigger, Status, LOBs calc/skip, Rows UY/FY, Duration (ms), Message. ODS load rows show "ODS inputs" in Batch.

### 6.5 Page 4 — Underwriting Year

1. Top-of-page Batch A / Batch B selectors.
2. **UY-basis results** in tabs per selected batch (tab labels are batch names; if both selectors point to the same batch, tabs get `· Batch A` / `· Batch B` suffixes):
   - KPI tiles: EPI, EAC (UAC), UL, UY Profit, UY Profit Margin.
   - Annual table indexed by **UY**: `UY`, `EPI`, `EAC`, `UL`, `UY Profit`, `UY Profit Margin`, plus a bold Total row.
   - Expander **Quarterly grid — UQ rows, UY across columns (UY column index)**: measure selector (EPI / EAC / UL / UY Profit); grid rows `Q1–Q4` + Total, columns are underwriting years + Total.
3. **Batch comparison — selected underwriting year**: UY selector; table rows `EPI`, `EAC`, `UL`, `UY Profit`, `UY Profit Margin`; columns Batch A, Batch B, Delta (B−A).

### 6.6 Page 5 — Financial Year

1. Top-of-page Batch A / Batch B selectors.
2. **FY-basis results** in tabs per selected batch:
   - KPI tiles: GEP, GEC, GIL, FY Profit, FY Profit Margin.
   - Table with measures as rows (`GEP`, `GEC`, `GIL`, `FY Profit`, `FY Profit Margin`) and **financial years across columns (FY column index)** 2027…2032 plus Total.
   - Expander **Quarterly FY detail**: calendar-quarter rows with FY Quarter, GEP, GEC, GIL, FY Profit.
3. **Batch comparison — selected financial year**: FY selector; rows `GEP`, `GEC`, `GIL`, `FY Profit`, `FY Profit Margin`; columns Batch A, Batch B, Delta (B−A).
4. **Source of FY profit by underwriting year**:
   - Subtitle explains each UY/UQ cohort earns into the selected FY via the Earned Pattern.
   - **UY filter** multi-select (source underwriting years; empty = all; affects only this section; state is sanitised when the selected FY changes).
   - Compact table rows = originating UY (+ Total); column groups `GEP`, `FY Profit` × Batch A, Batch B, Delta (B−A).
   - Expander **Full breakdown by UY** adds `GEC` and `GIL`.
   - The source table uses `ads_fy_by_source` (aggregated from `dwd_fy_result` by originating `UY` and `fy_year`); its UY totals reconcile to the UY-basis results.

---

## 7. Configuration and operation

### 7.1 Environment

`.env` (git-ignored; never committed):

```
DB_HOST=...
DB_PORT=3306
DB_USER=...
DB_PASSWORD=...
DB_NAME=demo_youtube
```

`.env.example` documents the keys. Missing keys raise a clear configuration error; database error messages redact the password.

### 7.2 Commands

```
streamlit run app.py        # launch the front end
python main.py              # recalculate all batches (CLI)
python main.py --batch 2    # recalculate one batch
pytest -q                   # pure unit tests (engine + Excel validation)
```

The schema is created/updated automatically on first app start (`db.ensure_database`). On a populated ODS database the first start seeds Batch A and Batch B once.

### 7.3 Tuning points (`config.py`)

- Model conventions (USD 000 label, assumption bounds, `ALL` pattern basis, quarter count, validation tolerances, UY range, max upload rows).
- Labels (`Batch A`, `Batch B`, comparison labels), default batch names, run-log vocabulary, page definitions.
- Cache TTL (`CACHE_TTL_SECONDS = 30`).

---

## 8. Design decisions, assumptions and limitations

1. **Batches own their inputs.** A batch is an immutable-except-for-assumptions snapshot. Assumption edits on Page 2 mutate only Batch B's snapshot; ODS stays the raw source of truth. Copying from a batch copies its edited snapshot, not ODS.
2. **Seeding.** Batch A and Batch B are auto-created once when the database is first initialised and ODS is populated (`dwd_meta.seeded`). If ODS is empty at first start, seeding is skipped and the user uploads inputs and creates batches manually.
3. **Only ABAA has new-business data** in the demo ODS, so the engine processes 1 of 16 LOBs and skips 15 with a clear run-log message. LOBs without data produce no rows and therefore appear empty under filters like LOB = Casualty.
4. **EAC = UAC.** The brief's UAC (formula list) and EAC (Page 4 list) are the same measure (`EPI × AcqR`); both labels are shown as `EAC (UAC)` on Page 4 and `UAC/EAC` is exposed in the ADS view.
5. **Full run-off.** FY results run to the end of the non-zero Earned Pattern (2032Q4 for the demo) rather than truncating at 2031Q4 as in the reference template, so that FY and UY totals reconcile.
6. **Earned Pattern convention.** `DQ = 1` is the cohort's own quarter. Only `ri_basis = ALL` is supported for the Earned Pattern. The pattern must sum to 1.0, otherwise the LOB is not calculable and the engine reports why.
7. **One valuation basis per upload.** Upload validation requires a single `valuation_quarter` / `valuation_round` across `ods_data_nb` and `ods_pattern`. Batch snapshots do not key by valuation quarter (demo simplification).
8. **Multi-LOB aggregation.** The engine calculates per LOB; when the sidebar filters span LOBs with data, Page 2's comparison aggregates EPI by sum and LR/AcqR by EPI-weighted average at each UY/UQ; results pages sum measures.
9. **Editor scope.** Page 2 edits existing cohort rows only (no adding/removing cohorts in the UI). A saved edit always triggers a recalculation of Batch B. If a bad edit makes the batch incalculable, the inputs are kept, the batch is marked `FAILED`, and the message is flashed and logged.
10. **No stale results.** A batch's previous results are cleared before each run, so a failed run leaves no results rather than old numbers.
11. **Run-log retention.** Log rows store `batch_id` and `batch_name` without a foreign key so history survives batch deletion.
12. **Single currency and unit.** Everything is USD 000; no FX or unit conversion.
13. **Scope exclusions.** No written premium / UPR / DAC / paid claims / reserves roll-forward / retro / ULAE / discounting / risk margin. Written and Payment patterns are validated and stored for future use but are not consumed by the engine.
14. **UI guard:** `st.data_editor` is kept mounted after save so a saved grid stays in sync with the recalculated snapshot; flash messages are shown for 8 seconds across immediate follow-up reruns.

---

## 9. Verification

- `tests/test_engine.py`: UY formulas and totals; FY spread timing (including spill into the next calendar year); calendar-quarter arithmetic; pattern-sum, incomplete-grid, missing-pattern and bounds validation; LOB loop and skip behaviour.
- `tests/test_excel_io.py`: template sheets/headers; blank-template rejection; valid workbook round trip; pattern sum, incomplete grid, unknown LOB/type, bounds and single-valuation-basis validation; non-workbook rejection.
- Manual/automated browser checks performed during the build: all five pages render without console errors; sidebar filters narrow results (including the empty-result case); Batch B edits save and recalculate; repeat edits and saves work; batch creation and ODS upload flows flash results; validation errors block loading; ADS views and run log show expected rows. The demo database was reset afterwards so it starts clean with Batch A and Batch B identical.
