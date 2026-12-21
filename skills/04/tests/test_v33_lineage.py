"""Row reconciliation, sample selection, joins and relocatable replay."""

import csv, io, contextlib, sys, tempfile, json, unittest, subprocess
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipeline_engine as engine


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def rows(path):
    with path.open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.p = Path(td.name)
        self.i = self.p / "in"
        self.i.mkdir()
        self.o = self.p / "out"

    def execute(self, data, steps=(), analyses=None, tpl="", **opts):
        (self.i / "raw.csv").write_text(data, encoding="utf8")
        spec = dict(
            case_id="trial",
            primary_source={"file": "raw.csv"},
            cleaning_steps=list(steps),
            analyses=analyses or [dict(id="D", type="describe", columns=["y"])],
        )
        spec.update(opts)
        (self.p / "task.json").write_text(json.dumps(spec), encoding="utf8")
        argv = [
            "pipeline_engine.py",
            "run",
            "--spec",
            str(self.p / "task.json"),
            "--input",
            str(self.i),
            "--work",
            str(self.p / "work"),
            "--output",
            str(self.o),
        ]
        if tpl:
            (self.p / "report.md").write_text(tpl, encoding="utf8")
            argv += ["--report-template", str(self.p / "report.md")]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            rc = engine.main()
        return rc, read(self.o / "validation.json")

    def test_spearman_alias_preserves_primary_test_and_explicit_override(self):
        data = "x,y\n1,1\n2,4\n3,9\n4,16\n5,25\n"
        rank = dict(id="R", type="Spearman", x_col="x", y_col="y")
        override = dict(rank, id="P", primary_test="pearson")
        rc, v = self.execute(data, analyses=[rank, override])
        self.assertEqual(rc, 0, v)
        metrics = read(self.o / "metrics-registry.json")
        self.assertAlmostEqual(metrics["R.p_primary"], 2 / 120)
        self.assertEqual(metrics["R.p_primary"], metrics["R.p_spearman"])
        self.assertEqual(metrics["P.p_primary"], metrics["P.p_pearson"])
        self.assertEqual([r["recommended_test"] for r in rows(self.o / "analysis-samples.csv")],
                         ["spearman", "pearson"])

    def test_correlation_screening_is_a_result(self):
        import os

        with patch.dict(os.environ, {"PIPELINE_STRICT": "1"}):
            data = "x,y\n1,2\n2,4\n3,6\n4,8\n"
            mat = dict(id="M", type="corr_matrix", columns=["x", "y"])
            rc, v = self.execute(data, analyses=[mat])
            self.assertEqual(rc, 0, v)
            self.assertTrue(v["valid"])
            self.assertIn("x~y", v["findings"][0])
            self.assertIn("x~y", (self.o / "analysis-report.md").read_text(encoding="utf8"))
            self.assertEqual(read(self.o / "metrics-registry.json")["M.n_collinear_pairs"], 1)
            self.assertNotEqual(
                self.execute(data, analyses=[dict(mat, collinearity_threshold=1.1)])[0], 0
            )
            self.assertNotEqual(
                self.execute(data, [dict(op="drop_key_duplicates", columns=["absent"])])[0], 0
            )

    def test_sqlite_aliases_do_not_swallow_a_source_column(self):
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(self.i / "results.db")) as con:
            con.execute("CREATE TABLE observations(a INTEGER, b INTEGER, c INTEGER)")
            con.execute("INSERT INTO observations VALUES(3,7,11)")
            con.commit()
        data = "y\n0\n"
        query = "SELECT a AS x, b AS x, c AS x_2 FROM observations"
        source = dict(type="sqlite", file="results.db", sql=query)
        rc, v = self.execute(
            data,
            analyses=[dict(id="D", type="describe", columns=["x", "x_2", "x_3"])],
            primary_source=source,
        )
        self.assertFalse(v["valid"])
        self.assertEqual(rows(self.o / "cleaned_data.csv")[0], {"x": "3", "x_3": "7", "x_2": "11"})
        source = dict(type="sqlite", file="results.db", table_name="observations")
        rc, v = self.execute(
            data, analyses=[dict(id="D", type="describe", columns=["c"])], primary_source=source
        )
        self.assertTrue(v["valid"], v)
        self.assertEqual(read(self.o / "metrics-registry.json")["D.c.mean"], 11)

    def test_conflict_and_explicit_last_keep(self):
        data = "id,y\nA,3\nA,8\nB,7\nB,7\n,9\n"
        step = dict(op="drop_key_duplicates", columns=["id"])
        rc, v = self.execute(data, [step])
        self.assertEqual(rc, 0)
        self.assertFalse(v["valid"])
        self.assertEqual([r["y"] for r in rows(self.o / "cleaned_data.csv")], ["3", "8", "7", "9"])
        rc, v = self.execute(data, [dict(step, keep="last")])
        self.assertTrue(v["valid"], v)
        self.assertEqual([r["y"] for r in rows(self.o / "cleaned_data.csv")], ["8", "7", "9"])
        self.assertEqual(
            [r["clean_record"] for r in rows(self.o / "row-lineage.csv")], ["", "1", "", "2", "3"]
        )

    def test_no_unrequested_fallback(self):
        rc, v = self.execute(
            "x,y\n1,2\n2,5\n3,7\n",
            analyses=[
                dict(
                    id="A",
                    type="correlation",
                    x_col="x",
                    y_col="y",
                    exclude_flagged_outliers=True,
                    flag_col="qa",
                )
            ],
        )
        self.assertFalse(v["valid"])
        self.assertNotIn("A.p_primary", read(self.o / "metrics-registry.json"))
        self.assertEqual(rows(self.o / "analysis-samples.csv")[0]["error"], "missing_outlier_flag")
        self.assertFalse(read(self.o / "run-manifest.json")["complete"])

    def test_empty_subset_and_malformed_table(self):
        rc, v = self.execute("x,y\n1,2\n2,5\n", [dict(op="filter_range", column="y", min=50)])
        self.assertFalse(v["valid"])
        self.assertEqual(read(self.o / "metrics-registry.json")["n_rows_clean"], 0)
        for s in ("x,y\n1,2,3\n", "x,x\n1,2\n", "x,y\n1\n"):
            rc, v = self.execute(s)
            self.assertNotEqual(rc, 0)
            self.assertFalse(v["valid"])
            self.assertNotIn("cleaned_data.csv", read(self.o / "run-manifest.json")["outputs"])

    def test_ambiguous_field_and_no_partial_drop(self):
        rc, v = self.execute("A 1,A-1,y\n1,,2\n,2,5\n", [dict(op="drop_missing", columns=["A1", "A 1"])])
        self.assertFalse(v["valid"])
        self.assertEqual(len(rows(self.o / "cleaned_data.csv")), 2)
        self.assertTrue(any("ambiguous" in x for x in v["warnings"]))

    def test_join_audit_and_unit(self):
        (self.i / "labs.csv").write_text("id,c\na,3\nb,5\nd,7\n", encoding="utf8")
        join = dict(
            op="left_join",
            file="labs.csv",
            on=["id"],
            columns=["c"],
            allow_unmatched=True,
            units={"c": "mg"},
        )
        rc, v = self.execute("id,y\na,1\na,2\nb,3\nc,5\n", [join])
        self.assertTrue(v["valid"], v)
        j = read(self.o / "join-audit.json")[0]
        self.assertEqual(
            [j[k] for k in ("matched", "unmatched", "unused_right", "duplicate_left_keys")], [3, 1, 1, 1]
        )
        self.assertEqual(j["left_rows"], j["output_rows"])

    def test_binding_and_relocation(self):
        (self.i / "groups.csv").write_text("id,group\n1,X\n2,Y\n3,X\n", encoding="utf8")
        steps = [
            dict(op="mark_missing", tokens_by_column={"mass": ["-99"]}),
            dict(op="rename_columns", mapping={"mass": "y"}),
            dict(op="drop_missing", columns=["y"]),
            dict(op="derive_column", column="kg", expr="y / 1000", unit="kg"),
            dict(op="left_join", on=["id"], file="groups.csv", columns=["group"]),
        ]
        rc, v = self.execute(
            "id,mass\n1,2\n2,4\n3,-99\n",
            steps,
            tpl="Average {{D.y.mean:.2f}} g among {{D.y.n}} observations.",
            units={"mass": "g"},
        )
        self.assertTrue(v["valid"], v)
        self.assertEqual([r["display"] for r in rows(self.o / "report-bindings.csv")], ["3.00", "2"])
        here = self.o.rename(self.p / "portable archive")
        moved = self.i.rename(self.p / "new source")
        self.assertNotIn(str(self.p), (here / "reproduce_pipeline.py").read_text(encoding="utf8"))
        cmd = [
            sys.executable,
            "-B",
            str(here / "reproduce_pipeline.py"),
            "--work",
            str(self.p / "w2"),
            "--output",
            str(self.p / "o2"),
            "--input",
            str(moved),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        (moved / "groups.csv").write_text("id,group\n1,Z\n2,Y\n3,X\n", encoding="utf8")
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)

    def test_stale_absolute_path_loses_to_relative(self):
        other = self.p / "old.csv"
        other.write_text("y\n47\n", encoding="utf8")
        rc, v = self.execute("y\n2\n4\n", primary_source=dict(file="raw.csv", abs_path=str(other)))
        self.assertTrue(v["valid"])
        self.assertEqual(read(self.o / "metrics-registry.json")["D.y.mean"], 3)
        self.assertNotIn("abs_path", read(self.o / "pipeline-spec.snapshot.json")["primary_source"])

    def test_omitted_analysis_n_and_bad_format(self):
        rc, v = self.execute("x,y\n1,2\n2,3\n", tpl="{{D.y.mean:.400f}}")
        self.assertFalse(v["valid"])
        self.assertEqual(rows(self.o / "report-bindings.csv")[0]["status"], "unresolved")


if __name__ == "__main__":
    unittest.main()
