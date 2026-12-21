"""Build native test decks from scratch. All data are synthetic."""

import sys

sys.dont_write_bytecode = True
from pathlib import Path
import json

try:
    from PIL import Image, ImageDraw
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.chart.data import CategoryChartData
except ImportError as exc:
    raise RuntimeError(
        "Install python-pptx and Pillow for native presentation files. Missing module: " + str(exc.name)
    ) from exc


def create(inp, editor):
    inp.mkdir(parents=True, exist_ok=True)

    def photo(file, wh, color):
        im = Image.new("RGB", wh, "white")
        ImageDraw.Draw(im).ellipse((2, 2, wh[0] - 3, wh[1] - 3), fill=color)
        im.save(inp / file)

    photo("source.png", (160, 90), "#3B7486")
    photo("revision.png", (90, 180), "#C87938")
    deck = Presentation()
    deck.slide_width = Inches(13.333)
    deck.slide_height = Inches(7.5)

    def page(title):
        sl = deck.slides.add_slide(deck.slide_layouts[5])
        sl.shapes.title.text = title
        sl.notes_slide.notes_text_frame.text = "Keep the original study limitations."
        return sl

    def box(sl, text):
        sh = sl.shapes.add_textbox(Inches(0.75), Inches(2), Inches(5.8), Inches(2.5))
        sh.text = text
        return sh

    sl = page("Recovery by method")
    t = box(sl, "")
    para = t.text_frame.paragraphs[0]
    for words, bold in [("Recovery ", False), ("91.", True), ("2%", True), (" at baseline", False)]:
        r = para.add_run()
        r.text = words
        r.font.bold = bold
        r.font.size = Pt(21)
    para.runs[-1].hyperlink.address = "https://example.org/figure"
    im = sl.shapes.add_picture(str(inp / "source.png"), Inches(7), Inches(2), Inches(4))
    sl = page("Independent measurements")
    tb = sl.shapes.add_table(3, 2, Inches(0.8), Inches(2), Inches(4), Inches(2))
    for j, row in enumerate([["Method", "Yield"], ["Control", "61%"], ["New", "83%"]]):
        for k, val in enumerate(row):
            tb.table.cell(j, k).text = val
    data = CategoryChartData()
    data.categories = ["A", "B"]
    data.add_series("Rate", [61, 83])
    gf = sl.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(5.7), Inches(1.8), Inches(6), Inches(4), data
    )
    gf.chart.has_title = True
    gf.chart.chart_title.text_frame.text = "Yield (%)"
    sl = page("Scale-up remains untested")
    note = box(sl, "Do not extrapolate beyond this sample.")
    note.text_frame.word_wrap = True
    sl.shapes.add_picture(str(inp / "source.png"), Inches(7), Inches(2), Inches(4))
    deck.save(str(inp / "starting.pptx"))
    if not editor:
        template = Presentation()
        template.slide_width = Inches(10)
        template.slide_height = Inches(7.5)
        template.slides.add_slide(template.slide_layouts[0]).shapes.title.text = "Remove sample"
        template.slide_layouts[3].name = "Study comparison"
        template.save(str(inp / "template.pptx"))
    (inp / "source.md").write_text(
        "# Update\nRecovery 93.6% at baseline. New yield 85%.\n", encoding="utf8"
    )
    (inp / "chart.csv").write_text("Method,Rate\nA,61\nB,85\n", encoding="utf8")
    contract = {
        "type": "object",
        "additionalProperties": False,
        "required": ["case_id", "status", "pptx_file", "actual_slide_count"],
        "properties": {
            "case_id": {"type": "string"},
            "status": {"enum": ["partial", "completed"]},
            "pptx_file": {"type": "string", "const": "final.pptx"},
            "actual_slide_count": {"type": "integer"},
        },
    }
    (inp / "case.json").write_text(
        json.dumps(dict(case_id="LOCAL", output_contract=contract)), encoding="utf8"
    )
    spec = {
        "slide_count_target": 3,
        "starting_deck_rel": "starting.pptx",
        "deck_title": "Recovery",
        "audience": "Researchers",
    }
    if editor:
        anchor = [
            dict(
                source_rel="source.md",
                locator="Update",
                quote="Recovery 93.6% at baseline. New yield 85%.",
            )
        ]
        spec.update(
            mode="edit_existing",
            slides=[
                dict(
                    slide_number=1,
                    edit_reason="Update observed rate and source image",
                    source_anchors=anchor,
                    patches=[
                        dict(shape_id=t.shape_id, old="91.2%", new="93.6%"),
                        dict(shape_id=im.shape_id, operation="replace_image", image_rel="revision.png"),
                    ],
                ),
                dict(
                    slide_number=2,
                    edit_reason="Reconcile native table with the new series",
                    source_anchors=anchor,
                    patches=[
                        dict(
                            shape_id=tb.shape_id,
                            operation="replace_cell",
                            cell=[2, 1],
                            old="83%",
                            new="85%",
                        )
                    ],
                    chart=dict(
                        shape_id=gf.shape_id,
                        source_rel="chart.csv",
                        category="Method",
                        series=["Rate"],
                        expected_labels=["A", "B"],
                    ),
                ),
            ],
        )
    else:
        spec.update(
            mode="from_template",
            template_rel="template.pptx",
            slides=[
                dict(
                    source_slide=1,
                    layout_index=3,
                    layout_name="Study comparison",
                    slots=[dict(shape_id=t.shape_id, idx=1), dict(shape_id=im.shape_id, idx=2)],
                ),
                dict(source_slide=2, layout_index=3),
                dict(source_slide=3, layout_index=3),
            ],
        )
    return spec


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if root.exists() and any(root.iterdir()):
        raise SystemExit("Choose an empty demo folder")
    spec = create(root / "input", False)
    (root / "work").mkdir(exist_ok=True)
    (root / "work" / "deck-spec.json").write_text(
        json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
