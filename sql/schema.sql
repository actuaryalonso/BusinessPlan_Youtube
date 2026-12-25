-- =============================================================================
-- Reinsurance Business Plan Model - demo_youtube schema
-- Layers: ODS (inputs) -> DWD (engine outputs) -> ADS (views for Streamlit)
-- This script is idempotent and safe to run repeatedly.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- ODS: batch master.  The existing ods_data_nb / ods_pattern rows are keyed by
-- (valuation_quarter, valuation_round); ods_batch turns that pair into a batch
-- with a surrogate batch_id.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ods_batch (
    batch_id INT NOT NULL AUTO_INCREMENT,
    valuation_quarter VARCHAR(16) NOT NULL,
    valuation_round INT NOT NULL,
    batch_name VARCHAR(32) GENERATED ALWAYS AS (CONCAT(valuation_quarter, ' R', valuation_round)) STORED,
    source_batch_id INT NULL,
    created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    modified_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (batch_id),
    UNIQUE KEY uq_ods_batch_quarter_round (valuation_quarter, valuation_round),
    KEY ix_ods_batch_source (source_batch_id),
    CONSTRAINT fk_ods_batch_source FOREIGN KEY (source_batch_id)
        REFERENCES ods_batch (batch_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Make the existing ODS primary keys auto-incrementing so the application can
-- insert rows without managing ids.  MODIFY COLUMN is idempotent.
ALTER TABLE ods_lob MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT;
ALTER TABLE ods_data_nb MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT;
ALTER TABLE ods_pattern MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT;

-- Seed the batch master from any ODS data that already exists (e.g. 2026Q4 R1).
INSERT IGNORE INTO ods_batch (valuation_quarter, valuation_round, created_at, modified_at)
SELECT DISTINCT valuation_quarter, valuation_round, NOW(3), NOW(3)
FROM ods_data_nb
WHERE valuation_quarter IS NOT NULL AND valuation_round IS NOT NULL;

INSERT IGNORE INTO ods_batch (valuation_quarter, valuation_round, created_at, modified_at)
SELECT DISTINCT valuation_quarter, valuation_round, NOW(3), NOW(3)
FROM ods_pattern
WHERE valuation_quarter IS NOT NULL AND valuation_round IS NOT NULL;

-- -----------------------------------------------------------------------------
-- DWD: Underwriting-year basis results, one row per batch / LOB / UY / UQ.
--   UL = EPI * LR, UAC = EPI * AcqR, UY Profit = EPI - UL - UAC
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_uy_result (
    id BIGINT NOT NULL AUTO_INCREMENT,
    batch_id INT NOT NULL,
    bp_code VARCHAR(32) NOT NULL,
    uy INT NOT NULL,
    uq INT NOT NULL,
    epi DOUBLE NOT NULL,
    lr DOUBLE NOT NULL,
    acq_r DOUBLE NOT NULL,
    ul DOUBLE NOT NULL,
    uac DOUBLE NOT NULL,
    uy_profit DOUBLE NOT NULL,
    created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_dwd_uy (batch_id, bp_code, uy, uq),
    KEY ix_dwd_uy_batch (batch_id),
    CONSTRAINT fk_dwd_uy_batch FOREIGN KEY (batch_id)
        REFERENCES ods_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -----------------------------------------------------------------------------
-- DWD: Financial-year basis results, one row per batch / LOB / UY / UQ / DQ.
--   FY = UY + FLOOR((UQ - 1 + DQ - 1) / 4)   (DQ 1 = underwriting quarter)
--   GEP = EPI * EarnedPattern, GIL = GEP * LR, GEC = GEP * AcqR
--   FY Profit = GEP - GIL - GEC
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_fy_result (
    id BIGINT NOT NULL AUTO_INCREMENT,
    batch_id INT NOT NULL,
    bp_code VARCHAR(32) NOT NULL,
    uy INT NOT NULL,
    uq INT NOT NULL,
    fy INT NOT NULL,
    dq INT NOT NULL,
    epi DOUBLE NOT NULL,
    lr DOUBLE NOT NULL,
    acq_r DOUBLE NOT NULL,
    earned_pattern DOUBLE NOT NULL,
    gep DOUBLE NOT NULL,
    gil DOUBLE NOT NULL,
    gec DOUBLE NOT NULL,
    fy_profit DOUBLE NOT NULL,
    created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (id),
    UNIQUE KEY uq_dwd_fy (batch_id, bp_code, uy, uq, dq),
    KEY ix_dwd_fy_batch (batch_id),
    KEY ix_dwd_fy_batch_fy (batch_id, fy),
    CONSTRAINT fk_dwd_fy_batch FOREIGN KEY (batch_id)
        REFERENCES ods_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -----------------------------------------------------------------------------
-- DWD: calculation run log.  No FK to ods_batch so that history survives
-- batch deletion.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_run_log (
    run_id BIGINT NOT NULL AUTO_INCREMENT,
    batch_id INT NULL,
    batch_name VARCHAR(64) NULL,
    run_type VARCHAR(16) NOT NULL DEFAULT 'CALC',
    status VARCHAR(16) NOT NULL,
    started_at DATETIME(3) NOT NULL,
    finished_at DATETIME(3) NULL,
    lobs_processed INT NOT NULL DEFAULT 0,
    rows_written INT NOT NULL DEFAULT 0,
    message VARCHAR(1000) NULL,
    PRIMARY KEY (run_id),
    KEY ix_run_batch (batch_id),
    KEY ix_run_started (started_at),
    KEY ix_run_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -----------------------------------------------------------------------------
-- ADS views: the only analytics sources read by the Streamlit pages.
-- -----------------------------------------------------------------------------

-- LOB dimension (one row per bp_code).
CREATE OR REPLACE VIEW ads_lob_dim AS
SELECT
    bp_code,
    MAX(region) AS region,
    MAX(lob) AS lob,
    MAX(`type`) AS `type`,
    MAX(nature) AS nature
FROM ods_lob
WHERE bp_code IS NOT NULL AND TRIM(bp_code) <> ''
GROUP BY bp_code;

-- Batch summary for Batch Administration and batch selectors.
CREATE OR REPLACE VIEW ads_batch_summary AS
SELECT
    b.batch_id,
    b.batch_name,
    b.valuation_quarter,
    b.valuation_round,
    b.source_batch_id,
    sb.batch_name AS source_batch_name,
    b.created_at,
    b.modified_at,
    COALESCE(d.data_rows, 0) AS data_rows,
    COALESCE(p.pattern_rows, 0) AS pattern_rows,
    lr.finished_at AS last_run_at,
    CASE
        WHEN lr.finished_at IS NULL THEN 'Not calculated'
        WHEN lr.finished_at >= b.modified_at THEN 'Calculated'
        ELSE 'Pending calculation'
    END AS calc_status
FROM ods_batch b
LEFT JOIN ods_batch sb
       ON sb.batch_id = b.source_batch_id
LEFT JOIN (
    SELECT valuation_quarter, valuation_round, COUNT(*) AS data_rows
    FROM ods_data_nb
    GROUP BY valuation_quarter, valuation_round
) d
       ON d.valuation_quarter = b.valuation_quarter
      AND d.valuation_round = b.valuation_round
LEFT JOIN (
    SELECT valuation_quarter, valuation_round, COUNT(*) AS pattern_rows
    FROM ods_pattern
    WHERE LOWER(TRIM(assumption_type)) = 'earned pattern'
    GROUP BY valuation_quarter, valuation_round
) p
       ON p.valuation_quarter = b.valuation_quarter
      AND p.valuation_round = b.valuation_round
LEFT JOIN (
    SELECT batch_id, MAX(run_id) AS run_id
    FROM dwd_run_log
    WHERE status = 'SUCCESS'
    GROUP BY batch_id
) last_run
       ON last_run.batch_id = b.batch_id
LEFT JOIN dwd_run_log lr
       ON lr.run_id = last_run.run_id;

-- Underwriting-year basis, aggregated to one row per batch / LOB / UY.
-- EAC is the acquisition-cost component (UAC in the formula sheet = EPI * AcqR).
-- LR and AcqR are EPI-weighted rates so that multiple LOBs can be rolled up.
CREATE OR REPLACE VIEW ads_uy_result AS
SELECT
    b.batch_id,
    b.batch_name,
    b.valuation_quarter,
    b.valuation_round,
    u.bp_code,
    l.region,
    l.lob,
    l.`type` AS `type`,
    l.nature,
    u.uy,
    SUM(u.epi) AS epi,
    SUM(u.uac) AS eac,
    SUM(u.ul) AS ul,
    SUM(u.uy_profit) AS uy_profit,
    CASE WHEN SUM(u.epi) <> 0 THEN SUM(u.ul) / SUM(u.epi) ELSE NULL END AS lr,
    CASE WHEN SUM(u.epi) <> 0 THEN SUM(u.uac) / SUM(u.epi) ELSE NULL END AS acq_r
FROM dwd_uy_result u
JOIN ods_batch b
  ON b.batch_id = u.batch_id
LEFT JOIN ads_lob_dim l
       ON l.bp_code = u.bp_code
GROUP BY
    b.batch_id, b.batch_name, b.valuation_quarter, b.valuation_round,
    u.bp_code, l.region, l.lob, l.`type`, l.nature, u.uy;

-- Financial-year basis totals, one row per batch / LOB / FY.
CREATE OR REPLACE VIEW ads_fy_summary AS
SELECT
    b.batch_id,
    b.batch_name,
    b.valuation_quarter,
    b.valuation_round,
    f.bp_code,
    l.region,
    l.lob,
    l.`type` AS `type`,
    l.nature,
    f.fy,
    SUM(f.gep) AS gep,
    SUM(f.gec) AS gec,
    SUM(f.gil) AS gil,
    SUM(f.fy_profit) AS fy_profit
FROM dwd_fy_result f
JOIN ods_batch b
  ON b.batch_id = f.batch_id
LEFT JOIN ads_lob_dim l
       ON l.bp_code = f.bp_code
GROUP BY
    b.batch_id, b.batch_name, b.valuation_quarter, b.valuation_round,
    f.bp_code, l.region, l.lob, l.`type`, l.nature, f.fy;

-- Financial-year basis by source underwriting year, one row per batch / LOB / UY / FY.
CREATE OR REPLACE VIEW ads_fy_result AS
SELECT
    b.batch_id,
    b.batch_name,
    b.valuation_quarter,
    b.valuation_round,
    f.bp_code,
    l.region,
    l.lob,
    l.`type` AS `type`,
    l.nature,
    f.uy,
    f.fy,
    SUM(f.gep) AS gep,
    SUM(f.gec) AS gec,
    SUM(f.gil) AS gil,
    SUM(f.fy_profit) AS fy_profit
FROM dwd_fy_result f
JOIN ods_batch b
  ON b.batch_id = f.batch_id
LEFT JOIN ads_lob_dim l
       ON l.bp_code = f.bp_code
GROUP BY
    b.batch_id, b.batch_name, b.valuation_quarter, b.valuation_round,
    f.bp_code, l.region, l.lob, l.`type`, l.nature, f.uy, f.fy;
