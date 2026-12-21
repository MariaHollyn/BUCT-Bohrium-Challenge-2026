# Data Dictionary & Per-Metric Unit / QC Rules (Synthetic Demo)

- **Source type**: Published aggregate table transcription (NOT raw experimental replicates). Do not impute missing/invalid values or infer population statistics.
- **Primary key**: `sample_id` (case-insensitive, ignore hyphens/spaces when detecting near-duplicates; retain the most complete record).
- **`conc_mg_L`** (Target unit: `mg/L`, physical range `[0, 1000]`):
  - Conversions: `mg/L` -> `x1.0`, `µg/mL` / `ug/mL` -> `x1.0`, `µg/L` / `ug/L` -> `x0.001`.
  - Sentinels: `-999`, `NA` -> `invalid_sentinel` (leave empty, never impute).
  - Non-detects: `ND` -> `not_detected`; `<LOD` -> `below_LOD` (leave empty, never coerce to `0`).
  - True `0` (e.g. blank control measured as `0`) MUST be preserved as numeric `0`.
- **`ph`** (Unitless, physical range `[0.0, 14.0]`):
  - Out-of-bounds values (e.g., `16.8` transcription fault) MUST be flagged in `ph_qc_flag` and retained without silent deletion or imputation.
