import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class BaselineTest(unittest.TestCase):
    def test_snapshot_and_bulk_commit_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()

            def git(*args):
                return subprocess.check_output(["git", "-C", repo, *args])

            git("init", "-q", "-b", "main")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            for i in range(3):
                for path in ["a.ts", "b.tsx", "a.test.ts"]:
                    (repo / path).write_text(str(i))
                if i == 1:
                    for n in range(21):
                        (repo / f"{n}.txt").touch()
                git("add", ".")
                git("-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")
            (repo / "a.ts").write_text("uncommitted content")
            db = root / "memory.sqlite"
            script = Path(__file__).resolve().parents[1] / "scripts/history-baseline.py"
            command = [sys.executable, script, repo, "main", db]
            subprocess.run(command, check=True, capture_output=True)
            with sqlite3.connect(db) as con:
                self.assertEqual(con.execute("SELECT * FROM file ORDER BY path").fetchall(),
                                 [("a.ts", 1), ("b.tsx", 1)])
                self.assertEqual(con.execute("SELECT count(*) FROM touch").fetchone(), (6,))
                self.assertEqual(con.execute("SELECT * FROM cochange").fetchall(), [("a.ts", "b.tsx", 2)])
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
