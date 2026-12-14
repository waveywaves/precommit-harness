"""Print a deterministic Markdown report for one commit; optionally save it locally."""

import argparse
import html
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPORT_VERSION = 2


def code(text):
    return "<code>" + html.escape(text).replace("\n", "&#10;").replace("\r", "&#13;") + "</code>"


def render(head, parent, scope, review, problem=None):
    rows = [f"# Commit review · nesting/v{REPORT_VERSION}", "", f"Commit: `{head}`",
            f"First parent: `{parent}`" if parent else "First parent: none",
            "Scope: " + ", ".join(map(code, scope)), ""]
    if review is None:
        return "\n".join(rows + [f"**Not evaluated.** {problem}", "Nesting budget score: not scored.", ""])
    findings = sorted(review["findings"], key=lambda f: (f["path"], f["line"], f["name"]))
    status = (f"{len(findings)} {'advisory' if len(findings) == 1 else 'advisories'}"
              if findings else "No nesting advisories")
    score = review["nestingScore"]
    def value(group):
        if group["percent"] is None:
            return "not scored (0 eligible)"
        return f"{group['percent']:.1f}% ({group['within']}/{group['total']})"

    rows += [f"**{status}.** Informational; does not block commits.", "",
             f"## Nesting budget score · {score['version']}", "",
             f"Share of measured functions with maximum nesting below {score['deepAt']} (higher is better).",
             f"- Matched, first parent: {value(score['matchedBase'])}",
             f"- Matched, this commit: {value(score['matchedHead'])}",
             f"- New or renamed, this commit only: {value(score['unmatchedHead'])}", "",
             f"Coverage: {review['files']} eligible TS/TSX file(s); "
             f"{review['changedMatchedFunctions']} changed matched function(s); "
             f"{review['unmatchedHeadFunctions']} unmatched function(s).",
             f"History: {review['historyWindow']} first-parent commits ending at the base.", "",
             "## Findings", ""]
    for f in findings:
        change = (f"nesting {f['before']} → {f['after']}" if f['before'] is not None else
                  f"nesting {f['after']} (new or renamed; no measured increase)")
        activity = (f"{f['priorFileTouches']} prior file touches" if f['priorFileTouches'] is not None
                    else "no baseline for this path")
        rows.append(f"- {code(f['path'] + ':' + str(f['line']))} — {code(f['name'])}: {change}; {activity}.")
    if not findings:
        rows.append("None under this rule.")
    rows += ["", "Rule: flag increased or unmatched control-flow nesting at depth 3 or greater. "
             "File activity is context, not evidence of a defect.", ""]
    return "\n".join(rows)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", type=Path)
    cli.add_argument("--ref", default="HEAD")
    cli.add_argument("--scope", nargs="+", default=["."])
    cli.add_argument("--save", action="store_true", help="Also write a private per-SHA Markdown file")
    cli.add_argument("--install", action="store_true", help="Install the local post-commit hook; never overwrite one")
    args = cli.parse_args()
    repo = args.repo.resolve()

    def git(*cmd):
        return subprocess.check_output(["git", "--no-replace-objects", "--no-lazy-fetch", "-C", repo, *cmd], text=True).strip()

    gitdir = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    if args.install:
        hook = Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks/post-commit"))
        if hook.parent.resolve() != gitdir.resolve() / "hooks":
            cli.error("Custom hooks path: install manually rather than changing a shared hook directory.")
        node = shutil.which("node")
        if not node:
            cli.error("Node is required before installing the hook.")
        command = [sys.executable, str(Path(__file__).resolve()), ".", "--save", "--scope", *args.scope]
        body = ("#!/bin/sh\n# precommit-harness: local commit report\n"
                f"PATH={shlex.quote(str(Path(node).parent))}:$PATH\nexport PATH\n"
                + shlex.join(command) + ' || echo "Commit recorded; harness review incomplete." >&2\n')
        hook.parent.mkdir(exist_ok=True)
        with hook.open("x") as handle:
            handle.write(body)
        hook.chmod(0o700)
        print(f"Installed {hook}")
        return 0

    head = git("rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}")
    # Read actual parents, not rev-list's view of a shallow boundary.
    parents = [line[7:] for line in git("cat-file", "commit", head).split("\n\n", 1)[0].splitlines()
               if line.startswith("parent ")]
    parent = parents[0] if parents else None
    review = None
    problem = "Initial commit; this delta rule requires a parent."
    status = 0
    if parent:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db = str(Path(tmp) / "base.sqlite")
                cache = gitdir / "harness-cache"
                cache.mkdir(mode=0o700, exist_ok=True)
                env = {**os.environ, "HARNESS_PILOT_CACHE": str(cache)}
                roots = [value for root in args.scope for value in ("--root", root)]
                subprocess.run([sys.executable, HERE.parent / "scripts/history-baseline.py", repo, parent,
                                db, *roots], stdout=subprocess.DEVNULL, check=True, env=env)
                review = json.loads(subprocess.check_output(
                    ["node", HERE / "review.mjs", repo, parent, head, db, *args.scope], text=True, env=env))
        except (subprocess.CalledProcessError, OSError, ValueError) as error:
            print(error, file=sys.stderr)
            problem, status = "Analysis incomplete; see command diagnostics and rerun.", 2
    report = render(head, parent, args.scope, review, problem)
    if args.save:
        directory = gitdir / "harness-reports" / f"nesting-v{REPORT_VERSION}"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / (head + ".md")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as tmp:
            tmp.write(report)
        os.replace(tmp.name, path)
        print(f"Report: {path}", file=sys.stderr)
    sys.stdout.buffer.write(report.encode("utf-8"))
    return status


if __name__ == "__main__":
    sys.exit(main())
