"""The consolidated verifier must do more than check file existence."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import core_guardrails as core


class CombinedVerifier(unittest.TestCase):
    def test_domain_failure_and_tamper(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, out = root / "in", root / "out"
            inp.mkdir()
            out.mkdir()
            case, spec = inp / "case.json", root / "spec.json"
            core.write_json_lf(case, {"case_id": "test"})
            core.write_json_lf(spec, {})
            args = SimpleNamespace(input=inp, output=out, case=case, spec=spec,
                                   work=root / "work", strict=False, command="init")
            verifier = out / "verify_data_viz.py"

            def build(a):
                core.write_json_lf(out / "result.json", dict(case_id="test", status="completed"))
                if a.command != "init":
                    core.write_json_lf(out / "validation.json", dict(passed=True, status="PASS"))
                    core.write_text_lf(verifier, "print('domain mismatch')\nraise SystemExit(1)")
                return 0

            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(core.run_checked(args, build), 0)
                args.command = "build"
                self.assertEqual(core.run_checked(args, build), 0)
            report = root / "review.json"
            cmd = [sys.executable, "-B", out / "verify_delivery.py", "--input-dir", inp,
                   "--with-domain", "--report", report]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
            self.assertIn("domain mismatch", json.loads(report.read_text("utf8"))["domain"])
            verifier.write_text("print('modified')", encoding="utf8")
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
            self.assertFalse(json.loads(report.read_text("utf8"))["domain"])
