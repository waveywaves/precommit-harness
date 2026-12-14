"""Build a local SQLite baseline from committed TypeScript history (no checkout)."""

import argparse
import os
import sqlite3
import subprocess
import sys
from itertools import combinations
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("ref", help="Explicit commit or branch, e.g. origin/main")
    parser.add_argument("database", type=Path, help="New output file; never overwritten")
    parser.add_argument("--root", action="append", default=[], help="Source directory; repeatable")
    args = parser.parse_args()

    def git(*command):
        return subprocess.check_output(["git", "--no-replace-objects", "--no-lazy-fetch", "-C", args.repo, *command])

    head = git("rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}").decode().strip()
    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        parser.error("Use a full-history clone; shallow boundaries distort touch counts.")
    files = {}
    for row in git("ls-tree", "-rlz", head, "--", *args.root).split(b"\0"):
        if not row:
            continue
        header, raw_path = row.split(b"\t", 1)
        path = raw_path.decode()
        mode, _, _, size = header.split()
        if (mode in (b"100644", b"100755") and path.endswith((".ts", ".tsx"))
                and not path.endswith((".d.ts", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"))
                and not set(path.split("/")) & {"_generated", "node_modules", "__tests__", "vendor"}):
            files[path] = int(size)

    history = git("rev-list", "--first-parent", "--parents", "-100", head).decode().splitlines()
    # Exclusive creation avoids replacing a previous snapshot; default to owner-only access.
    os.close(os.open(args.database, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    db = None
    history_cache = None
    try:
        if directory := os.environ.get("HARNESS_PILOT_CACHE"):
            history_cache = sqlite3.connect(Path(directory) / "history-v1.sqlite", timeout=15)
            history_cache.execute("CREATE TABLE IF NOT EXISTS changes (id TEXT UNIQUE, paths BLOB)")
        hits = 0
        db = sqlite3.connect(args.database)
        db.executescript("""
            CREATE TABLE baseline (head TEXT, oldest TEXT, commits INTEGER);
            CREATE TABLE file (path TEXT PRIMARY KEY, bytes INTEGER) WITHOUT ROWID;
            CREATE TABLE touch (sha TEXT, path TEXT, PRIMARY KEY (sha,path)) WITHOUT ROWID;
            CREATE TABLE cochange (a TEXT, b TEXT, support INTEGER, PRIMARY KEY (a,b)) WITHOUT ROWID;
        """)
        db.execute("INSERT INTO baseline VALUES (?,?,?)", (head, history[-1].split()[0], len(history)))
        db.executemany("INSERT INTO file VALUES (?,?)", files.items())
        for record in history:
            sha, *parents = record.split()
            revisions = [parents[0], sha] if parents else ["--root", sha]
            key = " ".join([sha, *parents[:1]])
            cached = history_cache and history_cache.execute("SELECT paths FROM changes WHERE id=?", (key,)).fetchone()
            if cached:
                hits += 1
                raw = cached[0]
            else:
                raw = git("diff-tree", "-r", "--no-renames", "--no-commit-id", "--name-only",
                          "-z", *revisions, "--")
                if history_cache and len(raw) <= 65536:
                    history_cache.execute("INSERT OR IGNORE INTO changes VALUES (?,?)", (key, raw))
            paths = raw.decode().split("\0")
            changed = sorted(files.keys() & set(paths))
            db.executemany("INSERT INTO touch VALUES (?,?)", ((sha, p) for p in changed))
            # Broad commits are weak evidence of coupling; count at most 20 total paths.
            if len(paths) - 1 <= 20:
                db.executemany("""INSERT INTO cochange VALUES (?,?,1) ON CONFLICT(a,b)
                                  DO UPDATE SET support=support+1""", combinations(changed, 2))
        db.commit()
        if history_cache:
            history_cache.execute("DELETE FROM changes WHERE rowid IN (SELECT rowid FROM changes ORDER BY rowid DESC LIMIT -1 OFFSET 256)")
            history_cache.commit()
            print(f"History cache: {hits} hit, {len(history)-hits} miss", file=sys.stderr)
        print(f"{head[:12]}: {len(files)} source files; {len(history)} first-parent commits")
        print("Most touched (commits, current bytes, path):")
        for row in db.execute("""SELECT count(*), bytes, path FROM touch JOIN file USING(path)
                                 GROUP BY path ORDER BY 1 DESC, 2 DESC, path LIMIT 5"""):
            print(*row, sep="\t")
        print("Most frequent pairs in small commits (commits, paths; minimum support 3):")
        for row in db.execute("SELECT support,a,b FROM cochange WHERE support>=3 ORDER BY 1 DESC,a,b LIMIT 5"):
            print(*row, sep="\t")
    except BaseException:
        if db:
            db.close()
        args.database.unlink()
        raise
    finally:
        if history_cache:
            history_cache.close()
        if db:
            db.close()


if __name__ == "__main__":
    main()
