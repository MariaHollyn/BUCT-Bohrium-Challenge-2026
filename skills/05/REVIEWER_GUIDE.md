# Reviewer Guide — `figure-series-style-unifier` (v4.1.1)

## 快速核查路径
1. **入口与规则**：阅读 [SKILL.md](SKILL.md) 与 [references/domain-rules.md](references/domain-rules.md)，核对三路径闭环（Path A 矢量统一 / Path B 锁定配置新图编排 / Path C 缺失图生图请求与无摩擦回填）及增量 `inherit-config`。
2. **核心实现**：仅 2 个 Python 脚本 — [scripts/series_style_engine.py](scripts/series_style_engine.py) 与 [scripts/core_guardrails.py](scripts/core_guardrails.py)（零冗余模块、纯标准库 + 可选 Pillow/PyMuPDF/CairoSVG）。
3. **离线验证**：
   ```bash
   python3 -B -m unittest discover -s tests -v
   python3 -B benchmarks/run_ablation.py
   ```
4. **交付物结构**：支持扁平或嵌套 `output_contract` 路径，输出统一成图（SVG + PNG）、`style_config.json` / `unified-style-config.json`、`asset_mapping.json` / `assets-mapping.json`、`series-style-guide.md`、`panel-audit.csv`、`label-changes.csv`、`series_contact_sheet.png`（含色卡条）、`verify_series_style.py` 与 `result.json`。
