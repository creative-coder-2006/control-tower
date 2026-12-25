// Split-test results page.
const LABELS = {
  full: "Whole picture, one request (Control Tower)",
  search_agent: "Search agent, reads up to 128K tokens",
  windows: "Same material in consecutive 128K-token windows",
  retrieval: "BM25 retrieval into 128K tokens",
  per_agent: "Each agent reviewed on its own",
  retrieval_blind: "BM25 retrieval, generic queries only (added later)",
};
const ORDER = ["full", "search_agent", "windows", "retrieval", "retrieval_blind", "per_agent"];

fillIcons();
loadSidebar(null);
const wanted = new URLSearchParams(location.search).get("id");
fetch("/api/bench" + (wanted ? `?id=${encodeURIComponent(wanted)}` : "")).then((r) => r.json()).then((data) => {
  if (!data.summary) {
    document.getElementById("lead").textContent = "No results yet. Run: python ct.py bench <recorded runs>";
    return;
  }
  const s = data.summary;
  document.getElementById("sets").innerHTML = (data.sets || []).length > 1
    ? data.sets.map((x) => `<a href="/bench?id=${encodeURIComponent(x.id)}" class="${x.id === data.id ? "on" : ""}" title="${esc(x.id)}">${esc(x.label)}</a>`).join("")
    : "";
  const conds = s.conditions;
  const keys = Object.keys(conds).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
  const trials = keys.map((k) => conds[k].trials).reduce((a, b) => Math.max(a, b), 0);
  const runs = Object.keys(s.materialized || {});
  const cal = Object.values(s.calibration || {});
  document.getElementById("lead").textContent =
    `${runs.length} recorded team${runs.length === 1 ? "" : "s"}, ${trials} trial${trials === 1 ? "" : "s"} per condition, the same model, instructions and checker. ` +
    (cal.length ? `The whole-picture request was ${cal.map((c) => Number(c.full_request_tokens).toLocaleString("en-US")).join(", ")} tokens; window and retrieval requests were fitted to 128K tokens with Savant's own count. ` : "") +
    `Results ${data.id}.`;
  document.getElementById("sealChip").textContent = "Planted list sealed before the first request";
  const max = Math.max(...keys.map((k) => conds[k].planted || 1));
  document.getElementById("bars").innerHTML = keys.map((k) => {
    const c = conds[k];
    const pct = c.planted ? (100 * c.found) / c.planted : 0;
    return `<li class="row"><span class="x" style="color:var(--text)">${esc(LABELS[k] || k)}</span>
      <div class="track"><div class="fill ${k === "full" ? "hero" : ""}" data-w="${pct.toFixed(1)}"></div></div>
      <span class="val">${c.found}/${c.planted}</span></li>`;
  }).join("");
  requestAnimationFrame(() => setTimeout(() => document.querySelectorAll(".fill").forEach((el) => { el.style.width = el.dataset.w + "%"; }), 60));
  document.getElementById("table").innerHTML =
    `<tr><th>Condition</th><th>Found</th><th>Recall</th><th>Other verified findings</th><th>Rejected by checker</th><th>Requests</th><th>Largest request</th><th>Time</th></tr>` +
    keys.map((k) => {
      const c = conds[k];
      return `<tr><td>${esc(LABELS[k] || k)}</td><td>${c.found}/${c.planted}</td><td>${Math.round((c.recall || 0) * 100)}%</td>
        <td>${c.other_findings_per_trial}</td><td>${c.rejected_per_trial}</td><td>${c.requests_per_trial}</td>
        <td>${Number(c.max_request_tokens).toLocaleString("en-US")}</td><td>${Math.round(c.mean_wall_s)}s</td></tr>`;
    }).join("");
  const ids = new Set();
  keys.forEach((k) => Object.keys(conds[k].found_by_conflict || {}).forEach((id) => ids.add(id)));
  document.getElementById("byConflict").innerHTML =
    `<tr><th>Conflict</th>${keys.map((k) => `<th>${esc(k.replace("_", " "))}</th>`).join("")}</tr>` +
    [...ids].sort().map((id) => `<tr><td>${esc(id)}</td>${keys.map((k) => `<td>${(conds[k].found_by_conflict || {})[id] ?? 0}/${conds[k].trials}</td>`).join("")}</tr>`).join("");
  const u = s.usage || {};
  document.getElementById("sbUsage").textContent =
    `${u.calls || 0} calls · ${Number(u.prompt || 0).toLocaleString("en-US")} prompt tokens (${Number(u.cached || 0).toLocaleString("en-US")} cached) · $${Number(u.run_list_cost_usd || 0).toFixed(2)} at list price`;
});
