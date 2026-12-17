#!/usr/bin/env python3
"""demo_e2e.py on a fresh clone (no node/fnn-cli) — judge cold path.

The script is copied to a temp dir so a maintainer's private node/
stack can never leak in: a judge cloning the public repo has no
node/fnn-cli, and the script must say so plainly and exit 2 instead
of dying with a traceback. Run from the repo root:

    python3 -m unittest discover -s tests -v
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class DemoE2EColdTests(unittest.TestCase):
    def test_cold_clone_exits_2_friendly(self):
        for args in ((), ("--check",)):
            with self.subTest(args=args), \
                    tempfile.TemporaryDirectory() as td:
                script = Path(td) / "demo_e2e.py"
                shutil.copy(ROOT / "demo_e2e.py", script)
                p = subprocess.run([sys.executable, str(script), *args],
                                   capture_output=True, text=True,
                                   timeout=30, cwd=td)
                out = p.stdout + p.stderr
                self.assertEqual(p.returncode, 2, out)
                self.assertIn("fnn-cli not found", out)
                self.assertIn("unittest discover", out)
                self.assertNotIn("Traceback", out)
                if "--check" in args:
                    # --check is read-only: no evidence log written.
                    self.assertFalse(
                        (Path(td) / "demo-evidence.log").exists())
        # Cold-judge pack path: the §2 pre-flight and §3 step table must
        # not send a post-merge judge to a pre-merge stack branch (that
        # checkout rolls back to the stale 34-test head, §5 historical).
        pack = (ROOT / "docs" / "SUBMISSION-PACK.md").read_text()
        preflight = pack.split("### Pre-flight")[1].split("### Track A")[0]
        judge_steps = pack.split("## 3.")[1].split("## 4.")[0]
        self.assertNotIn("git checkout judge-walk-validation-fixes",
                         preflight)
        self.assertNotIn("git checkout judge-walk-validation-fixes",
                         judge_steps)


if __name__ == "__main__":
    unittest.main()
