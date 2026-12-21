# Reviewer Verification Guide — `statistical-analysis-interpreter` v8.0.0

1. **Run offline unit tests (0 external data or network required)**:
   ```bash
   python3 -B -m unittest discover -s tests -v
   ```
2. **Run adversarial ablation suite**:
   ```bash
   python3 -B benchmarks/run_ablation.py
   ```
3. **Run end-to-end 4-command demo on the synthetic toy case (`examples/minimal-demo/`)**:
   ```bash
   python3 -B scripts/stat_runner.py inspect --input examples/minimal-demo --case examples/minimal-demo/case.json
   python3 -B scripts/stat_runner.py analyze --input examples/minimal-demo --case examples/minimal-demo/case.json --out /tmp/stat_v8_out --work /tmp/stat_v8_work
   python3 -B scripts/verify_recompute.py --output-dir /tmp/stat_v8_out
   python3 -B scripts/stat_runner.py validate-output --case examples/minimal-demo/case.json --result /tmp/stat_v8_out/result.json
   ```
4. **What to inspect**:
   - Four independent audit ledgers in `/tmp/stat_v8_out/result.json` (`missing`, `invalid_numeric`, `exact_duplicates`, `outliers`) + `row_quality.csv` + unmodified `raw_snapshot.csv`;
   - `verify_recompute.py` independently re-reads the original data source, verifies SHA-256, recomputes statistics/p-values/Holm adjustments, and validates SVG embedded `data_hash`.
