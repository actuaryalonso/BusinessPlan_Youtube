# Technical Design — Reinsurance Business Plan Model

## 1. Purpose and scope

A demo reinsurer business-plan model with three tiers:

| Tier | Technology | Role |
|---|---|---|
| Database | MySQL (`demo_youtube`) | ODS inputs, DWD results, ADS views |
| Calculation engine | Python | Calculates UY and FY results per LOB and batch |
| Front end | Streamlit | Batch administration, assumption updates, uploads, reporting |

Batches are compared as **Batch A (old)** and **Batch B (new)** on the Business Plan, Underwriting Year and Financial Year pages.

Out of scope (per requirements): retro recoveries, ULAE, discounting, risk margin, written premium, claim payments and the Written / Payment patterns. The Written and Payment patterns may remain in `ods_pattern`; the engine ignores them.

---

## 2. Architecture

```
   ODS (MySQL inputs)                Python engine                 DWD (MySQL outputs)
 ┌──────────────────────┐         ┌────────────────────┐        ┌──────────────────────┐
 │ ods_batch            │         │ lob.py  (LOB class)│        │ dwd_uy_result        │
 │ ods_lob              │ ──────► │   UY basis         │ ─────► │ dwd_fy_result        │
 │ ods_data_nb          │         │   FY basis         │        │ dwd_run_log          │
 │ ods_pattern          │         │ main.py (per LOB,  │        └──────────┬───────────┘
 └──────────▲───────────┘         │  per batch, log)   │                   │
            │                     └────────────────────┘                   ▼
            │                                              ADS views (MySQL, read by UI)
            │                                             ┌──────────────────────────┐
            │                                             │ ads_lob_dim              │
            │                                             │ ads_batch_summary        │
            │                                             │ ads_uy_result            │
            │                                             │ ads_fy_summary           │
            │                                             │ ads_fy_result            │
            │                                             └────────────┬─────────────┘
            │                                                          │
            │                     ┌────────────────────┐               │
            └─────────────────────│ Streamlit (app.py) │◄──────────────┘
              ODS edits / uploads │ 5 pages + sidebar  │
                                  └────────────────────┘
```

- **ODS (`ods_`)** — raw inputs and batch master. Existing tables (`ods_lob`, `ods_data_nb`, `ods_pattern`) are used as-is; `ods_batch` is added to give each `(valuation_quarter, valuation_round)` pair a surrogate `batch_id`.
- **Engine** — pure Python calculations (`lob.py`) orchestrated by `main.py`. It reads ODS, writes DWD and logs every run in `dwd_run_log`.
- **DWD (`dwd_`)** — persisted outputs at calculation grain: UY results at `(UY, UQ)`, FY results at `(UY, UQ, DQ)`, plus the run log.
- **ADS (`ads_`)** — SQL views that aggregate DWD to the grains the front end needs, join LOB attributes for the sidebar filters and derive batch status.
- **Streamlit** — reads analytics from ADS views, edits ODS on the Business Plan page, and uploads inputs through the Data Management page. All writes go through `services.py`.

---

## 3. Repository layout

| File | Responsibility |
|---|---|
| `config.py` | Loads `.env`; constants (assumption types, pattern names, quarter validation, helpers) |
| `db.py` | SQLAlchemy engine (PyMySQL), `read_sql`, idempotent `init_schema()` from `sql/schema.sql` |
| `sql/schema.sql` | DDL: `ods_batch`, DWD tables, ODS auto-increment migration, batch seeding, ADS views |
| `lob.py` | `LOB` class and `LOBResult`: input validation, `calc_uy_basis()`, `calc_fy_basis()`, `run()` |
| `main.py` | Engine entry point: fetches batch inputs, loops over each LOB, writes DWD, logs runs; CLI |
| `services.py` | Data-access/service layer for batch admin, assumptions, uploads, ADS reads and aggregations |
| `excel_io.py` | Builds the Excel template; validates uploaded workbooks into a `ParsedUpload` |
| `ui_common.py` | Page header/CSS, sidebar filters, batch selectors, flash messages, formatting helpers |
| `ui_tables.py` | Money/rate/percentage-point formatting, styled and MultiIndex table renderers |
| `app.py` | Streamlit shell: `st.navigation` for the five pages and global sidebar filters |
| `page_batch_admin.py` | Page 1 — Batch Administration |
| `page_business_plan.py` | Page 2 — Business Plan |
| `page_data_management.py` | Page 3 — Data Management |
| `page_underwriting_year.py` | Page 4 — Underwriting Year |
| `page_financial_year.py` | Page 5 — Financial Year |
| `.streamlit/config.toml` | Theme and server settings |
| `.env` / `.env.example` | MySQL credentials (`.env` is git-ignored) |
| `requirements.txt` | Python dependencies |

---

## 4. Configuration and database

`.env` holds `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`. `config.db_settings()` raises a clear error if any key is missing; the password is never logged or returned by the UI. `.gitignore` excludes `.env` and `.streamlit/secrets.toml`.

Schema application is idempotent (`python main.py --init-db`, `python db.py`, or automatically once per Streamlit process via `db.init_schema()`):

1. `CREATE TABLE IF NOT EXISTS` for `ods_batch`, `dwd_uy_result`, `dwd_fy_result`, `dwd_run_log`.
2. `ALTER TABLE ... MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT` on the three existing ODS tables (safe to repeat; the original tables had plain `INT` primary keys).
3. `INSERT IGNORE` into `ods_batch` from distinct `(valuation_quarter, valuation_round)` pairs in `ods_data_nb` / `ods_pattern`, seeding the existing batch `2026Q4 R1`.
4. `CREATE OR REPLACE VIEW` for the five ADS views.

### 4.1 ODS tables

| Table | Grain / key | Columns | Notes |
|---|---|---|---|
| `ods_lob` | one row per `bp_code` | `id`, `bp_code`, `region`, `lob`, `type`, `nature` | Global LOB master (16 rows); shared across batches; not deleted when a batch is deleted |
| `ods_batch` | one row per batch | `batch_id` PK, `valuation_quarter` (`YYYYQn`), `valuation_round` (int ≥ 1), `batch_name` generated as `"<quarter> R<round>"`, `source_batch_id`, `created_at`, `modified_at` | Unique `(valuation_quarter, valuation_round)`; self-FK `source_batch_id ON DELETE SET NULL` |
| `ods_data_nb` | `(batch, bp_code, assumption_type, UY, UQ)` | `id`, `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type` (`EPI`/`LR`/`AcqR`), `UY`, `UQ` (1–4), `in_value` | Assumptions at underwriting-year × underwriting-quarter grain |
| `ods_pattern` | `(batch, bp_code, assumption_type, ri_basis, DQ)` | `id`, `valuation_quarter`, `valuation_round`, `bp_code`, `assumption_type`, `ri_basis`, `DQ`, `in_value` | Engine reads only `assumption_type = 'Earned Pattern'`; existing file also has Written / Payment rows |

The existing ODS rows are keyed by `(valuation_quarter, valuation_round)` rather than `batch_id`; `ods_batch` is the batch registry and provides `batch_id` to DWD. Application code enforces uniqueness of ODS keys on all writes; existing ODS tables were not given new unique indexes.

### 4.2 DWD tables

| Table | Grain / unique key | Columns |
|---|---|---|
| `dwd_uy_result` | `(batch_id, bp_code, UY, UQ)` | `epi`, `lr`, `acq_r`, `ul`, `uac`, `uy_profit`, `created_at` |
| `dwd_fy_result` | `(batch_id, bp_code, UY, UQ, DQ)` | `fy`, `epi`, `lr`, `acq_r`, `earned_pattern`, `gep`, `gil`, `gec`, `fy_profit`, `created_at` |
| `dwd_run_log` | `run_id` PK | `batch_id` (nullable, no FK), `batch_name`, `run_type` (`CALC`), `status` (`RUNNING`/`SUCCESS`/`FAILED`), `started_at`, `finished_at`, `lobs_processed`, `rows_written`, `message` |

`dwd_uy_result` and `dwd_fy_result` have `FOREIGN KEY (batch_id) REFERENCES ods_batch(batch_id) ON DELETE CASCADE`. `dwd_run_log` deliberately has no FK so run history survives batch deletion.

### 4.3 ADS views

| View | Grain | Contents / purpose |
|---|---|---|
| `ads_lob_dim` | one row per `bp_code` | `bp_code, region, lob, type, nature`; used for sidebar filter options and joins |
| `ads_batch_summary` | one row per batch | `batch_id, batch_name, valuation_quarter, valuation_round, source_batch_id, source_batch_name, created_at, modified_at, data_rows, pattern_rows, last_run_at, calc_status` |
| `ads_uy_result` | `(batch, bp_code, UY)` | `epi, eac, ul, uy_profit` summed over UQ; `lr = SUM(ul)/SUM(epi)`, `acq_r = SUM(eac)/SUM(epi)` (EPI-weighted, NULL when EPI = 0); LOB dims for filters |
| `ads_fy_summary` | `(batch, bp_code, FY)` | `gep, gec, gil, fy_profit` summed over source UY/UQ/DQ; LOB dims |
| `ads_fy_result` | `(batch, bp_code, UY, FY)` | `gep, gec, gil, fy_profit` by source underwriting year; used for the Page 5 UY filter and source-of-profit table |

`calc_status` derivation in `ads_batch_summary`:

```sql
CASE
  WHEN last_success.finished_at IS NULL THEN 'Not calculated'
  WHEN last_success.finished_at >= b.modified_at THEN 'Calculated'
  ELSE 'Pending calculation'
END
```

`last_success` is the latest `dwd_run_log` row with `status = 'SUCCESS'` for the batch. All timestamps (`modified_at`, run times) use the database clock (`NOW(3)`), so the comparison is consistent. `ods_batch.modified_at` is bumped on create, copy, upload, and assumption save; any subsequent successful calculation marks the batch `Calculated`.

**EAC naming.** The formula section calls the acquisition-cost component `UAC = EPI × AcqR`; Page 4 names it `EAC`. The engine and DWD store it as `uac`; `ads_uy_result` exposes it as `eac` and the UI labels it **EAC** with a caption noting it is also referred to as UAC.

---

## 5. Calculations

### 5.1 Underwriting-year (UY) basis

Calculated per LOB at `(UY, UQ)` grain in `LOB.calc_uy_basis()`:

```
0. EPI       = input in_value for assumption_type = 'EPI'
1. UL        = EPI × LR
2. UAC (EAC) = EPI × AcqR
3. UY Profit = EPI − UL − UAC
```

Stored in `dwd_uy_result`. `ads_uy_result` aggregates over UQ per UY for reporting; because LR and AcqR can vary by UQ (e.g. ABAA 2027 has LR 0.5/0.6/0.5/0.6), displayed LR and AcqR are EPI-weighted: `SUM(UL)/SUM(EPI)` and `SUM(EAC)/SUM(EPI)`. UY EPI, EAC, UL and UY Profit are simple sums.

### 5.2 Financial-year (FY) basis

Calculated per LOB at `(UY, UQ, DQ)` grain in `LOB.calc_fy_basis()`:

```
FY          = UY + floor((UQ − 1 + DQ − 1) / 4)
1. GEP      = EPI × EarnedPattern[DQ]
2. GIL      = GEP × LR
3. GEC      = GEP × AcqR
4. FY Profit= GEP − GIL − GEC
```

Key modeling assumptions:

- **Earned Pattern DQ 1 is the underwriting quarter itself.** A UQ is 1–4 within the UY, so the 0-based calendar-quarter offset of development quarter DQ from the start of the UY is `(UQ − 1) + (DQ − 1)`, and dividing by 4 gives the FY offset.
- The Earned Pattern is defined per `bp_code` (no UY dimension in `ods_pattern`). It is applied to every UQ's EPI for that LOB.
- **Zero-weight DQs are not written to DWD**, so FY columns stop at the last year with non-zero earnings (for ABAA: 2027–2032 with DQ 1–5 non-zero).
- Each FY row uses the LR and AcqR of its source UQ, so `ads_fy_summary` totals are consistent sums.

### 5.3 Worked example — existing batch `2026Q4 R1`, LOB `ABAA`

Inputs: EPI by UY×UQ (2027: 100/200/150/250; 2028–2031: 100 each quarter); LR 0.5/0.6/0.5/0.6 in 2027 and 0.6 elsewhere; AcqR 0.2; Earned Pattern DQ 1–5 = 0.3/0.2/0.2/0.2/0.1.

| UY | EPI | EAC | UL | UY Profit |
|---|---:|---:|---:|---:|
| 2027 | 700.00 | 140.00 | 395.00 | 165.00 |
| 2028–2031 | 400.00 each | 80.00 each | 240.00 each | 80.00 each |

| FY | GEP | GEC | GIL | FY Profit |
|---|---:|---:|---:|---:|
| 2027 | 380.00 | 76.00 | 211.50 | 92.50 |
| 2028 | 560.00 | 112.00 | 327.50 | 120.50 |
| 2029–2031 | 400.00 each | 80.00 each | 240.00 each | 80.00 each |
| 2032 | 160.00 | 32.00 | 96.00 | 32.00 |

Totals reconcile: `SUM(FY GEP) = 2,300 = SUM(EPI)` and `SUM(FY Profit) = 485 = SUM(UY Profit)`.

### 5.4 LOB class and engine orchestration

`lob.py` — `LOB(bp_code, data_nb, earned_pattern, region, lob, type, nature)`:

- `_build_assumptions()` pivots long `ods_data_nb` rows to `(uy, uq)` rows with `epi`, `lr`, `acq_r`. It validates: numeric / finite / whole-number UY & UQ, UQ ∈ 1–4, known assumption types, no duplicates, all three assumptions per `(UY, UQ)`, non-negative values.
- `_build_earned_pattern()` validates DQ (whole number ≥ 1, non-negative weight, no duplicate DQ, at least one non-zero weight) and adds a warning if the weights do not sum to 1.0 (allowed, reported in the run log).
- Explicit calculation-step methods: `_calc_ultimate_loss`, `_calc_ultimate_acquisition_cost`, `_calc_uy_profit`, `_calc_gross_earned_premium`, `_calc_gross_incurred_loss`, `_calc_gross_earned_commission`, `_calc_fy_profit`.
- `calc_uy_basis()`, `calc_fy_basis()`, and `run() -> LOBResult(bp_code, uy, fy, warnings)`.

`main.py` — `run_batch(batch_id)`:

1. Look up `ods_batch` (`batch_id` must exist; unknown id raises `ValueError`).
2. Insert a `RUNNING` row in `dwd_run_log` (started_at = `NOW(3)`); keep the `run_id`.
3. Read `ods_data_nb`, Earned Pattern rows from `ods_pattern`, and `ads_lob_dim` for the batch's `(valuation_quarter, valuation_round)`.
4. Validate non-empty inputs; group by `bp_code`; raise if a `bp_code` is missing from `ods_lob`.
5. **Loop over each LOB**: construct `LOB`, call `run()`, collect its UY and FY DataFrames and warnings. Warnings and LOB codes are included in the run message.
6. In one transaction: delete existing `dwd_uy_result` / `dwd_fy_result` for the batch, bulk-insert the new rows, update the log row to `SUCCESS` with counts and message.
7. On any exception: DWD changes are rolled back, the log row is set to `FAILED` with a truncated error message, old DWD rows remain (now stale), and a `FAILED` `RunResult` is returned rather than raised. `run_all_batches()` calls `run_batch()` for every batch chronologically. `services.run_calculation()` wraps these for the UI.

CLI: `python main.py` (all batches), `python main.py --batch-id N`, `python main.py --init-db` (schema only unless combined with `--all`/`--batch-id`).

---

## 6. Batch lifecycle and state changes

| Action | Where | ODS effect | DWD effect | Batch status after |
|---|---|---|---|---|
| Create from existing | Page 1 → `services.create_batch_copy()` | Inserts `ods_batch` (source link, timestamps); copies all `ods_data_nb` and `ods_pattern` rows from source to new quarter/round | Immediately runs engine for new batch | `Calculated` on success; `Not calculated`/`Pending` if run fails |
| Delete batch | Page 1 → `services.delete_batch()` (requires checkbox confirmation) | Deletes `ods_data_nb` & `ods_pattern` rows for the batch's quarter/round and the `ods_batch` row; LOB master untouched; derived batches' `source_batch_id` set NULL | Deletes batch's DWD rows; logs kept | Batch gone |
| Save Batch B assumptions | Page 2 → `services.update_batch_assumptions()` | Replaces all `ods_data_nb` rows for the `bp_code`s in the edited table (all 3 types), bumps `modified_at` | Immediately runs engine for Batch B | `Calculated` on success |
| Upload workbook | Page 3 → `services.upload_inputs()` | Upserts LOB rows present in file; creates or touches batch; replaces all `ods_data_nb` rows and Earned Pattern rows for the target batch | None (old results remain but become stale) | `Pending calculation` (or `Not calculated` for a new batch) |
| Run calculation | Page 3 → `services.run_calculation()` | None | Overwrites DWD results for selected batch or all batches; writes run log | `Calculated` on success |

Uploading writes in a single transaction: if any insert fails, nothing is written. Batch copy commits ODS then runs the engine in a separate step (a failed calculation leaves the copied batch with its inputs and a pending status).

`upload_inputs()` replaces only rows where `assumption_type` is Earned Pattern in `ods_pattern`; Written/Payment rows already stored for an existing batch are preserved (and ignored). For a new batch only uploaded Earned Pattern rows exist.

---

## 7. Front end

### 7.1 Shell and global elements

- `app.py` sets a wide page config, calls `db.init_schema()` once per process (`st.cache_resource`), registers the five pages with `st.navigation` (sidebar, in order 1–5), renders the sidebar filters, then runs the current page. Database connection/init errors show a friendly message.
- **Sidebar filters**: multi-select `Region`, `LOB`, `TYPE`, `NATURE` populated from `ads_lob_dim`; empty selection = All; active selections are summarised in the sidebar. `st.session_state["filters"]` passes them to the pages; they apply to the assumption editor and all results/comparisons on Pages 2, 4 and 5 via `services.filter_by_dims()`.
- **Batch selection**: `ui_common.select_batches()` renders `Batch A (old)` and `Batch B (new)` side by side at the top of Pages 2, 4 and 5 only (never in the sidebar). Defaults: Batch B = latest batch, Batch A = second latest (or the same batch if only one exists). Each page uses its own widget-key prefix (`bp_`, `uy_`, `fy_`) because Streamlit scopes widget state by page; sharing keys across pages would reset the selection when navigating. Batch selectors refresh if a selected batch is deleted. A warning is shown when either selected batch is not `Calculated`.
- **Persistence pattern**: Streamlit's widget-state rules are respected by applying queued resets (`_next_create_source`, `_reset_batch_selectors`, …) at the top of Page 1 before widgets are instantiated, and by keying the Page 2 data editor with a hash of batch id, `modified_at` and active filters so it reloads after saves, uploads or filter changes.
- **Formatting**: money `{:,.2f}`; rates as percentages (`56.43%`); rate deltas in percentage points with sign (`+1.79 pp`); years without thousands separators; timestamps `YYYY-MM-DD HH:MM:SS`; missing values as `—`.

### 7.2 Page 1 — Batch Administration

1. **Create a batch**: choose a source batch, valuation quarter (`YYYYQn`, default next quarter after the latest batch) and valuation round (≥ 1). A live preview shows the new batch name (`2027Q1 R1`) and blocks duplicates. On success the copied inputs are calculated immediately; the source selector advances to the new batch.
2. **Delete a batch**: choose a batch, tick the per-batch confirmation checkbox, click Delete.
3. **Existing batches table**: from `ads_batch_summary`, newest first: batch, quarter, round, status, source batch, data rows, earned-pattern rows, inputs modified, last calculated.

### 7.3 Page 2 — Business Plan

1. Batch A / Batch B selectors at the top.
2. **Assumption update for Batch B**: editable table (`st.data_editor`) of the Batch B inputs that pass the sidebar filters: `BP Code`, `UY`, `UQ` (read-only) and `EPI`, `LR`, `AcqR` (editable; non-negative filters; fixed height with vertical scroll). Caption notes that LR/AcqR are decimals. On **Save assumptions & recalculate Batch B**:
   - validates numeric/non-negative values and detects changed cells;
   - if nothing changed, shows an informational message;
   - otherwise calls `services.update_batch_assumptions()`, which replaces the `ods_data_nb` rows for the shown `bp_code`s, bumps `modified_at`, and recalculates Batch B; the page reruns with a flash message and a fresh editor grid.
   - LOBs hidden by the sidebar filters are not modified.
3. **Assumption comparison — Batch A vs Batch B**: rows indexed by `UY` (underwriting year); columns grouped per metric in the order `Batch A`, `Batch B`, `Delta (B−A)` for each of `EPI`, `LR`, `AcqR`. EPI is summed; LR/AcqR are EPI-weighted across the selected LOBs and UQs. Rate deltas are shown in `pp`. Data source: `ads_uy_result` for both batches.

### 7.4 Page 3 — Data Management

1. **Download template**: choose blank (data sheets headers only) or prefilled from an existing batch; downloads `business_plan_input_template.xlsx`.
2. **Upload inputs**: `.xlsx` upload is validated client-side (in the app process) and previewed: target batch, LOB codes, UY range, row counts, pattern sum and warnings, plus expandable data previews. If valid, an **Upload inputs for <batch>** button writes to ODS; the uploader resets afterwards and the batch is preselected in the calculation selector. Validation errors are shown in full and nothing is written.
3. **Run calculation**: select a batch or **All batches** (defaults to the first pending batch, else the latest) and click **Run calculation**. Results (success/failure, row counts, messages) are shown as a flash message using the run log.
4. **Run log**: latest 50 rows from `dwd_run_log`: run id, batch, type, status, start, finish, duration, LOBs processed, rows written, message.

### 7.5 Page 4 — Underwriting Year

1. Batch A / Batch B selectors at the top.
2. **UY-basis results — Batch B**: rows = `EPI`, `EAC`, `UL`, `UY Profit`; **columns = underwriting years** (column index is UY), from `ads_uy_result` aggregated to Batch B.
3. **Batch comparison for a selected UY**: UY selector (union of UYs available in either batch under the filters); table rows = the four metrics, columns = `Batch A`, `Batch B`, `Delta (B−A)`. If a batch has no result for the chosen UY, its value is treated as zero and a note says so.

### 7.6 Page 5 — Financial Year

1. Batch A / Batch B selectors at the top.
2. **FY-basis results — Batch B**: rows = `GEP`, `GEC`, `GIL`, `FY Profit`; **columns = financial years** (column index is FY), from `ads_fy_summary` aggregated to Batch B.
3. **Batch comparison for a selected FY**:
   - `Financial Year` selector (union of FYs in either batch under the filters).
   - `UY filter` multi-select of source underwriting years contributing to the selected FY (options depend on the selected FY; empty = All UYs). The selection restricts the FY comparison and the source table below.
   - Comparison table: rows = the four metrics; columns = `Batch A`, `Batch B`, `Delta (B−A)`, computed from `ads_fy_result` for the selected FY and UY filter so the UY filter applies consistently.
   - **Source of FY profit by UY**: rows = source UY; MultiIndex columns = `GEP`, `GEC`, `GIL`, `FY Profit`, each with sub-columns `A`, `B`, `Δ` (Δ = B − A). Shows which underwriting years drive the selected financial year's profit and how Batch A and Batch B differ.

---

## 8. Excel template and upload validation

`excel_io.build_template(batch_id=None)` creates a workbook with four sheets:

| Sheet | Columns | Prefilled? |
|---|---|---|
| `Instructions` | Topic, Guidance | Always (workflow, batch identity, rules) |
| `ods_lob` | `bp_code, region, lob, type, nature` | All current LOBs from `ads_lob_dim` |
| `ods_data_nb` | `valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value` | Batch's rows if a batch is chosen; otherwise headers only |
| `ods_pattern` | `valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ, in_value` | Batch's Earned Pattern rows only if chosen; otherwise headers only |

`excel_io.parse_upload(bytes)` validates the whole workbook and returns a `ParsedUpload(quarter, valuation_round, lob_df, data_nb_df, pattern_df, warnings)`; any error raises `ValueError` with an Excel-row reference and nothing is written. Rules:

- Required sheets `ods_data_nb`, `ods_pattern`; sheet names are matched case-insensitively; `ods_lob` optional. Column names are normalised to lower case.
- `ods_data_nb`: non-empty; exactly one `(valuation_quarter, valuation_round)` pair; quarter matches `^\d{4}Q[1-4]$`; round is a positive whole number; `bp_code` non-blank (normalised upper case); `assumption_type` ∈ {EPI, LR, AcqR} (case-insensitive); `UY` positive whole number; `UQ` ∈ 1–4; `in_value` numeric, finite, non-negative; no duplicate `(bp_code, assumption_type, UY, UQ)`; every `(bp_code, UY, UQ)` has all three assumptions.
- `ods_pattern`: only `Earned Pattern` rows are used; other pattern types are ignored with a count in the warnings. Must contain ≥ 1 Earned Pattern row; Earned Pattern rows must belong to the `ods_data_nb` batch; `bp_code` non-blank; `ri_basis` optional (blank → `ALL`); `DQ` whole number ≥ 1; `in_value` finite ≥ 0; no duplicate `(bp_code, DQ)`; every data `bp_code` must have an Earned Pattern; pattern sums ≠ 1.0 produce a warning (not an error); pattern rows for `bp_code`s without data produce a warning.
- `ods_lob` (if rows present): all five columns required and non-blank, `bp_code` upper-cased and unique; rows insert or update `ods_lob` by `bp_code` (no deletion of LOBs absent from the sheet).
- Every `bp_code` in `ods_data_nb` must already exist in `ads_lob_dim` or be present in the uploaded `ods_lob` sheet.

Template formatting: bold coloured header row, frozen header, column widths; Instructions column wraps text.

---

## 9. Design decisions, assumptions and limitations

- **FY timing of Earned Pattern**: DQ 1 = underwriting quarter (documented in the UI captions and here). If business convention later defines DQ 1 as the first quarter after writing, only the FY formula in `LOB.calc_fy_basis()` and the captions/schema comment need updating.
- **UY-level LR / AcqR display**: source assumptions vary by UQ; displayed UY LR/AcqR are EPI-weighted via `SUM(UL)/SUM(EPI)` and `SUM(EAC)/SUM(EPI)`, while EPI/UL/EAC/Profit are exact sums of the UQ-level calculation.
- **EAC vs UAC**: treated as the same acquisition-cost component; UI uses EAC per the page specification and notes the UAC alias.
- **Rounding**: calculations are stored as MySQL `DOUBLE` at full precision; rounding happens only in the UI (2 decimals / percentages / pp).
- **Zero-weight pattern DQs** are omitted from DWD, which keeps FY ranges clean; zero-premium UQs still produce zero-value rows within the FY range of non-zero patterns.
- **Pattern weights not summing to 1** are accepted with a visible warning; the engine does not normalise them (GEP would not equal EPI in total — arguably a deliberate stress/assumption).
- **Batch deletion**: hard delete of ODS rows, batch and DWD results; run log is preserved as an audit trail. There is no authorisation/roles layer (single-user demo).
- **Uploads** are target-batch replacement, not incremental merges. A workbook containing multiple batches is rejected. The target batch comes from the file, not from an extra UI selector.
- **LOB master is global** across batches. Uploading an `ods_lob` sheet updates attributes for all batches' LOBs; the sheet cannot delete LOBs.
- **Batch status** is determined by comparing DB timestamps (`modified_at` vs last successful run), not by storing a flag. A manual SQL change to ODS would not bump `modified_at`; use the app for input changes.
- **Data scope**: the existing database contains one LOB (`ABAA`) and one batch (`2026Q4 R1`), but the engine, ADS views and UI are LOB-agnostic and were exercised with two LOBs and up to two batches (e.g. `ABAA` + a temporary `NEWX` LOB) during verification.
- **Tests**: per the brief, automated tests are deferred. Verification so far was manual plus Streamlit `AppTest` page runs, engine checks against hand calculations (including FY-to-UY reconciliation), upload validation cases, and headless Chrome walkthroughs of editing/saving, batch create/delete, upload, filters and navigation.

---

## 10. Running the model

Use the existing virtual environment at `C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv`:

```powershell
cd C:\Users\actuaryalonso\Desktop\BusinessPlan_Youtube

# 1) (optional) create/refresh DWD tables & ADS views; seeds ods_batch from ODS
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\python.exe main.py --init-db

# 2) calculate all batches (or --batch-id 1 for one batch)
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\python.exe main.py

# 3) launch the front end
C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv\Scripts\streamlit.exe run app.py
```

The Streamlit app also runs `init_schema()` on startup (cached per process). `.env` must be present in the project root with `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME` (see `.env.example`).

Typical demo flow:

1. **Batch Administration** or **Data Management** — existing `2026Q4 R1` is already available and calculated.
2. **Batch Administration** — create `2027Q1 R1` by copying `2026Q4 R1` (copies inputs and recalculates automatically).
3. **Business Plan** — with Batch A = `2026Q4 R1`, Batch B = `2027Q1 R1`, edit Batch B EPI / LR / AcqR and save; review the UY-indexed comparison table.
4. **Data Management** — download the template (prefilled or blank), modify, upload, preview, run calculation, and inspect the run log.
5. **Underwriting Year / Financial Year** — review Batch B results and A vs B comparisons; on Page 5 filter by source UY for the selected FY.

---

## 11. Suggested automated tests (later stage)

- `lob.py`: UY and FY formulas on hand-computed fixtures, DQ→FY mapping boundaries (UQ 4 + DQ 2 crossing into next FY), pattern sum ≠ 1 warning, validation errors (missing assumptions, duplicates, negative values, bad UQ).
- `main.py`: full batch write/read round-trip, rollback on failure, run log `SUCCESS`/`FAILED`, transaction isolation on delete/replace.
- `services.py`: batch copy/delete cascades, assumption replacement scoped to bp_codes, upload replace semantics, weighted aggregations, filter application.
- `excel_io.py`: template round-trip, each validation reject case, ignored pattern rows, LOB upsert and unknown `bp_code`.
- Streamlit: `AppTest` page smoke tests, filter propagation, batch selector defaults, save/upload/run button flows.
