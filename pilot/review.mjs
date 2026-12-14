import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { extname, join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import ts from "typescript";
import { prAgentEvidence } from "./pr-agent-evidence.mjs";

const deepAt = 3;
const hash = value => createHash("sha256").update(value).digest("hex");

function score(within, total) {
  return { within, total, percent: total ? Math.round(1000 * within / total) / 10 : null };
}

// Measure named top-level functions and named wrapper calls with a handler property.
// Anonymous nested callbacks have their own control flow; don't charge it to the parent.
function functions(path, text) {
  const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true);
  if (file.parseDiagnostics.length) throw new Error(`Cannot parse ${path}; review incomplete`);
  const found = new Map();
  function measure(name, fn) {
    if (!fn?.body) return;
    let depth = 0;
    let peak = fn;
    function visit(node, level) {
      if (ts.isFunctionLike(node)) return;
      const branch = ts.isIfStatement(node) || ts.isIterationStatement(node, false) ||
        ts.isSwitchStatement(node) || ts.isCatchClause(node);
      const elseIf = ts.isIfStatement(node.parent) && node.parent.elseStatement === node && ts.isIfStatement(node);
      const next = level + Number(branch && !elseIf);
      if (next > depth) { depth = next; peak = node; }
      ts.forEachChild(node, child => visit(child, next));
    }
    visit(fn.body, 0);
    found.set(name, { depth, line: file.getLineAndCharacterOfPosition(peak.getStart(file)).line + 1,
      body: hash(fn.body.getText(file)) });
  }
  for (const s of file.statements) {
    if (ts.isFunctionDeclaration(s) && s.name) measure(s.name.text, s);
    if (!ts.isVariableStatement(s)) continue;
    for (const decl of s.declarationList.declarations) {
      if (!ts.isIdentifier(decl.name) || !decl.initializer) continue;
      const init = decl.initializer;
      if (ts.isArrowFunction(init) || ts.isFunctionExpression(init)) measure(decl.name.text, init);
      if (!ts.isCallExpression(init)) continue;
      for (const arg of init.arguments.filter(ts.isObjectLiteralExpression)) {
        for (const p of arg.properties) {
          if (p.name?.getText(file) !== "handler") continue;
          const fn = ts.isMethodDeclaration(p) ? p : ts.isPropertyAssignment(p) ? p.initializer : null;
          if (fn && ts.isFunctionLike(fn)) measure(`${decl.name.text}.handler`, fn);
        }
      }
    }
  }
  return found;
}

function review([repo, baseRef, headRef, memory, ...scope], evidence) {
  if (!scope.length) throw new Error("Usage: node pilot/review.mjs REPO BASE HEAD BASELINE.sqlite PATH...");
  function git(...args) {
    return execFileSync("git", ["--no-replace-objects", "--no-lazy-fetch", "--literal-pathspecs", "-C", repo, ...args],
      { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  }
  const commit = ref => git("rev-parse", "--verify", "--end-of-options", `${ref}^{commit}`).trim();
  const head = commit(headRef);
  const base = git("merge-base", commit(baseRef), head).trim();
  const db = new DatabaseSync(memory, { readOnly: true });
  const cache = process.env.HARNESS_PILOT_CACHE ?
    new DatabaseSync(join(process.env.HARNESS_PILOT_CACHE, "functions-v1.sqlite")) : null;
  let hits = 0, misses = 0;
  try {
    const revision = ts.version + ":" + hash(readFileSync(new URL(import.meta.url)));
    cache?.exec("PRAGMA busy_timeout=15000; CREATE TABLE IF NOT EXISTS blobs (id TEXT UNIQUE, metrics TEXT)");
    function metrics(path, blob) {
      const key = `${revision}:${extname(path)}:${blob}`;
      const saved = cache?.prepare("SELECT metrics FROM blobs WHERE id=?").get(key);
      if (saved) { hits++; return new Map(JSON.parse(saved.metrics)); }
      misses++;
      const parsed = functions(path, git("cat-file", "blob", blob));
      if (cache) {
        const encoded = JSON.stringify([...parsed]);
        if (Buffer.byteLength(encoded) <= 65536)
          cache.prepare("INSERT OR IGNORE INTO blobs VALUES (?,?)").run(key, encoded);
      }
      return parsed;
    }
    const snapshot = db.prepare("SELECT head,commits FROM baseline").get();
    if (snapshot?.head !== base) throw new Error(`Wrong baseline: generate history-baseline.py at ${base}`);
    const touches = db.prepare("SELECT (SELECT count(*) FROM touch WHERE path=file.path) AS n FROM file WHERE path=?");
    const findings = [];
    const changed = new Set();
    let files = 0, compared = 0, added = 0;
    let withinBase = 0, withinHead = 0, withinUnmatched = 0;
    const changes = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-filter=AM",
      "--raw", "--no-abbrev", "-z", base, head, "--", ...scope).split("\0");
    for (let i = 0; i + 1 < changes.length; i += 2) {
      const path = changes[i + 1];
      if (!/\.tsx?$/.test(path) || /(?:\.d|\.test|\.spec)\.tsx?$/.test(path) ||
        /(?:^|\/)(?:_generated|node_modules|__tests__|vendor)\//.test(path)) continue;
      files++;
      if (evidence) changed.add(path);
      const [, , oldBlob, newBlob, status] = changes[i].split(" ");
      const before = status === "A" ? new Map() : metrics(path, oldBlob);
      const after = metrics(path, newBlob);
      for (const [name, current] of after) {
        const previous = before.get(name);
        if (previous?.body === current.body) continue;
        if (previous) {
          compared++;
          withinBase += Number(previous.depth < deepAt);
          withinHead += Number(current.depth < deepAt);
        } else {
          added++;
          withinUnmatched += Number(current.depth < deepAt);
        }
        if (current.depth >= deepAt && current.depth > (previous?.depth ?? 0)) {
          findings.push({ path, line: current.line, name, before: previous?.depth ?? null,
            after: current.depth, priorFileTouches: touches.get(path)?.n ?? null });
        }
      }
    }
    if (cache) {
      cache.exec("DELETE FROM blobs WHERE rowid IN (SELECT rowid FROM blobs ORDER BY rowid DESC LIMIT -1 OFFSET 512)");
      console.error(`Function cache: ${hits} hit, ${misses} miss`);
    }
    const result = { base, head, historyWindow: snapshot.commits, files, changedMatchedFunctions: compared,
      unmatchedHeadFunctions: added, nestingScore: { version: "nesting-budget/v1", deepAt,
        matchedBase: score(withinBase, compared), matchedHead: score(withinHead, compared),
        unmatchedHead: score(withinUnmatched, added) }, findings };
    if (!evidence) return result;
    const touched = new Set(git("diff", "--no-ext-diff", "--no-textconv", "--no-renames",
      "--name-only", "-z", base, head, "--").split("\0"));
    return prAgentEvidence(result, db, changed, touched);
  } finally { cache?.close(); db.close(); }
}

try {
  const evidence = process.argv[2] === "--pr-agent-evidence";
  console.log(JSON.stringify(review(process.argv.slice(evidence ? 3 : 2), evidence), null, evidence ? 0 : 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 2;
}
