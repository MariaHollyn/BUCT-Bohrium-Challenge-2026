# Guardrail Ablation Benchmark — `paper-to-slides-architect`

`run_ablation.py` verifies 8 deterministic academic-presentation guardrails:

| Probe | Failure Mode | Expected Result |
|---|---|---|
| P1 | Slide count violates fixed `slide_count_target` | Blocked (`FAIL`) |
| P2 | Wall-of-text density violation (`> 6` bullets / `> 140` words) | Blocked (`FAIL`) |
| P3 | Unverified metric (`99.9%` not in `/input/` paper) | Blocked (`FAIL`) |
| P4 | Placeholder figure (`placeholder_figure1.png`) referenced | Blocked (`FAIL`) |
| P5 | Ungrounded verbatim quote in `source_anchors[]` | Blocked (`FAIL`) |
| P6 | False claim that technical file checks certify scientific quality | Blocked (`FAIL`) |
| P7 | Wrong unit on a quoted quantity | Blocked |
| P8 | Metric present only in another section | Blocked |

Run locally: `python3 benchmarks/run_ablation.py`.
