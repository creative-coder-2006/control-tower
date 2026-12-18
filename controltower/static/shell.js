// Shared bits for both pages: icons, escaping, the runs sidebar.
const ICONS = {
  tower: '<circle cx="12" cy="12" r="2"/><path d="M12 3a9 9 0 1 0 9 9"/><path d="M12 7a5 5 0 1 0 5 5"/><path d="M12 12l6-6"/>',
  runs: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
  chart: '<path d="M4 20V11M10 20V5M16 20v-6M2 20h20"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
  write: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M12 11v6M9 14h6"/>',
  test: '<path d="M9 3h6M10 3v6l-5.5 9.5A2 2 0 0 0 6.2 21h11.6a2 2 0 0 0 1.7-2.5L14 9V3"/><path d="M7.5 15h9"/>',
  commit: '<circle cx="12" cy="12" r="3.2"/><path d="M3 12h5.8M15.2 12H21"/>',
  flag: '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
  message: '<path d="M4 5h16v11H9l-5 4z"/>',
  alert: '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4.5M12 17.5h.01"/>',
  check: '<path d="M4.5 12.5l4.5 4.5L19.5 6.5"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  bolt: '<path d="M13 2.5L4.5 13.5h6.5l-1 8 8.5-11h-6.5z"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  stop: '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>',
  wait: '<path d="M7 3h10M7 21h10"/><path d="M8 3c0 5 8 5 8 9s-8 4-8 9M16 3c0 5-8 5-8 9s8 4 8 9"/>',
  merge: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="12" r="2"/><path d="M6 7v10M6 9c0 3 3 3 10 3"/>',
  quote: '<path d="M7 7h4v4c0 3-2 5-4 6M14 7h4v4c0 3-2 5-4 6"/>',
  chevron: '<path d="M9 6l6 6-6 6"/>',
  list: '<path d="M4 6h16M4 12h16M4 18h10"/>',
};
const icon = (name) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ICONS.chevron}</svg>`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtInt = (n) => Number(n || 0).toLocaleString("en-US");
const agentColor = (id) => (/^[A-F]$/.test(id) ? `var(--${id})` : "var(--muted)");

function fillIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });
}

async function loadSidebar(currentRun) {
  const box = document.getElementById("runs");
  if (!box) return;
  let data = { runs: [] };
  try { data = await fetch("/api/runs").then((r) => r.json()); } catch (e) { /* offline */ }
  const runs = data.runs || [];
  const render = (q) => {
    const match = (r) => !q || r.id.toLowerCase().includes(q) || String(r.title || "").toLowerCase().includes(q);
    const live = runs.filter((r) => !r.finished && match(r));
    const done = runs.filter((r) => r.finished && match(r));
    const item = (r) => {
      const mode = r.mode === "off" ? "no tower" : r.mode === "watch" ? "watching" : "tower on";
      const tag = r.interrupted ? " · partial" : "";
      const speed = r.finished ? "&speed=30" : "";
      return `<a class="run ${r.id === currentRun ? "on" : ""}" href="/?run=${encodeURIComponent(r.id)}${speed}">
        <span class="dot ${r.finished ? (r.mode === "off" ? "" : "on") : "live"}"></span>
        <span class="n">${esc(r.id)}</span><span class="meta">${mode}${tag}</span></a>`;
    };
    box.innerHTML =
      (live.length ? `<div class="label">Live</div><div class="runs">${live.map(item).join("")}</div>` : "") +
      `<div class="label">Recorded</div><div class="runs">${done.map(item).join("") || '<div class="empty">No runs yet.</div>'}</div>`;
  };
  render("");
  const q = document.getElementById("q");
  if (q) q.addEventListener("input", () => render(q.value.trim().toLowerCase()));
  return runs;
}
