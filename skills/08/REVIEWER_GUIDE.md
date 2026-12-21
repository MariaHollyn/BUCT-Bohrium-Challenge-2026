# 核验步骤（v4.1.2）

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```

1. 核对 `claim-source-map.json` 与 `evidence-map.md` 中的原文物理定位、数值单位以及 `ci_notes_warnings`。
2. 核对 `page-audit.json` 中的 `template_parts_changed`、`fixfit_repairs`、`pdf_geometry` 与 `pdf_geometry_summary`，并目检 `deck_contact_sheet.png`。
3. 核对 `result.json` 的 `status`、主 `.pptx` 文件名与 `output_contract` 字段一致性；隔离复制输出目录并篡改其中任一交付文件，再运行 `verify_pptx_deck.py`，预期报错退出。

数字与几何核对覆盖可解析数值、单位、置信区间及渲染外框；OCR、复杂公式、图内文字与因果强度仍须人工复核。
