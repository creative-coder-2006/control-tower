// Control Tower dashboard: renders a live (or replayed) run from its event stream.
const qs = new URLSearchParams(location.search);
let runId = qs.get("run");
const speed = parseFloat(qs.get("speed") || "0"); // 0 = live tail, >0 = replay speed
const $ = (id) => document.getElementById(id);
const clock = (t) => { t = Math.max(0, Math.floor(t)); return [t / 3600, (t % 3600) / 60, t % 60].map((x) => String(Math.floor(x)).padStart(2, "0")).join(":"); };
const dur = (s) => (s >= 60 ? `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s` : `${Math.round(s)}s`);
const PRICE = { input: 0.10, cached: 0.01, output: 0.50 };
const MAX_ROWS = 10;

const state = { agents: {}, issues: {}, tokens: 0, cached: 0, cost: 0, reviews: 0, lastT: 0, lastArrival: Date.now(),
  finished: false, replayDone: false, lastSeq: 0, reviewStart: null, es: null };

function addUsage(prompt, cached, completion) {
  prompt = prompt || 0; cached = cached || 0; completion = completion || 0;
  state.tokens += prompt; state.cached += cached;
  state.cost += ((prompt - cached) * PRICE.input + cached * PRICE.cached + completion * PRICE.output) / 1e6;
  $("sbTokens").textContent = fmtInt(state.tokens);
  $("sbCached").textContent = state.tokens ? `${Math.round((100 * state.cached) / state.tokens)}%` : "0%";
  $("sbCost").textContent = "$" + state.cost.toFixed(state.cost < 10 ? 3 : 2);
}

// ---------- agents ----------
function agentCard(id) {
  if (state.agents[id]) return state.agents[id];
  const el = document.createElement("article");
  el.className = "card agent";
  el.id = `agent-${id}`;
  el.style.setProperty("--c", agentColor(id));
  el.innerHTML = `
    <div class="head">
      <span class="avatar">${esc(id)}</span>
      <div class="titles"><div class="title">Agent ${esc(id)}</div><div class="subtitle" data-r="ticket"></div></div>
      <span class="state" data-r="state">starting</span>
    </div>
    <ul class="rows" data-r="feed"></ul>
    <div class="foot"><span data-r="steps">step 0</span><span data-r="commits">0 commits</span><span data-r="tests"></span></div>`;
  $("agents").appendChild(el);
  const a = { el, commits: 0, q: (r) => el.querySelector(`[data-r="${r}"]`) };
  state.agents[id] = a;
  return a;
}
function setState(id, text, cls = "") {
  const s = agentCard(id).q("state");
  s.textContent = text;
  s.className = "state " + cls;
}
function feed(id, t, iconName, html, cls = "") {
  const ul = agentCard(id).q("feed");
  const li = document.createElement("li");
  li.className = `row new ${cls}`;
  li.innerHTML = `${icon(iconName)}<span class="x">${html}</span><span class="meta">${clock(t)}</span>`;
  ul.appendChild(li);
  while (ul.children.length > MAX_ROWS) ul.removeChild(ul.firstChild);
}
function flash(id) {
  const el = agentCard(id).el;
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  el.addEventListener("animationend", () => el.classList.remove("flash"), { once: true });
}
function describeCall(ev) {
  const a = ev.args || {};
  switch (ev.name) {
    case "read_files": {
      const files = (a.files || []).map((f) => (typeof f === "string" ? f : f.path));
      return ["file", `<b>Read</b> <code>${esc(files.join(", "))}</code>`];
    }
    case "list_files": return ["folder", `<b>List</b> <code>${esc(a.path || ".")}</code>`];
    case "search": return ["search", `<b>Search</b> <code>${esc(a.pattern)}</code>`];
    case "write_file": return ["write", `<b>Write</b> <code>${esc(a.path)}</code>`];
    case "edit_file": return ["edit", `<b>Edit</b> <code>${esc(a.path)}</code>`];
    case "run_tests": return ["test", `<b>Run tests</b> <code>${esc(a.target || "")}</code>`];
    case "commit": return ["commit", `<b>Commit</b> ${esc(a.message)}`];
    case "finish": return ["flag", "<b>Finish</b>"];
    default: return ["chevron", esc(ev.name)];
  }
}

// ---------- tower ----------
function showStack(tokens) {
  const parts = { repo: tokens.repo || 0, log: tokens.log || 0, diffs: tokens.diffs || 0,
                  rest: (tokens.issues || 0) + (tokens.task || 0) + (tokens.instructions || 0) };
  const total = Object.values(parts).reduce((a, b) => a + b, 0) || 1;
  $("stack").innerHTML = ["repo", "log", "diffs", "rest"].map((k) => `<i style="width:${(100 * parts[k] / total).toFixed(2)}%;background:var(--${k})"></i>`).join("");
  return { parts, total };
}
function showSections(parts, total, actual) {
  // Savant reports one number per request. The repository section never changes
  // during a run, so its size is pinned from the first review (when the log is
  // still tiny); the rest of the measured total is split by the estimates.
  // Until a review's own count arrives, scale the estimate by the last ratio.
  if (actual) state.ratio = actual / total;
  const total_ = actual || total * (state.ratio || 1);
  if (actual && state.repoTokens === undefined && parts.repo / total > 0.9) state.repoTokens = actual * parts.repo / total;
  let repo = total_ * parts.repo / total;
  if (state.repoTokens !== undefined && state.repoTokens < total_) repo = state.repoTokens;
  const restParts = parts.log + parts.diffs + parts.rest || 1;
  const share = (v) => (total_ - repo) * v / restParts;
  const fmt = (v) => "≈" + fmtInt(Math.round(v));
  $("tRepo").textContent = fmt(repo);
  $("tLog").textContent = fmt(share(parts.log));
  $("tDiffs").textContent = fmt(share(parts.diffs));
  $("tRest").textContent = fmt(share(parts.rest));
  $("reqTokens").textContent = (actual ? "" : "~") + fmtInt(Math.round(total_));
  $("stack").innerHTML = [["repo", repo], ["log", share(parts.log)], ["diffs", share(parts.diffs)], ["rest", share(parts.rest)]]
    .map(([k, v]) => `<i style="width:${(100 * v / total_).toFixed(2)}%;background:var(--${k})"></i>`).join("");
}
function towerState(text, cls = "") {
  const s = $("towerState");
  s.textContent = text;
  s.className = "state " + cls;
  $("towerCard").classList.toggle("reviewing", cls === "busy");
}

// ---------- issues ----------
function issueCard(ev) {
  const wrap = $("issues");
  const empty = wrap.querySelector(".empty");
  if (empty) empty.remove();
  let el = document.getElementById(`issue-${ev.key}`);
  if (!el) {
    el = document.createElement("article");
    el.id = `issue-${ev.key}`;
    wrap.prepend(el);
  }
  el.className = "card issue";
  const tags = (ev.agents || []).map((a) => `<span class="tag ag" style="--c:${agentColor(a)}">Agent ${esc(a)}</span>`).join("");
  const quotes = (ev.evidence || []).slice(0, 4).map((e) => {
    const who = e.agent && e.agent !== "repo" ? `Agent ${e.agent}` : "Repository";
    return `<li class="row quote wrap" style="--c:${agentColor(e.agent)}">${icon("quote")}
      <span class="x"><span class="who">${esc(who)} · ${esc(e.ref)}</span>${esc(e.quote)}</span><span class="meta"></span></li>`;
  }).join("");
  const n = (ev.evidence || []).length;
  el.innerHTML = `
    <div class="head">
      <span class="avatar" style="--c: var(--bad)">${icon("alert")}</span>
      <div class="titles"><div class="title" style="white-space:normal">${esc(ev.title)}</div>
        <div class="tags"><span class="tag open" data-r="status">Open</span><span class="tag">${esc((ev.issue_kind || "").replace(/_/g, " "))}</span>${tags}</div></div>
    </div>
    <div class="nested"><ul class="rows">${quotes}</ul></div>
    <div class="resolution"><b>Resolution</b> · ${esc(ev.resolution)}</div>
    <ul class="rows" style="border-top:1px solid var(--line-2)">
      <li class="row">${icon("check")}<span class="x">${n} quote${n === 1 ? "" : "s"} checked word for word against the source</span><span class="meta">review ${esc(ev.review)}</span></li>
      <li class="row hidden" data-r="sent">${icon("message")}<span class="x"></span><span class="meta"></span></li>
    </ul>`;
  state.issues[ev.key] = el;
  $("issueCount").textContent = Object.keys(state.issues).length;
}
function issueSent(key, to) {
  const el = state.issues[key];
  if (!el) return;
  const row = el.querySelector('[data-r="sent"]');
  const who = new Set((row.dataset.to || "").split(",").filter(Boolean));
  who.add(to);
  row.dataset.to = [...who].join(",");
  row.classList.remove("hidden");
  row.querySelector(".x").textContent = "Told " + [...who].map((a) => `Agent ${a}`).join(" and ") + " what to change";
}
function issueResolved(key) {
  const el = state.issues[key];
  if (!el) return;
  el.classList.add("resolved");
  const s = el.querySelector('[data-r="status"]');
  s.textContent = "Resolved";
  s.className = "tag resolved";
}

// ---------- outcome ----------
function showOutcome(ev) {
  const o = $("outcome");
  const vis = ev.visible_tests || {};
  const probes = ev.probes || {};
  const textual = Object.values(ev.merge_conflicts || {}).reduce((n, f) => n + f.length, 0);
  const failed = (ev.merge_failed || []).length;
  o.innerHTML = `
    <div class="head"><span class="avatar" style="--c: var(--text)">${icon("merge")}</span>
      <div class="titles"><div class="title">After the merge</div>
      <div class="subtitle">Git text conflicts resolved the same way in every mode; hidden probes check the pieces work together</div></div></div>
    <div class="grid" style="border-top:1px solid var(--line-2)">
      <div class="metric"><b class="${failed ? "badv" : ""}">${(ev.merged || []).length}</b><span>branches merged</span></div>
      <div class="metric"><b>${textual}</b><span>git text conflicts</span></div>
      <div class="metric"><b class="${vis.passed ? "good" : "badv"}">${vis.passed ? "Pass" : "Fail"}</b><span>visible test suite</span></div>
      <div class="metric"><b class="${probes.passed === probes.total ? "good" : "badv"}">${probes.passed ?? "–"}/${probes.total ?? "–"}</b><span>hidden probes pass</span></div>
      <div class="metric"><b>${Object.keys(state.issues).length}</b><span>issues raised</span></div>
    </div>`;
  o.classList.remove("hidden");
}

// ---------- events ----------
function handle(ev) {
  if (ev.seq) {
    if (ev.seq <= state.lastSeq) return;
    state.lastSeq = ev.seq;
  }
  if (typeof ev.t === "number") { state.lastT = ev.t; state.lastArrival = Date.now(); }
  const t = ev.t || 0, id = ev.agent;
  switch (ev.kind) {
    case "run_started": {
      $("runTitle").textContent = ev.title || ev.scenario || "Run";
      $("runSub").textContent = `${fmtInt(ev.repo_files)} files · base ${String(ev.base_ref || "").slice(0, 8)} · ${(ev.agents || []).length} agents`;
      const chip = $("modeChip");
      chip.textContent = ev.mode === "active" ? "Tower on" : ev.mode === "watch" ? "Tower watching" : "No tower";
      chip.className = "chip " + (ev.mode === "active" ? "solid" : "");
      for (const a of ev.agents || []) agentCard(a).q("ticket").textContent = (ev.tickets || {})[a] || "";
      if (ev.mode === "off") { towerState("off"); $("sbNote").textContent = "Tower off: agents work alone"; }
      break;
    }
    case "task": agentCard(id).q("ticket").textContent = ev.title || ""; setState(id, "working", "busy"); break;
    case "message": {
      const tower = /control tower/i.test(ev.sender || "");
      feed(id, t, tower ? "alert" : "message", `<b>${esc(tower ? "Tower" : "Product manager")}</b> ${esc(ev.text)}`, tower ? "tower" : "pm");
      if (tower) flash(id);
      break;
    }
    case "assistant":
      addUsage(ev.prompt_tokens, ev.cached_tokens, ev.completion_tokens);
      agentCard(id).q("steps").textContent = `step ${ev.step || 0}`;
      setState(id, "working", "busy");
      if (ev.text && ev.text.trim()) feed(id, t, "message", esc(ev.text.trim().split("\n")[0].slice(0, 180)));
      break;
    case "tool_call": {
      const [ic, html] = describeCall(ev);
      feed(id, t, ic, html);
      if (ev.name === "run_tests") setState(id, "testing", "busy");
      break;
    }
    case "tool_result":
      if (ev.name === "run_tests") {
        feed(id, t, ev.ok ? "check" : "alert", ev.ok ? "Tests pass" : "Tests fail", ev.ok ? "pass" : "fail");
        agentCard(id).q("tests").textContent = ev.ok ? "tests pass" : "tests fail";
      } else if (!ev.ok && ev.name !== "commit") {
        feed(id, t, "alert", esc((ev.output || "").split("\n")[0].slice(0, 160)), "fail");
      }
      break;
    case "gate_wait":
      setState(id, "waiting for tower", "wait");
      feed(id, t, "wait", "Commit held until the tower has reviewed everything");
      break;
    case "commit": {
      const a = agentCard(id);
      a.commits += 1;
      a.q("commits").textContent = `${a.commits} commit${a.commits === 1 ? "" : "s"}`;
      a.el.classList.remove("blocked");
      feed(id, t, "commit", `<b>Committed</b> <code>${esc(String(ev.sha).slice(0, 8))}</code>`, "pass");
      setState(id, "working", "busy");
      break;
    }
    case "commit_blocked":
      agentCard(id).el.classList.add("blocked");
      setState(id, "commit blocked", "bad");
      feed(id, t, "stop", "<b>Commit blocked by the tower</b>", "tower");
      flash(id);
      break;
    case "finish": setState(id, "done", "ok"); agentCard(id).el.classList.remove("blocked"); break;
    case "error": setState(id, "error", "bad"); feed(id, t, "alert", esc((ev.text || "").split("\n")[0]), "fail"); break;
    case "triage": $("snapLine").textContent = `p = ${Number(ev.p).toFixed(2)} · ${ev.decision === "review" ? "review" : "skip"}`; break;
    case "review_started": {
      state.reviewStart = { t, n: ev.n };
      const { parts, total } = showStack(ev.tokens || {});
      state.pending = { parts, total };
      showSections(parts, total, 0);
      towerState(`review ${ev.n}`, "busy");
      $("reviewName").textContent = `Review ${ev.n}`;
      $("reviewLine").textContent = "reading";
      break;
    }
    case "review_done":
      addUsage(ev.prompt_tokens, ev.cached_tokens, ev.completion_tokens);
      state.reviews += 1;
      $("sbReviews").textContent = state.reviews;
      if (state.pending && ev.prompt_tokens) {
        showSections(state.pending.parts, state.pending.total, ev.prompt_tokens);
        state.lastDone = { ...state.pending, actual: ev.prompt_tokens, n: ev.n, line: null };
      }
      towerState("watching");
      state.reviewStart = null;
      $("reviewName").textContent = `Review ${ev.n}`;
      $("reviewLine").textContent = `${dur(ev.latency_s)} · ${ev.verified} verified · ${fmtInt(ev.cached_tokens)} cached`;
      break;
    case "issue": issueCard(ev); break;
    case "intervention": issueSent(ev.key, ev.to); break;
    case "issue_resolved": issueResolved(ev.key); break;
    case "outcome": showOutcome(ev); break;
    case "run_finished":
      state.finished = true;
      if (state.reviewStart && state.lastDone) { // a review cut off by the end of the run: show the last complete one
        const d = state.lastDone;
        $("stack").innerHTML = ["repo", "log", "diffs", "rest"].map((k) => `<i style="width:${(100 * d.parts[k] / d.total).toFixed(2)}%;background:var(--${k})"></i>`).join("");
        showSections(d.parts, d.total, d.actual);
        $("reviewName").textContent = `Review ${d.n}`;
        $("reviewLine").textContent = "last complete review";
      }
      state.reviewStart = null;
      towerState("finished", "ok");
      if (speed === 0 && state.es) state.es.close(); // replays keep going: re-evaluations come later
      break;
    case "replay_end":
      state.finished = true;
      state.replayDone = true;
      if (state.es) state.es.close();
      break;
  }
}

function connect() {
  const es = new EventSource(`/api/run/${encodeURIComponent(runId)}/stream?speed=${speed}&since=${state.lastSeq}`);
  state.es = es;
  es.onmessage = (m) => handle(JSON.parse(m.data));
  es.onerror = () => { es.close(); if (!state.finished || (speed > 0 && !state.replayDone)) setTimeout(connect, 1500); };
}

setInterval(() => {
  const rate = speed > 0 ? speed : 1;
  const t = state.finished ? state.lastT : state.lastT + ((Date.now() - state.lastArrival) / 1000) * rate;
  $("clock").textContent = clock(t);
  if (state.reviewStart && !state.finished) $("reviewLine").textContent = `reading · ${dur(t - state.reviewStart.t)}`;
}, 250);

function speedControl(finished) {
  const seg = $("speedSeg");
  if (!finished) { seg.innerHTML = '<a class="on">Live</a>'; return; }
  seg.innerHTML = [10, 30, 60, 120].map((s) =>
    `<a class="${s === speed ? "on" : ""}" href="/?run=${encodeURIComponent(runId)}&speed=${s}">${s}×</a>`).join("");
}

// ---------- home: teams, branch reviews, getting started ----------
const ago = (t) => {
  const s = Date.now() / 1000 - (t || 0);
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(t * 1000).toLocaleDateString();
};
const agentTag = (a, label) => `<span class="tag ag" style="--c:${agentColor(a)}">${esc(label || a)}</span>`;
const cardHead = (ic, title, sub) => `<div class="head"><span class="avatar" style="--c: var(--text)">${icon(ic)}</span>
  <div class="titles"><div class="title">${title}</div><div class="subtitle">${sub}</div></div></div>`;

function pageMode(title, sub) {
  $("runTitle").textContent = title;
  $("runSub").textContent = sub;
  ["modeChip", "speedSeg", "clock", "board"].forEach((id) => $(id).classList.add("hidden"));
  document.querySelectorAll(".runonly").forEach((el) => el.classList.add("hidden"));
  $("home").classList.remove("hidden");
}

function startCard(first) {
  const step = (n, cmd, what) => `<li class="row wrap step"><span class="num">${n}</span>
    <span class="x"><code>${esc(cmd)}</code><span class="what">${what}</span></span><span class="meta"></span></li>`;
  return `<article class="card">${cardHead("bolt", first ? "Get started" : "Start something new", "Three commands in a terminal")}
    <ul class="rows steps">
      ${step(1, "ct init", "Save your SubQ API key. It's asked for once and kept outside your repositories.")}
      ${step(2, "ct demo", "Two agents get tickets that quietly collide on a toy app. Watch the tower catch it, tell each agent what to change and hold the commit until it's fixed. 5 to 20 minutes.")}
      ${step(3, "ct team new --agents 2", "Inside your repository: one git worktree per agent, with the tower's hooks. Then <code>ct up</code>, start <code>claude</code> in each worktree, and <code>ct merge</code> when they're done.")}
    </ul>
    <div class="resolution"><b>Agents from other tools?</b> · Check any branches against each other: <code>ct review main feature-a feature-b</code></div>
  </article>`;
}

function teamsCard(teams) {
  const tower = (t) => t.status === "live" ? '<span class="state ok">running</span>'
    : t.status === "ready" ? (t.outcome ? '<span class="state">not started</span>' : '<span class="state">ready · run <code>ct up</code></span>')
    : '<span class="state">stopped</span>';
  const merge = (t) => {
    const o = t.outcome;
    if (!o) return '<span class="dimtext">not merged yet</span>';
    const vt = (o.visible_tests || {}).passed;
    const tests = vt === true ? '<span class="good">tests pass</span>' : vt === false ? '<span class="badv">tests fail</span>' : "no tests run";
    const failed = (o.merge_failed || []).length ? ` · <span class="badv">${o.merge_failed.length} not merged</span>` : "";
    return `${(o.merged || []).length} of ${t.agents.length} merged · ${tests}${failed}`;
  };
  const rows = teams.map((t) => {
    const href = t.has_events ? `/?run=${encodeURIComponent(t.id)}${t.status === "live" ? "" : "&speed=30"}` : "";
    return `<tr><td>${href ? `<a class="lnk" href="${href}">${esc(t.id)}</a>` : esc(t.id)}<div class="sub2">${ago(t.created)}</div></td>
      <td>${esc(t.repo)}</td><td>${t.agents.map((a) => agentTag(a)).join(" ")}</td><td>${tower(t)}</td>
      <td>${t.issues ? `${t.open_issues} open of ${t.issues}` : '<span class="dimtext">none</span>'}</td><td>${merge(t)}</td></tr>`;
  }).join("");
  return `<article class="card">${cardHead("runs", "Teams", "Claude Code agents in their own worktrees, overseen live")}
    <table class="t"><tr><th>Team</th><th>Repository</th><th>Agents</th><th>Tower</th><th>Issues</th><th>Merge</th></tr>${rows}</table></article>`;
}

function reviewsCard(reviews) {
  const rows = reviews.map((r) => `<tr>
    <td><a class="lnk" href="/?review=${encodeURIComponent(r.id)}">${esc(r.repo)}</a><div class="sub2">${ago(r.created)}</div></td>
    <td>${Object.entries(r.branches || {}).map(([a, b]) => `${agentTag(a)} <code>${esc(b)}</code>`).join("<br>")}</td>
    <td>${r.conflicts ? `<span class="badv">${r.conflicts} conflict${r.conflicts === 1 ? "" : "s"}</span>` : '<span class="good">no conflicts</span>'}</td>
    <td>${fmtInt(r.tokens)} tokens · ${r.seconds ?? "?"}s</td></tr>`).join("");
  return `<article class="card">${cardHead("merge", "Branch reviews", "Branches from any tool, checked against each other in one request")}
    <table class="t"><tr><th>Repository</th><th>Branches</th><th>Found</th><th>Request</th></tr>${rows}</table></article>`;
}

function runsCard(runs) {
  const result = (r) => {
    const o = r.outcome;
    if (!o) return r.finished ? '<span class="dimtext">no result</span>' : '<span class="state ok">running</span>';
    const p = o.probes || {};
    const vt = (o.visible_tests || {}).passed;
    return `${vt ? '<span class="good">tests pass</span>' : '<span class="badv">tests fail</span>'}` +
      (p.total ? ` · hidden checks ${p.passed}/${p.total}` : "");
  };
  const mode = (m) => (m === "off" ? "no tower" : m === "watch" ? "watching" : "tower on");
  const rows = runs.slice(0, 40).map((r) => `<tr>
    <td><a class="lnk" href="/?run=${encodeURIComponent(r.id)}${r.finished ? "&speed=30" : ""}">${esc(r.id)}</a></td>
    <td>${esc((r.title || r.scenario || "").split(":")[0])}</td><td>${mode(r.mode)}${r.interrupted ? " · partial" : ""}</td><td>${result(r)}</td></tr>`).join("");
  return `<article class="card">${cardHead("layers", "Demos and recorded runs", "Built-in agents on prepared scenarios; finished runs replay")}
    <table class="t"><tr><th>Run</th><th>Scenario</th><th>Mode</th><th>Result</th></tr>${rows}</table></article>`;
}

async function renderHome() {
  pageMode("Control Tower", "A live tech lead for parallel coding agents");
  let d = { teams: [], reviews: [], runs: [] };
  try { d = await fetch("/api/home").then((r) => r.json()); } catch (e) { /* offline */ }
  const nothing = !d.teams.length && !d.reviews.length && !d.runs.length;
  $("homeBody").innerHTML = [
    `<div><h2>${nothing ? "Welcome to Control Tower" : "Control Tower"}</h2>
      <p class="lead">Run several coding agents on one repository. Savant reads all of their work in one request,
      finds where their changes won't fit together, quotes the evidence word for word, and tells each agent what
      to change before anything merges.</p></div>`,
    nothing ? startCard(true) : "",
    d.teams.length ? teamsCard(d.teams) : "",
    d.reviews.length ? reviewsCard(d.reviews) : "",
    d.runs.length ? runsCard(d.runs) : "",
    nothing ? "" : startCard(false),
  ].join("");
}

function reviewCard(c, names) {
  const who = (a) => (names[a] ? `${a} · ${names[a]}` : a);
  const quotes = (c.evidence || []).filter((e) => e.verified !== false).map((e) => {
    const ref = e.located_ref || e.ref || "";
    const ag = ref.split(":")[0];
    const label = names[ag] ? names[ag] + ref.slice(ag.length) : ref;
    return `<li class="row quote wrap" style="--c:${agentColor(ag)}">${icon("quote")}
      <span class="x"><span class="who">${esc(label)}</span>${esc(e.quote)}</span><span class="meta"></span></li>`;
  }).join("");
  const msgs = (c.messages || []).filter((m) => m.text).map((m) =>
    `<li class="row wrap">${icon("message")}<span class="x"><b>${esc(who(m.to))}</b> · ${esc(m.text)}</span><span class="meta"></span></li>`).join("");
  return `<article class="card issue">
    <div class="head"><span class="avatar" style="--c: var(--bad)">${icon("alert")}</span>
      <div class="titles"><div class="title" style="white-space:normal">${esc(c.title)}</div>
        <div class="tags"><span class="tag open">${esc(c.severity || "")}</span><span class="tag">${esc((c.kind || "").replace(/_/g, " "))}</span>
        ${(c.agents || []).map((a) => agentTag(a, who(a))).join("")}</div></div></div>
    ${c.why_tests_miss_it ? `<div class="resolution"><b>Why tests miss it</b> · ${esc(c.why_tests_miss_it)}</div>` : ""}
    <div class="nested"><ul class="rows">${quotes}</ul></div>
    <div class="resolution"><b>Resolution</b> · ${esc(c.resolution)}</div>
    ${msgs ? `<ul class="rows" style="border-top:1px solid var(--line-2)">${msgs}</ul>` : ""}
  </article>`;
}

async function renderReview(id) {
  let r = {};
  try { r = await fetch(`/api/review/${encodeURIComponent(id)}`).then((x) => x.json()); } catch (e) { r = { error: "offline" }; }
  const repo = String(r.repo || "").split(/[\\/]/).pop();
  pageMode(r.error ? "Review not found" : `Review of ${repo}`, r.error ? "" : `${Object.keys(r.branches || {}).length} branches against ${r.base}`);
  if (r.error) { $("homeBody").innerHTML = '<div class="card empty">No such review. <a class="lnk" href="/">Back home</a></div>'; return; }
  const names = r.branches || {};
  const found = r.verified || [];
  const rejected = (r.rejected || []).length ? `<article class="card">${cardHead("stop", "Rejected by the checker",
    "Their quotes weren't found in the sources they cite, so they aren't reported")}
    <ul class="rows">${r.rejected.map((x) => `<li class="row wrap">${icon("stop")}<span class="x">${esc(x.title)}</span><span class="meta">${esc(x.reject_reason || "")}</span></li>`).join("")}</ul></article>` : "";
  $("homeBody").innerHTML = `<div><h2>${found.length ? `${found.length} conflict${found.length === 1 ? "" : "s"} between branches` : "No conflicts between these branches"}</h2>
    <p class="lead">Base <code>${esc(r.base)}</code> (${esc(String(r.base_sha || "").slice(0, 10))}) ·
    ${Object.entries(names).map(([a, b]) => `${agentTag(a)} <code>${esc(b)}</code>`).join(" ")} ·
    one request: ${fmtInt(r.prompt_tokens)} tokens (${fmtInt(r.cached_tokens)} from cache), ${r.seconds}s</p></div>` +
    found.map((c) => reviewCard(c, names)).join("") + rejected;
}

async function init() {
  fillIcons();
  const runs = await loadSidebar(runId);
  if (qs.get("review")) return renderReview(qs.get("review"));
  if (!runId) return renderHome();
  const me = (runs || []).find((r) => r.id === runId);
  speedControl(me ? me.finished : speed > 0);
  connect();
}
init();
