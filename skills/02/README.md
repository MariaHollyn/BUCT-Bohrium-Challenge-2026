# statistical-analysis-interpreter (v8.0.0)

Evidence-first statistical analysis & interpretation Skill for Bohrium Skill Arena (`challenge-c0e1e220`).

## Quick Start
```bash
python3 -B scripts/stat_runner.py inspect --input examples/minimal-demo --case examples/minimal-demo/case.json
python3 -B scripts/stat_runner.py analyze --input examples/minimal-demo --case examples/minimal-demo/case.json --out /tmp/stat_demo_out --work /tmp/stat_demo_work
python3 -B scripts/verify_recompute.py --output-dir /tmp/stat_demo_out
python3 -B scripts/stat_runner.py validate-output --case examples/minimal-demo/case.json --result /tmp/stat_demo_out/result.json
```

## Verification
```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```

## Scope & Limits
- Pure Python 3.9+ stdlib (automatically uses `numpy`/`scipy` when installed).
- Synthetic example under `examples/minimal-demo/` is strictly an interface demo, not an official case.
