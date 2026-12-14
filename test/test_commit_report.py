import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ReportTest(unittest.TestCase):
    def test_hook_writes_replayable_reports_and_preserves_existing_hook(self):
        script = Path(__file__).resolve().parents[1] / "pilot/commit-report.py"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                return subprocess.check_output(["git", "-C", repo, *args], stderr=subprocess.PIPE).strip()

            git("init", "-q")
            git("config", "core.hooksPath", str(repo / ".git/hooks"))
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            cmd = [sys.executable, script, repo, "--scope", "src"]
            subprocess.run([*cmd, "--install"], check=True, capture_output=True)
            self.assertNotEqual(subprocess.run([*cmd, "--install"], capture_output=True).returncode, 0)
            (repo / "src").mkdir()
            for idx, body in enumerate(["if(a) x();", "if(a){while(b){if(c) x();}}", "if(a) x();"]):
                (repo / "src/a.ts").write_text("export function f(){" + body + "}")
                git("add", "src")
                git("-c", "commit.gpgsign=false", "commit", "-qm", f"change {idx}")
                head = git("rev-parse", "HEAD").decode()
                report = (repo / ".git/harness-reports/nesting-v2" / (head + ".md")).read_bytes()
                self.assertEqual(report, subprocess.check_output([*cmd, "--ref", head]))
                self.assertIn([b"Initial commit", "nesting 1 → 3".encode(), b"No nesting advisories"][idx], report)
                self.assertIn([b"not scored", b"Matched, this commit: 0.0% (0/1)",
                               b"Matched, this commit: 100.0% (1/1)"][idx], report)
