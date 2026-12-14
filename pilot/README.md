# Offline TypeScript review pilot

Use this from the harness checkout on a local, full-history Git clone. It does not
check out, install from, or execute the reviewed project. Nothing here posts to a PR.
Requires Node 24, Python 3, Git with `--no-lazy-fetch`, and the pinned parser.

```sh
# One-time setup. Package download needs network unless already cached.
npm ci --prefix pilot --ignore-scripts
npm --prefix pilot run check

# Set REPO, BASE, HEAD to a local checkout and two locally available refs.
# For a historical merge, use the merge commit as HEAD and its first parent as BASE.
MERGE_BASE=$(git -C "$REPO" merge-base "$BASE" "$HEAD")
RUN=$(mktemp -d)
python3 scripts/history-baseline.py "$REPO" "$MERGE_BASE" "$RUN/memory.sqlite" \
  --root apps --root convex --root packages --root services
node pilot/review.mjs "$REPO" "$BASE" "$HEAD" "$RUN/memory.sqlite" \
  apps convex packages services > "$RUN/review.json"
```

Use the same source directories in both commands. Reuse a database for several
revisions of a PR if the merge base is unchanged. Otherwise generate a new one.
Keep the database and reports private; they contain repository paths and identifiers.
Temporary run directories can be removed after review.

**What a finding means:** maximum syntactic control-flow nesting increased and now
reaches at least three levels. An unmatched function (added or renamed) at that
depth is shown with `before: null`, not counted as a measured regression. `line`
is the first control statement reaching the peak on the head revision. `priorFileTouches`
is historical *file* activity, not evidence that the function caused bugs.

Coverage: modified or added `.ts`/`.tsx` files in the requested paths; named top-level
functions, function-valued variables, and named wrapper calls with inline `handler`
properties. Excludes declaration, test, spec, generated, and vendor paths as in the
baseline script. Counts `if`, loops, `switch`, and `catch`; an `else if` chain stays
at one level. Nested callbacks, class methods, ternaries and renamed-function matching
are out of scope. Empty findings mean **no advisory under this rule**, not “healthy PR.”

**Shadow trial:** apply to ten consecutive PRs, including quiet ones. Record coverage,
runtime, and one reviewer label per finding: actionable, intentional, or incorrect.
Keep nonzero exits for incomplete runs and keep findings advisory. Decide whether to
add a PR summary based on actual reviewer usefulness, not the number of warnings.

### Per-commit Markdown

After installing the parser, run these from the harness checkout:

```sh
# Preview or reproduce a report; use a full SHA for a permanent reference.
python3 pilot/commit-report.py "$REPO" --ref HEAD --scope apps convex packages services
# Optional: print and save the same report on local commits in this clone.
python3 pilot/commit-report.py "$REPO" --install --scope apps convex packages services
```

The `post-commit` hook compares the recorded commit to its first parent (also for
merges); it does not review unstaged files. Reports use the `nesting/v2` template,
fixed scope, locked parser and no timestamps or model calls. Replaying the same
SHA with the same tools and scope produces the same bytes. Root commits are marked
not evaluated. Failures are incomplete reviews, not clean reviews. The hook prints
the result synchronously after the commit and cannot veto it.

**Scoring contract (`nesting-budget/v1`):** count measured functions with maximum
control-flow nesting 0–2, divide by the number in the cohort, and multiply by 100.
Round to the nearest tenth (ties up); an empty cohort has no score. The matched
cohort contains the same path/name pairs with changed body text on both sides;
score those functions at the first parent and at the commit. Score unmatched head
functions separately, with no inferred prior value. Deleted functions aren't scored.
This is not a whole-repository health grade: different commits touch different
cohorts. A change from depth 3 to 5 stays over budget; the finding still shows
the regression even if the percentage stays flat. File activity and AI do not
affect the score. Change the metric version if the cohort, threshold, rounding,
or depth rules change.

Reports are local to the clone at `<common-git-dir>/harness-reports/nesting-v2/<SHA>.md`;
earlier v1 reports are left intact.
The transient history database is not retained. This is not a CI check or PR comment.
Installation refuses an existing hook or external hooks directory. The hook is shared
by the clone's linked worktrees and relies on the harness checkout staying in place.
To uninstall, remove only the `post-commit` hook bearing the `precommit-harness: local
commit report` marker. No repository settings or tracked files need to change.

### What the local hook reuses

The per-review baseline is still rebuilt for the exact base and scope. Two bounded
SQLite indexes under `<common-git-dir>/harness-cache` make that cheaper:

- `history-v1.sqlite`: changed path lists keyed by commit and first parent;
  up to 256 entries. Scope, touch counts, co-change and history window are
  applied again for each review, not copied from an older report.
- `functions-v1.sqlite`: named-function measurements keyed by blob ID, TS vs.
  TSX, parser version and analyzer code hash; up to 512 entries. Stores names,
  depths, lines and body digests, not source bodies. The score is recalculated.

Both skip individual entries above 64 KiB. Exact reruns and adjacent commits
can hit; genuinely new blobs must be parsed. Hit/miss counts go to stderr so
warm and cold score reports stay byte-identical. These caches are disposable
private local artifacts, not a published memory branch. The pilot never invokes
a model, so its hits save CPU and Git I/O, not model tokens.

### Let PR-Agent review with this evidence

PR-Agent is an alternative to the Pi review step, not a second reviewer.
After generating the merge-base SQLite snapshot as above, run:

```sh
node pilot/review.mjs --pr-agent-evidence "$REPO" "$BASE" "$HEAD" "$RUN/memory.sqlite" \
  apps convex packages services > "$RUN/harness-evidence.json"
```

The `harness-pr-evidence/v1` packet contains immutable base/head IDs, scope coverage,
the exact nesting scores, up to three prioritized nesting findings, three changed
files by prior touch count (each with an example commit), and three untouched
historical companions. A companion requires at least three co-changes in commits
of at most 20 paths. Counts are associations, not dependencies or proof of intent.
The packet is at most 6,000 UTF-8 bytes, omitting whole records rather than
truncating JSON. Candidate counts show when evidence was omitted. It includes
identifiers and paths, never source bodies, commit messages, model prompts, or
database contents wholesale. Only send it to a model approved for this repository.

No model is needed to publish a useful PR check. Render the same packet directly
in the Actions job summary and omit PR-Agent entirely:

```sh
python3 pilot/evidence-summary.py < "$RUN/harness-evidence.json" >> "$GITHUB_STEP_SUMMARY"
```

This prints the measured before/after score, bounded findings and historical
evidence with counts. It does not infer developer intent or propose generated fixes.

`pilot/funded-review.py` is the budget-aware, metrics-only GLM commenter. Run
it from a trusted revision after the evidence job. It requires `GH_TOKEN` with
PR-write permission, `OPENROUTER_API_KEY`,
`GITHUB_REPOSITORY`, `PR_NUMBER`, `BASE_SHA` (merge base), `HEAD_SHA` and `PACKET`.
No privacy variable is required. The commenter checks the precise model and
Fireworks endpoint against OpenRouter's ZDR list and requires `safety_retention`
to be explicitly false. Each inference request allows only that endpoint, denies
data collection, requests ZDR, and disables fallbacks. Only allowlisted numeric
measurements go into the prompt. File names, symbols, commit hashes, diff, PR
metadata and SQLite stay out; locations are added locally to the GitHub comment.
These provider controls cannot override an owner's separately enabled OpenRouter
workspace logging. This is an explanation of evidence, not the full-diff PR-Agent
review described in the standalone example below.

It checks the inference key's own limit without using a management key. A zero
remaining limit or confirmed provider 402 queues the PR with `glm-budget-pending`,
not a partial comment. Other failures are errors. The caller must schedule retries,
serialize the commenter per PR, and preserve read-only evidence generation when
inference is unavailable. Successful comments carry a bot-owned revision marker.

See `examples/pr-agent-memory.yml` for the Wiza-scoped, review-only OpenRouter
workflow. It builds the snapshot from trusted tooling and Git objects, then gives
PR-Agent **one file inside `GITHUB_WORKSPACE`** via `ARTIFACT_PATH` (equivalent to
the upstream wrapper's `artifact_path` input). The SQLite file stays under
`RUNNER_TEMP`; the subject checkout does not supply executable tooling. No Pi
call or second review. PR-Agent still reads the PR diff and may make multiple
model requests. Pi's review-result cache does not apply to PR-Agent.

To activate after releasing the bridge, set `HARNESS_REVISION` to the full SHA
containing these pilot files (**not** the existing `v1`), `OPENROUTER_MODEL` to
the provider/model ID and `OPENROUTER_API_KEY` as a secret. Copy the example to
the consuming repository's workflows **instead of** enabling the Pi review on the
same event. This pilot rebuilds from a 100-commit merge-base window, not a
persistent memory branch. An exact-base snapshot can be reused from trusted
storage; do not substitute a newer snapshot. Do not use `pull_request_target`.

For a ten-PR trial, label whether each **memory-backed comment** was actionable,
already obvious in the diff, or misleading. Compare against ordinary PR-Agent
reviews on similar changes; measure token usage separately. Do not promote a
frequent co-change or a model explanation to a blocking rule.
