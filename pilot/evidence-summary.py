"""Render a harness-pr-evidence/v1 packet on stdin as a model-free CI summary."""

import html
import json
import sys


def code(value):
    text = str(value).replace("\r", "\\r").replace("\n", "\\n")
    return f"<code>{html.escape(text)}</code>"


def score(group):
    if group["total"] == 0:
        return "not scored (0 eligible)"
    return f"{group['percent']:.1f}% ({group['within']}/{group['total']})"


def render(p):
    if p["schema"] != "harness-pr-evidence/v1":
        raise ValueError("Unsupported evidence format")
    s = p["nestingScore"]
    lines = ["## Repository evidence · deterministic", "",
             f"{code(p['base'][:12])} → {code(p['head'][:12])} · "
             f"{p['eligibleChangedTsFiles']} eligible changed TS/TSX files · "
             f"{p['historyFirstParentCommits']} prior commits", "",
             f"**Nesting budget** (maximum depth below {s['deepAt']}; higher is better)",
             f"- Same changed functions: {score(s['matchedBase'])} → {score(s['matchedHead'])}",
             f"- New or renamed functions: {score(s['unmatchedHead'])}", ""]
    for key, title in [("nestingFindings", "Nesting advisories"),
                       ("changedFileActivity", "Prior file activity"),
                       ("checkCompanions", "Untouched files to check")]:
        lines += [f"**{title}** ({len(p[key])} shown of {p['totalCandidates'][key]})", ""]
        for row in p[key]:
            path = code(row["path"])
            if key == "nestingFindings":
                previous = "unmatched" if row["before"] is None else row["before"]
                lines.append(f"- {path}:{row['line']} · {code(row['name'])} · depth {previous} → {row['after']}")
            elif key == "changedFileActivity":
                lines.append(f"- {path} · {row['priorTouches']} touches; example {code(row['exampleCommit'][:12])}")
            else:
                lines.append(f"- {path} and {code(row['untouchedCompanion'])} changed together in "
                             f"{row['priorSmallCommitsTogether']} small commits.")
        if not p[key]:
            lines.append("None shown.")
        lines.append("")
    lines.append("History is context, not proof of a defect. This report uses 0 model calls and 0 model tokens.")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(json.load(sys.stdin)))
