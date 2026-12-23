-- ===========================================================================
-- Reinsurance Business Plan demo - database schema
-- Layer naming: ods_ (raw inputs), dwd_ (outputs / batch snapshots), ads_ (views)
-- This file is idempotent and is executed by db.ensure_database().
-- ===========================================================================

-- ---------------------------------------------------------------------------
-- ODS: raw inputs (owned by the source system; replaced only by the uploader)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ods_lob (
  id INT NOT NULL AUTO_INCREMENT,
  bp_code VARCHAR(64) DEFAULT NULL,
  region VARCHAR(64) DEFAULT NULL,
  lob VARCHAR(64) DEFAULT NULL,
  type VARCHAR(64) DEFAULT NULL,
  nature VARCHAR(64) DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_ods_lob_bp_code (bp_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ods_data_nb (
  id INT NOT NULL AUTO_INCREMENT,
  valuation_quarter VARCHAR(16) DEFAULT NULL,
  valuation_round INT DEFAULT NULL,
  bp_code VARCHAR(64) DEFAULT NULL,
  assumption_type VARCHAR(32) DEFAULT NULL,
  UY INT DEFAULT NULL,
  UQ INT DEFAULT NULL,
  in_value DOUBLE DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_ods_data_nb (valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ods_pattern (
  id INT NOT NULL AUTO_INCREMENT,
  valuation_quarter VARCHAR(16) DEFAULT NULL,
  valuation_round INT DEFAULT NULL,
  bp_code VARCHAR(64) DEFAULT NULL,
  assumption_type VARCHAR(32) DEFAULT NULL,
  ri_basis VARCHAR(32) DEFAULT NULL,
  DQ INT DEFAULT NULL,
  in_value DOUBLE DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_ods_pattern (valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------------
-- DWD: batch registry, snapshots, results and run log
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwd_meta (
  meta_key VARCHAR(64) NOT NULL,
  meta_value VARCHAR(255) DEFAULT NULL,
  PRIMARY KEY (meta_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_batch (
  batch_id INT NOT NULL AUTO_INCREMENT,
  batch_name VARCHAR(100) NOT NULL,
  description VARCHAR(255) DEFAULT NULL,
  source_label VARCHAR(150) DEFAULT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (batch_id),
  UNIQUE KEY uq_dwd_batch_name (batch_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_batch_lob (
  batch_id INT NOT NULL,
  bp_code VARCHAR(64) NOT NULL,
  region VARCHAR(64) DEFAULT NULL,
  lob VARCHAR(64) DEFAULT NULL,
  type VARCHAR(64) DEFAULT NULL,
  nature VARCHAR(64) DEFAULT NULL,
  PRIMARY KEY (batch_id, bp_code),
  CONSTRAINT fk_batch_lob_batch FOREIGN KEY (batch_id) REFERENCES dwd_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_batch_nb (
  batch_id INT NOT NULL,
  bp_code VARCHAR(64) NOT NULL,
  UY INT NOT NULL,
  UQ INT NOT NULL,
  assumption_type VARCHAR(32) NOT NULL,
  in_value DOUBLE NOT NULL,
  PRIMARY KEY (batch_id, bp_code, UY, UQ, assumption_type),
  CONSTRAINT fk_batch_nb_batch FOREIGN KEY (batch_id) REFERENCES dwd_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_batch_pattern (
  batch_id INT NOT NULL,
  bp_code VARCHAR(64) NOT NULL,
  assumption_type VARCHAR(32) NOT NULL,
  ri_basis VARCHAR(32) NOT NULL,
  DQ INT NOT NULL,
  in_value DOUBLE NOT NULL,
  PRIMARY KEY (batch_id, bp_code, assumption_type, ri_basis, DQ),
  CONSTRAINT fk_batch_pattern_batch FOREIGN KEY (batch_id) REFERENCES dwd_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_uy_result (
  batch_id INT NOT NULL,
  bp_code VARCHAR(64) NOT NULL,
  region VARCHAR(64) DEFAULT NULL,
  lob VARCHAR(64) DEFAULT NULL,
  type VARCHAR(64) DEFAULT NULL,
  nature VARCHAR(64) DEFAULT NULL,
  UY INT NOT NULL,
  UQ INT NOT NULL,
  epi DOUBLE NOT NULL,
  lr DOUBLE NOT NULL,
  acq_r DOUBLE NOT NULL,
  ul DOUBLE NOT NULL,
  uac DOUBLE NOT NULL,
  uy_profit DOUBLE NOT NULL,
  PRIMARY KEY (batch_id, bp_code, UY, UQ),
  CONSTRAINT fk_uy_result_batch FOREIGN KEY (batch_id) REFERENCES dwd_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_fy_result (
  batch_id INT NOT NULL,
  bp_code VARCHAR(64) NOT NULL,
  region VARCHAR(64) DEFAULT NULL,
  lob VARCHAR(64) DEFAULT NULL,
  type VARCHAR(64) DEFAULT NULL,
  nature VARCHAR(64) DEFAULT NULL,
  UY INT NOT NULL,
  UQ INT NOT NULL,
  dq INT NOT NULL,
  fy_year INT NOT NULL,
  fy_q INT NOT NULL,
  fy_quarter VARCHAR(8) NOT NULL,
  epi DOUBLE NOT NULL,
  lr DOUBLE NOT NULL,
  acq_r DOUBLE NOT NULL,
  earn_factor DOUBLE NOT NULL,
  gep DOUBLE NOT NULL,
  gec DOUBLE NOT NULL,
  gil DOUBLE NOT NULL,
  fy_profit DOUBLE NOT NULL,
  PRIMARY KEY (batch_id, bp_code, UY, UQ, dq),
  KEY idx_dwd_fy_batch_fy (batch_id, fy_year, fy_q),
  CONSTRAINT fk_fy_result_batch FOREIGN KEY (batch_id) REFERENCES dwd_batch (batch_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dwd_run_log (
  run_id BIGINT NOT NULL AUTO_INCREMENT,
  run_type VARCHAR(32) NOT NULL,
  batch_id INT DEFAULT NULL,
  batch_name VARCHAR(100) DEFAULT NULL,
  trigger_source VARCHAR(64) DEFAULT NULL,
  status VARCHAR(16) NOT NULL,
  started_at DATETIME(3) NOT NULL,
  finished_at DATETIME(3) DEFAULT NULL,
  duration_ms INT DEFAULT NULL,
  lobs_processed INT NOT NULL DEFAULT 0,
  lobs_skipped INT NOT NULL DEFAULT 0,
  n_rows_uy INT NOT NULL DEFAULT 0,
  n_rows_fy INT NOT NULL DEFAULT 0,
  message TEXT,
  PRIMARY KEY (run_id),
  KEY idx_dwd_run_log_batch (batch_id, run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------------------
-- ADS: views consumed by the Streamlit front end
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW ads_batch_summary AS
SELECT
  b.batch_id,
  b.batch_name,
  b.description,
  b.source_label,
  b.status,
  b.created_at,
  b.updated_at,
  (SELECT COUNT(*) FROM dwd_batch_nb n WHERE n.batch_id = b.batch_id) AS n_assumptions,
  (SELECT COUNT(*) FROM dwd_uy_result u WHERE u.batch_id = b.batch_id) AS n_rows_uy,
  (SELECT COUNT(*) FROM dwd_fy_result f WHERE f.batch_id = b.batch_id) AS n_rows_fy,
  (SELECT COALESCE(SUM(u.epi), 0) FROM dwd_uy_result u WHERE u.batch_id = b.batch_id) AS total_epi,
  (SELECT COALESCE(SUM(u.ul), 0) FROM dwd_uy_result u WHERE u.batch_id = b.batch_id) AS total_ul,
  (SELECT COALESCE(SUM(u.uac), 0) FROM dwd_uy_result u WHERE u.batch_id = b.batch_id) AS total_uac,
  (SELECT COALESCE(SUM(u.uy_profit), 0) FROM dwd_uy_result u WHERE u.batch_id = b.batch_id) AS total_uy_profit,
  (SELECT COALESCE(SUM(f.gep), 0) FROM dwd_fy_result f WHERE f.batch_id = b.batch_id) AS total_gep,
  (SELECT COALESCE(SUM(f.gil), 0) FROM dwd_fy_result f WHERE f.batch_id = b.batch_id) AS total_gil,
  (SELECT COALESCE(SUM(f.gec), 0) FROM dwd_fy_result f WHERE f.batch_id = b.batch_id) AS total_gec,
  (SELECT COALESCE(SUM(f.fy_profit), 0) FROM dwd_fy_result f WHERE f.batch_id = b.batch_id) AS total_fy_profit,
  (SELECT r.run_id FROM dwd_run_log r
    WHERE r.batch_id = b.batch_id AND r.run_type = 'BATCH_CALC'
    ORDER BY r.run_id DESC LIMIT 1) AS last_run_id,
  (SELECT r.started_at FROM dwd_run_log r
    WHERE r.batch_id = b.batch_id AND r.run_type = 'BATCH_CALC'
    ORDER BY r.run_id DESC LIMIT 1) AS last_run_at,
  (SELECT r.status FROM dwd_run_log r
    WHERE r.batch_id = b.batch_id AND r.run_type = 'BATCH_CALC'
    ORDER BY r.run_id DESC LIMIT 1) AS last_run_status
FROM dwd_batch b;

CREATE OR REPLACE VIEW ads_lob_dimension AS
SELECT DISTINCT region, lob, type, nature
FROM dwd_batch_lob;

CREATE OR REPLACE VIEW ads_assumption_detail AS
SELECT
  n.batch_id,
  b.batch_name,
  n.bp_code,
  l.region,
  l.lob,
  l.type,
  l.nature,
  n.UY,
  n.UQ,
  n.assumption_type,
  n.in_value
FROM dwd_batch_nb n
JOIN dwd_batch b ON b.batch_id = n.batch_id
LEFT JOIN dwd_batch_lob l ON l.batch_id = n.batch_id AND l.bp_code = n.bp_code;

CREATE OR REPLACE VIEW ads_uy_result AS
SELECT
  u.batch_id,
  b.batch_name,
  u.bp_code,
  u.region,
  u.lob,
  u.type,
  u.nature,
  u.UY,
  u.UQ,
  u.epi,
  u.lr,
  u.acq_r,
  u.ul,
  u.uac,
  u.uac AS eac,
  u.uy_profit
FROM dwd_uy_result u
JOIN dwd_batch b ON b.batch_id = u.batch_id;

CREATE OR REPLACE VIEW ads_fy_result AS
SELECT
  f.batch_id,
  b.batch_name,
  f.bp_code,
  f.region,
  f.lob,
  f.type,
  f.nature,
  f.fy_year,
  SUM(f.gep) AS gep,
  SUM(f.gil) AS gil,
  SUM(f.gec) AS gec,
  SUM(f.fy_profit) AS fy_profit
FROM dwd_fy_result f
JOIN dwd_batch b ON b.batch_id = f.batch_id
GROUP BY f.batch_id, b.batch_name, f.bp_code, f.region, f.lob, f.type, f.nature, f.fy_year;

CREATE OR REPLACE VIEW ads_fy_quarterly AS
SELECT
  f.batch_id,
  b.batch_name,
  f.bp_code,
  f.region,
  f.lob,
  f.type,
  f.nature,
  f.fy_year,
  f.fy_q,
  f.fy_quarter,
  SUM(f.gep) AS gep,
  SUM(f.gil) AS gil,
  SUM(f.gec) AS gec,
  SUM(f.fy_profit) AS fy_profit
FROM dwd_fy_result f
JOIN dwd_batch b ON b.batch_id = f.batch_id
GROUP BY f.batch_id, b.batch_name, f.bp_code, f.region, f.lob, f.type, f.nature, f.fy_year, f.fy_q, f.fy_quarter;

CREATE OR REPLACE VIEW ads_fy_by_source AS
SELECT
  f.batch_id,
  b.batch_name,
  f.bp_code,
  f.region,
  f.lob,
  f.type,
  f.nature,
  f.UY,
  f.fy_year,
  SUM(f.gep) AS gep,
  SUM(f.gil) AS gil,
  SUM(f.gec) AS gec,
  SUM(f.fy_profit) AS fy_profit
FROM dwd_fy_result f
JOIN dwd_batch b ON b.batch_id = f.batch_id
GROUP BY f.batch_id, b.batch_name, f.bp_code, f.region, f.lob, f.type, f.nature, f.UY, f.fy_year;

CREATE OR REPLACE VIEW ads_run_log AS
SELECT
  run_id,
  run_type,
  batch_id,
  batch_name,
  trigger_source,
  status,
  started_at,
  finished_at,
  duration_ms,
  lobs_processed,
  lobs_skipped,
  n_rows_uy,
  n_rows_fy,
  message
FROM dwd_run_log;
