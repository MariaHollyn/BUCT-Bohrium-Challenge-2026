"""Exercise repeat builds without relying on any scientific domain engine."""

from pathlib import Path
import sys, tempfile, unittest, subprocess, json, io, contextlib
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import core_guardrails as core


class DeliveryChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "input"
        self.src.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()
        self.case = self.root / "case.json"
        self.spec = self.root / "plan.json"
        self.spec.write_text("{}", encoding="utf8")
        self.set_case()
        self.doc = self.src / "x.csv"
        self.doc.write_text("a,b\n3,5\n", encoding="utf8")
        self.args = SimpleNamespace(
            command="build",
            work=self.root / "work",
            input=self.src,
            output=self.out,
            case=self.case,
            spec=self.spec,
            strict=True,
        )

    def set_case(self, required=()):
        core.write_json_lf(
            self.case, dict(case_id="demo", output_contract={"required_files": list(required)})
        )

    def execute(self, artifact=True):
        def build(args):
            core.write_json_lf(self.out / "result.json", dict(case_id="demo", status="completed"))
            if args.command == "init":
                return 0
            core.write_json_lf(self.out / "validation.json", dict(passed=True, status="PASS"))
            if artifact:
                core.write_text_lf(self.out / "test.csv", "result\n100\n")
            return 0

        with contextlib.redirect_stdout(io.StringIO()):
            return core.run_checked(self.args, build)

    def verify(self):
        return subprocess.run(
            [sys.executable, "-B", self.out / "verify_delivery.py", "--input-dir", self.src],
            capture_output=True,
        ).returncode

    def manifest(self):
        return json.loads((self.out / "run-manifest.json").read_text(encoding="utf8"))

    def test_provided_plus_generated(self):
        self.set_case([dict(path="/app/output/test.csv"), "note.md"])
        (self.out / "note.md").write_text("Trial", encoding="utf8")
        for i in range(2):
            self.assertEqual(self.execute(), 0)
            self.assertEqual(self.verify(), 0)
            self.assertIn("note.md", self.manifest()["provided"])
        self.assertNotEqual(self.execute(False), 0)
        self.assertNotIn("test.csv", self.manifest()["outputs"])
        self.assertNotEqual(self.verify(), 0)

    def test_repeat_init_and_incomplete_outputs(self):
        self.assertEqual(self.execute(), 0)
        self.args.command = "init"
        self.assertEqual(self.execute(), 0)
        self.assertFalse(self.manifest()["complete"])
        self.assertNotEqual(self.verify(), 0)
        self.args.command = "build"
        self.assertEqual(self.execute(), 0)
        self.assertEqual(self.verify(), 0)
        self.doc.write_text("a,b\n9,9\n", encoding="utf8")
        self.assertNotEqual(self.verify(), 0)
        self.assertNotEqual(self.execute(), 0)

    def test_external_case_and_mutation(self):
        self.args.command = "init"
        self.assertEqual(self.execute(), 0)
        self.args.command = "build"
        self.set_case(["test.csv"])
        self.assertNotEqual(self.execute(), 0)
        self.args.command = "init"
        self.assertEqual(self.execute(), 0)
        self.args.command = "build"
        self.assertEqual(self.execute(), 0)
        (self.out / "test.csv").write_text("new", encoding="utf8")
        self.assertNotEqual(self.verify(), 0)

    def test_new_source_or_wrong_case(self):
        self.assertEqual(self.execute(), 0)
        later = self.src / "later.csv"
        later.write_text("x\n2\n", encoding="utf8")
        self.assertNotEqual(self.verify(), 0)
        later.unlink()
        self.assertEqual(self.verify(), 0)
        core.write_json_lf(self.spec, dict(case_id="other"))
        self.assertNotEqual(self.execute(), 0)
        self.assertFalse(self.manifest()["complete"])

    def test_changed_material_index(self):
        self.args.work.mkdir()
        self.args.index = self.args.work / "material-index.json"
        core.write_json_lf(self.args.index, dict(case_id="demo"))
        self.args.command = "init"
        self.assertEqual(self.execute(), 0)
        self.args.command = "build"
        self.assertEqual(self.execute(), 0)
        core.write_json_lf(self.args.index, dict(case_id="demo", sources=[]))
        self.assertNotEqual(self.execute(), 0)
        self.assertFalse(self.manifest()["complete"])

    def test_missing_and_empty(self):
        for file in ("", "old.pdf", "chart_old.png", "note.md"):
            self.set_case([file])
            if file:
                (self.out / file).write_bytes(b"old" if file != "note.md" else b"")
            self.assertNotEqual(self.execute(), 0)
            self.assertFalse(self.manifest()["complete"])


if __name__ == "__main__":
    unittest.main()
