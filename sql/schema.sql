-- =========================================================================
-- Reinsurance business plan model : demo_youtube
-- ODS = raw inputs, DWD = calculated outputs, ADS = front-end views
-- Statements are executed one by one by db.ensure_schema().
-- =========================================================================

-- -------------------------------------------------------------------------
-- ODS : batch metadata (valuation_quarter + valuation_round identify a batch)
-- -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ods_batch (
    valuation_quarter VARCHAR(10) NOT NULL,
    valuation_round INT NOT NULL,
    batch_name VARCHAR(120) NULL,
    description VARCHAR(500) NULL,
    copied_from_quarter VARCHAR(10) NULL,
    copied_from_round INT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(64) NULL,
    PRIMARY KEY (valuation_quarter, valuation_round)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -------------------------------------------------------------------------
-- DWD : underwriting-year results (grain: batch x bp_code x UY x UQ)
-- -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_uy_result (
    valuation_quarter VARCHAR(10) NOT NULL,
    valuation_round INT NOT NULL,
    bp_code VARCHAR(16) NOT NULL,
    UY SMALLINT NOT NULL,
    UQ TINYINT NOT NULL,
    epi DOUBLE NOT NULL,
    lr DOUBLE NOT NULL,
    acq_r DOUBLE NOT NULL,
    ul DOUBLE NOT NULL,
    uac DOUBLE NOT NULL,
    uy_profit DOUBLE NOT NULL,
    PRIMARY KEY (valuation_quarter, valuation_round, bp_code, UY, UQ),
    KEY idx_dwd_uy_batch (valuation_quarter, valuation_round)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -------------------------------------------------------------------------
-- DWD : financial-year results
-- grain: batch x bp_code x UY x UQ x DQ (only duration quarters with a
-- positive earned-pattern weight are stored)
-- -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_fy_result (
    valuation_quarter VARCHAR(10) NOT NULL,
    valuation_round INT NOT NULL,
    bp_code VARCHAR(16) NOT NULL,
    UY SMALLINT NOT NULL,
    UQ TINYINT NOT NULL,
    DQ SMALLINT NOT NULL,
    FY SMALLINT NOT NULL,
    FQ TINYINT NOT NULL,
    epi DOUBLE NOT NULL,
    earned_pattern DOUBLE NOT NULL,
    gep DOUBLE NOT NULL,
    lr DOUBLE NOT NULL,
    gil DOUBLE NOT NULL,
    acq_r DOUBLE NOT NULL,
    gec DOUBLE NOT NULL,
    fy_profit DOUBLE NOT NULL,
    PRIMARY KEY (valuation_quarter, valuation_round, bp_code, UY, UQ, DQ),
    KEY idx_dwd_fy_batch (valuation_quarter, valuation_round),
    KEY idx_dwd_fy_year (FY)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -------------------------------------------------------------------------
-- DWD : run / audit log (calculation, upload, batch administration)
-- -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_run_log (
    run_id BIGINT NOT NULL AUTO_INCREMENT,
    valuation_quarter VARCHAR(10) NULL,
    valuation_round INT NULL,
    run_type VARCHAR(30) NOT NULL,
    status VARCHAR(16) NOT NULL,
    started_at DATETIME(6) NOT NULL,
    finished_at DATETIME(6) NULL,
    duration_ms INT NULL,
    rows_read INT NULL,
    rows_written INT NULL,
    lobs_calculated INT NULL,
    message TEXT NULL,
    warnings TEXT NULL,
    PRIMARY KEY (run_id),
    KEY idx_run_batch (valuation_quarter, valuation_round),
    KEY idx_run_type (run_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- =========================================================================
-- ADS : views consumed by Streamlit (built on DWD + dimensions)
-- =========================================================================

CREATE OR REPLACE VIEW ads_batch_summary AS
SELECT
    b.valuation_quarter,
    b.valuation_round,
    CONCAT(b.valuation_quarter, ' R', b.valuation_round) AS batch_label,
    b.batch_name,
    b.description,
    b.copied_from_quarter,
    b.copied_from_round,
    b.created_at,
    b.created_by,
    COALESCE(i.input_rows, 0) AS input_rows,
    COALESCE(p.pattern_rows, 0) AS pattern_rows,
    COALESCE(i.lob_count, 0) AS lob_count,
    COALESCE(i.uy_count, 0) AS uy_count,
    i.min_uy,
    i.max_uy,
    f.min_fy,
    f.max_fy,
    COALESCE(u.total_epi, 0) AS total_epi,
    COALESCE(u.total_ul, 0) AS total_ul,
    COALESCE(u.total_uac, 0) AS total_uac,
    COALESCE(u.total_uy_profit, 0) AS total_uy_profit,
    COALESCE(f.total_gep, 0) AS total_gep,
    COALESCE(f.total_gil, 0) AS total_gil,
    COALESCE(f.total_gec, 0) AS total_gec,
    COALESCE(f.total_fy_profit, 0) AS total_fy_profit,
    lr.status AS last_run_status,
    lr.finished_at AS last_run_at,
    lr.warnings AS last_run_warnings
FROM ods_batch b
LEFT JOIN (
    SELECT
        valuation_quarter,
        valuation_round,
        COUNT(*) AS input_rows,
        COUNT(DISTINCT bp_code) AS lob_count,
        COUNT(DISTINCT UY) AS uy_count,
        MIN(UY) AS min_uy,
        MAX(UY) AS max_uy
    FROM ods_data_nb
    GROUP BY valuation_quarter, valuation_round
) i
    ON i.valuation_quarter = b.valuation_quarter
   AND i.valuation_round = b.valuation_round
LEFT JOIN (
    SELECT
        valuation_quarter,
        valuation_round,
        COUNT(*) AS pattern_rows
    FROM ods_pattern
    GROUP BY valuation_quarter, valuation_round
) p
    ON p.valuation_quarter = b.valuation_quarter
   AND p.valuation_round = b.valuation_round
LEFT JOIN (
    SELECT
        valuation_quarter,
        valuation_round,
        MIN(FY) AS min_fy,
        MAX(FY) AS max_fy,
        SUM(gep) AS total_gep,
        SUM(gil) AS total_gil,
        SUM(gec) AS total_gec,
        SUM(fy_profit) AS total_fy_profit
    FROM dwd_fy_result
    GROUP BY valuation_quarter, valuation_round
) f
    ON f.valuation_quarter = b.valuation_quarter
   AND f.valuation_round = b.valuation_round
LEFT JOIN (
    SELECT
        valuation_quarter,
        valuation_round,
        SUM(epi) AS total_epi,
        SUM(ul) AS total_ul,
        SUM(uac) AS total_uac,
        SUM(uy_profit) AS total_uy_profit
    FROM dwd_uy_result
    GROUP BY valuation_quarter, valuation_round
) u
    ON u.valuation_quarter = b.valuation_quarter
   AND u.valuation_round = b.valuation_round
LEFT JOIN (
    SELECT l.*
    FROM dwd_run_log l
    INNER JOIN (
        SELECT valuation_quarter, valuation_round, MAX(run_id) AS run_id
        FROM dwd_run_log
        WHERE run_type = 'CALCULATION'
        GROUP BY valuation_quarter, valuation_round
    ) m
        ON m.run_id = l.run_id
) lr
    ON lr.valuation_quarter = b.valuation_quarter
   AND lr.valuation_round = b.valuation_round;

-- UY detail at input-quarter grain (used for weighted effective rates)
CREATE OR REPLACE VIEW ads_uy_detail AS
SELECT
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.UY,
    d.UQ,
    d.epi,
    d.lr,
    d.acq_r,
    d.ul,
    d.uac,
    d.uy_profit
FROM dwd_uy_result d
INNER JOIN ods_lob l
    ON l.bp_code = d.bp_code;

-- UY basis result per LOB and underwriting year
CREATE OR REPLACE VIEW ads_uy_result AS
SELECT
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.UY,
    SUM(d.epi) AS epi,
    SUM(d.uac) AS eac,
    SUM(d.ul) AS ul,
    SUM(d.uy_profit) AS uy_profit,
    SUM(d.ul) / NULLIF(SUM(d.epi), 0) AS lr,
    SUM(d.uac) / NULLIF(SUM(d.epi), 0) AS acq_r
FROM dwd_uy_result d
INNER JOIN ods_lob l
    ON l.bp_code = d.bp_code
GROUP BY
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.UY;

-- FY basis result per LOB and financial year
CREATE OR REPLACE VIEW ads_fy_result AS
SELECT
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.FY,
    SUM(d.gep) AS gep,
    SUM(d.gil) AS gil,
    SUM(d.gec) AS gec,
    SUM(d.fy_profit) AS fy_profit
FROM dwd_fy_result d
INNER JOIN ods_lob l
    ON l.bp_code = d.bp_code
GROUP BY
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.FY;

-- FY basis result split by source underwriting year
CREATE OR REPLACE VIEW ads_fy_by_uy AS
SELECT
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.FY,
    d.UY,
    SUM(d.gep) AS gep,
    SUM(d.gil) AS gil,
    SUM(d.gec) AS gec,
    SUM(d.fy_profit) AS fy_profit
FROM dwd_fy_result d
INNER JOIN ods_lob l
    ON l.bp_code = d.bp_code
GROUP BY
    d.valuation_quarter,
    d.valuation_round,
    d.bp_code,
    l.region,
    l.lob,
    l.`type`,
    l.nature,
    d.FY,
    d.UY;

-- Run / audit log for the front end
CREATE OR REPLACE VIEW ads_run_log AS
SELECT
    run_id,
    valuation_quarter,
    valuation_round,
    CASE
        WHEN valuation_quarter IS NULL THEN '-'
        ELSE CONCAT(valuation_quarter, ' R', valuation_round)
    END AS batch_label,
    run_type,
    status,
    started_at,
    finished_at,
    duration_ms,
    rows_read,
    rows_written,
    lobs_calculated,
    message,
    warnings
FROM dwd_run_log
ORDER BY run_id DESC;
