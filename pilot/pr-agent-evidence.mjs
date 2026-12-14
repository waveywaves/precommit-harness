// Retrieval, not another reviewer: only include evidence relevant to this diff.
export function prAgentEvidence(review, db, changed, allTouched) {
  const recentActivity = db.prepare(`SELECT path, count(*) AS priorTouches, min(sha) AS exampleCommit
    FROM touch GROUP BY path ORDER BY priorTouches DESC, path`).all().filter(row => changed.has(row.path));
  const companions = [];
  for (const { a, b, support } of db.prepare(
    "SELECT a,b,support FROM cochange WHERE support>=3 ORDER BY support DESC,a,b"
  ).iterate()) {
    const [path, other] = changed.has(a) ? [a, b] : [b, a];
    if (changed.has(path) && !allTouched.has(other))
      companions.push({ path, untouchedCompanion: other, priorSmallCommitsTogether: support });
  }
  const byPath = (a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : a.line - b.line;
  const candidates = {
    nestingFindings: [...review.findings].sort((a, b) =>
      Number(b.before !== null) - Number(a.before !== null) ||
      b.after - a.after || byPath(a, b)),
    changedFileActivity: recentActivity,
    checkCompanions: companions,
  };
  const packet = {
    schema: "harness-pr-evidence/v1", base: review.base, head: review.head,
    historyFirstParentCommits: review.historyWindow, eligibleChangedTsFiles: review.files,
    nestingScore: review.nestingScore,
    totalCandidates: Object.fromEntries(Object.entries(candidates).map(([k,v]) => [k, v.length])),
    nestingFindings: [], changedFileActivity: [], checkCompanions: [],
  };
  for (const [key, rows] of Object.entries(candidates)) {
    for (const row of rows) {
      packet[key].push(row);
      if (Buffer.byteLength(JSON.stringify(packet)) + 1 > 6000) packet[key].pop();
      if (packet[key].length === 3) break;
    }
  }
  return packet;
}
