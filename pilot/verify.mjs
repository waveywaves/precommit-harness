import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const repo = mkdtempSync(join(tmpdir(), "nesting-check-"));
const db = join(repo, "baseline.sqlite");
const runner = fileURLToPath(new URL("review.mjs", import.meta.url));
const indexer = fileURLToPath(new URL("../scripts/history-baseline.py", import.meta.url));
function git(...args) {
  return execFileSync("git", ["-C", repo, ...args], { encoding: "utf8" }).trim();
}
function commit(body) {
  writeFileSync(join(repo, "api.ts"), `export const route = wrap({handler: () => {${body}}});`);
  git("add", "api.ts");
  git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
      "-c", "commit.gpgsign=false", "commit", "-qm", "fixture");
  return git("rev-parse", "HEAD");
}
function run(base, head, env = process.env) {
  return spawnSync(process.execPath, [runner, repo, base, head, db, "api.ts"], { encoding: "utf8", env });
}
try {
  git("init", "-q");
  const flat = "if(a) x(); else if(b) y(); else if(c) z();";
  const base = commit(flat);
  execFileSync("python3", [indexer, repo, base, db]);
  const nested = commit("if(a){while(b){if(c) x();}}");
  const regression = run(base, nested);
  assert.equal(regression.status, 0, regression.stderr);
  assert.deepEqual(JSON.parse(regression.stdout).nestingScore, {
    version: "nesting-budget/v1", deepAt: 3,
    matchedBase: { within: 1, total: 1, percent: 100 },
    matchedHead: { within: 0, total: 1, percent: 0 },
    unmatchedHead: { within: 0, total: 0, percent: null }
  });
  assert.deepEqual(JSON.parse(regression.stdout).findings, [{
    path: "api.ts", line: 1, name: "route.handler", before: 1, after: 3, priorFileTouches: 1
  }]);
  const fixed = commit(flat + "[1].map(() => {if(a){if(b){if(c) x();}}});");
  const clear = run(base, fixed);
  assert.equal(clear.status, 0, clear.stderr);
  assert.deepEqual(JSON.parse(clear.stdout).findings, []);
  const stale = run(nested, fixed);
  assert.equal(stale.status, 2);
  assert.match(stale.stderr, /Wrong baseline/);
  writeFileSync(join(repo, "api.ts"), `export const route = wrap({handler: () => {if(a){while(b){if(c) x();}}}});
export function shallow(){return 1;}
export function flat(){return 2;}
export function deep(){if(a){if(b){if(c) x();}}}`);
  git("add", "api.ts");
  git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
      "-c", "commit.gpgsign=false", "commit", "-qm", "new cohort");
  const mixed = run(base, git("rev-parse", "HEAD"));
  assert.equal(mixed.status, 0, mixed.stderr);
  const { matchedHead, unmatchedHead } = JSON.parse(mixed.stdout).nestingScore;
  assert.deepEqual(matchedHead, { within: 0, total: 1, percent: 0 });
  assert.deepEqual(unmatchedHead, { within: 2, total: 3, percent: 66.7 });
  const dir = join(repo, ".git", "cache-fixture");
  mkdirSync(dir);
  const env = { ...process.env, HARNESS_PILOT_CACHE: dir };
  for (const expected of ["0 hit, 2 miss", "2 hit, 0 miss"]) {
    const replay = run(base, nested, env);
    assert.equal(replay.stdout, regression.stdout);
    assert.ok(replay.stderr.includes(expected), replay.stderr);
  }
  const newHead = run(base, fixed, env);
  assert.equal(newHead.stdout, clear.stdout);
  assert.match(newHead.stderr, /1 hit, 1 miss/);
  // Three small prior commits changed all three files. This PR touches one
  // companion outside the review scope; only the untouched one is a useful hint.
  let historyBase;
  for (const n of [1, 2, 3]) {
    for (const file of ["related.ts", "already-touched.ts"]) writeFileSync(join(repo, file), `export const n=${n};`);
    git("add", "related.ts", "already-touched.ts");
    historyBase = commit(`return ${n};`);
  }
  const historyDb = join(repo, "history.sqlite");
  execFileSync("python3", [indexer, repo, historyBase, historyDb]);
  writeFileSync(join(repo, "already-touched.ts"), "export const n=4;");
  git("add", "already-touched.ts");
  const head = commit("if(a){if(b){if(c)x();}} /*private source sentinel*/");
  const packetArgs = [runner, "--pr-agent-evidence", repo, historyBase, head, historyDb, "api.ts"];
  const wire = execFileSync(process.execPath, packetArgs);
  assert.deepEqual(wire, execFileSync(process.execPath, packetArgs));
  const packet = JSON.parse(wire);
  assert.equal(packet.base, historyBase);
  assert.deepEqual(packet.checkCompanions, [{path: "api.ts", untouchedCompanion: "related.ts", priorSmallCommitsTogether: 3}]);
  assert.equal(packet.nestingFindings[0].after, 3);
  assert.ok(!wire.includes("private source sentinel"));
  assert.ok(wire.length <= 6000);
  const renderer = fileURLToPath(new URL("evidence-summary.py", import.meta.url));
  const markdown = execFileSync("python3", [renderer], {input: wire});
  assert.deepEqual(markdown, execFileSync("python3", [renderer], {input: wire}));
  assert.ok(markdown.includes("100.0% (1/1) → 0.0% (0/1)"));
  assert.ok(markdown.includes("not scored (0 eligible)"));
  assert.ok(markdown.includes("<code>related.ts</code> changed together in 3 small commits"));
  console.log("PASS: regression reported, revised patch clears, stale memory rejected");
} finally {
  rmSync(repo, { recursive: true, force: true });
}
