import tempfile, sys, os, io, csv, json, unittest, contextlib
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipeline_engine as m


class Fields(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.inp = self.root / "in"
        self.inp.mkdir()
        self.out = self.root / "out"
        (self.inp / "a.csv").write_text("id,mass,q\na,2,4\nb,4,6\nc,,8\nd,9,X\n", encoding="utf8")
        (self.inp / "b.csv").write_text("id,z\na,3\nb,4\nc,7\nd,8\n", encoding="utf8")

    def rows(self, name):
        with (self.out / name).open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    def execute(self, steps, analyses=None, strict="0"):
        spec = dict(
            primary_source={"file": "a.csv"},
            units={"mass": "g", "q": "s"},
            cleaning_steps=steps,
            analyses=analyses or [dict(id="D", type="describe", columns=["mass", "q"])],
        )
        p = self.root / "spec.json"
        p.write_text(json.dumps(spec), encoding="utf8")
        args = [
            "pipeline_engine.py",
            "run",
            "--input",
            str(self.inp),
            "--spec",
            str(p),
            "--work",
            str(self.root / "work"),
            "--output",
            str(self.out),
        ]
        if analyses:
            (self.root / "template.md").write_text(
                "Mean mass {{D.y.mean:.2f}} g (n={{D.y.n}})", encoding="utf8"
            )
            args += ["--report-template", str(self.root / "template.md")]
        with (
            patch.object(sys, "argv", args),
            patch.dict(os.environ, PIPELINE_STRICT=strict),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = m.main()
        val = json.loads((self.out / "validation.json").read_text(encoding="utf8"))
        return code, val

    def test_field_provenance_and_counts(self):
        rc, v = self.execute(
            [
                dict(op="rename_columns", mapping={"mass": "y"}),
                dict(op="left_join", file="b.csv", on=["id"], columns=["z"], units={"z": "mg"}),
                dict(op="derive_column", column="kg", expr="y / 1000", unit="kg"),
            ],
            [dict(id="D", type="describe", columns=["y", "q", "z", "kg"])],
        )
        self.assertTrue(v["valid"], v)
        fields = {r["column"]: r for r in self.rows("data-dictionary.csv")}
        self.assertEqual([fields[k]["unit"] for k in ("y", "z", "kg")], ["g", "mg", "kg"])
        self.assertEqual((fields["y"]["origin_field"], fields["z"]["source"]), ("mass", "b.csv"))
        by = {r["field"]: r for r in self.rows("descriptive-summary.csv")}
        self.assertEqual(
            (by["q"]["invalid_numeric"], by["q"]["missing"], by["y"]["missing"]), ("1", "0", "1")
        )
        mean, n = self.rows("report-bindings.csv")
        self.assertEqual((mean["n"], mean["unit"], mean["display"], n["unit"]), ("3", "g", "5.00", ""))

    def test_strict_defaults(self):
        step = dict(op="drop_key_duplicates", columns=["undefined"])
        for flag in ("0", "1"):
            code, v = self.execute([step], strict=flag)
            self.assertEqual(code, int(flag))
            self.assertFalse(v["valid"])
            self.assertFalse(json.loads((self.out / "run-manifest.json").read_text())["complete"])

    def test_unavailable_field(self):
        rc, v = self.execute([], analyses=[dict(id="D", type="describe", columns=["mass", "wrong"])])
        self.assertFalse(v["valid"])


if __name__ == "__main__":
    unittest.main()
