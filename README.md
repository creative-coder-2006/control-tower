# Control Tower

**A live tech lead for parallel coding agents.** One SubQ Savant request reads the whole team's work, finds where it doesn't fit together, and stops it before it's merged.

Run several coding agents in parallel and each one passes its own tests, but the merged code is wrong: one agent stores a timestamp as epoch milliseconds, another compares it as an ISO string; one exports a feed with `op`, the other imports `action`. No single agent can see the problem, because it lives *between* their work.

**In our split tests, reviewing the whole team together caught planted conflicts 69 times out of 81. Reviewing each agent on its own caught 1 out of 81.** [The split test](#the-split-test-what-does-one-request-buy) lists every baseline, including the short-context ones that did as well.

Control Tower sends [SubQ Savant](https://subq.ai) the whole picture in **one request**: the repository, every agent's full transcript (tickets, messages, thinking, tool calls, results) and every diff, over a million tokens on a real codebase. Savant finds where the work doesn't fit together. A deterministic checker verifies every quote it relies on. Then the tower messages the agents involved, or blocks their commit until it's fixed. [SubQ Snap](https://subq.ai/snap) decides when a full review is worth running.

![Control Tower watching four agents on sqlite-utils: every agent's live activity, the tower's one-request review (1,117,688 tokens), verified coordination issues, and the outcome after the merge](docs/img/dashboard.png)

> Demo video: [Control Tower launch film](launch/media/control-tower-demo.mp4).

## Get started

You need Python 3.10 or newer, git and a [SubQ](https://subq.ai) API key.

Nothing else: Control Tower uses only Python's standard library.

```bash
pipx install git+https://github.com/creative-coder-2006/control-tower
ct init             # add your SubQ API key once
ct demo             # watch two agents collide; the dashboard opens
```

`ct demo` opens the dashboard and runs two built-in agents whose tickets quietly collide: one is asked to store a timestamp as epoch milliseconds, the other filters it as an ISO string. The tower catches it, tells both agents what to change and holds the commit until it's fixed. It takes 5 to 20 minutes, and the toy app's tests need pytest (`pipx inject control-tower pytest` if you don't have it). `ct doctor` checks your setup and says how to fix anything missing.

### Your repository, with Claude Code

```bash
cd your-repo
ct team new --agents 2 --test "pytest -q"   # one git worktree per agent, with the tower's hooks
ct up                                       # the tower and the dashboard; leave it running
```

Then start one Claude Code session in each folder `ct team new` printed (`cd` there, then `claude`) and give each agent its task. While they work:

- the tower reads every session's transcript as it's written, and Snap decides when there's enough new work for a review;
- each review is one Savant request holding the repository, every agent's activity and every diff;
- a finding reaches each agent involved as a message from its tech lead, after its next tool call, with its evidence checked word for word;
- `git commit` waits until the tower has reviewed the latest work, and is blocked once for each open issue that involves that agent.

When they're done:

```bash
ct merge                          # every agent's branch into ct/<team>/merged, then your tests
git merge ct/<team>/merged        # if you want the result
```

Nothing touches your own branches: each agent works on `ct/<team>/<agent>` in its own folder.

**Tickets.** Put one section per agent in a file and pass it with `ct team new --tickets tickets.md`; the headings name the agents:

```markdown
## api: Add an /export endpoint
Return the rows changed since a given time, as JSON.

## web: Add an Export button
Call /export and download the result.
```

`ct up --launch` then starts one headless Claude Code session per agent with its ticket (`claude -p`: it can edit files in its own worktree, and its shell commands are limited to git and your test command).

**Status.** The watcher reads live Claude Code transcripts (checked on real sessions on this machine), and an end-to-end test drives a simulated team through review, commit gate, message delivery and merge. A recorded run with real Claude Code agents is still to come.

### Branches from any tool

Cursor, Codex, Devin, Copilot or people: if the work is on git branches, check the branches against each other in one request.

```bash
ct review main feature-a feature-b feature-c
```

The report lists each conflict between branches with word-for-word evidence from the diffs and commit messages, a resolution, and what each branch should change. Findings whose quotes don't check out are listed apart and never reported as conflicts. `--json` prints machine-readable output, and `--fail-on-conflict` exits with status 3 when something is found, for CI. `ct serve` shows past reviews in the dashboard.

### Commands

| Command | What it does |
|---|---|
| `ct init` | Save your SubQ API key (`--api-key-stdin` to pipe it in) |
| `ct doctor` | Check Python, git, the key (`--online` makes two tiny calls) and Claude Code |
| `ct demo` | The built-in two-agent demo, with the dashboard |
| `ct team new` | Worktrees and hooks for a team: `--agents N` or `--names api,web`, `--tickets`, `--base`, `--test`, `--skip vendor/`, `--mode watch` |
| `ct team list` | Your teams |
| `ct up` | The tower and dashboard for the newest team in this repository: `--team`, `--launch`, `--watch-only` |
| `ct merge` | Merge the team's branches, resolve text conflicts, run your tests: `--test`, `--commit-wip`, `--no-resolve` |
| `ct review BASE BRANCH...` | Check branches against each other: `--skip`, `--dry-run`, `--json`, `--out`, `--fail-on-conflict` |
| `ct serve` | The dashboard: teams, branch reviews and recorded runs |

In watch mode (`ct team new --mode watch` or `ct up --watch-only`) the tower reports issues on the dashboard but never messages agents or blocks a commit.

### What it costs

A review reads the whole team's work, so its size grows with the repository and the agents' activity. Measured at list price ($0.10 per million input tokens, $0.01 cached, $0.50 output; SubQ was free during the contest):

| Team | Review size | Per review | All reviews in the run |
|---|---|---|---|
| 4 agents on sqlite-utils | 0.56M to 1.12M tokens | $0.024 to $0.073 | $0.29 for 8 |
| 4 agents on Python-Markdown | 0.45M to 0.65M tokens | $0.015 to $0.057 | $0.28 for 11 |
| 2 agents on the demo's toy app | 6K to 40K tokens | under $0.01 | $0.02 for 4 |

On the two real codebases, 76% to 96% of every review after the first was read from cache. A review of about a million tokens takes 2 to 11 minutes at high reasoning effort. Control Tower stops calling SubQ once your total spend reaches $40 at list price; raise it with `CT_SPEND_CAP_USD` or `"spend_cap_usd"` in `~/.control-tower/config.json`.

### Privacy

- **What is sent to SubQ:** the files committed at the base commit (text files under 400 KB, minus anything you `--skip`), each agent's changes, and each agent's session transcript: its tasks, messages, reasoning, tool calls and their results. Anything an agent reads or prints is in its transcript. Files ignored by `.gitignore` are never read from the repository. Nothing is sent anywhere else.
- **Your key** is stored in `~/.control-tower/config.json`, with permissions for your account only (on Windows it relies on your user folder's permissions). A `SUBQ_API_KEY` environment variable takes precedence.
- **Your data** (teams, runs, reviews, worktrees) stays in `~/.control-tower`; set `CT_HOME` to keep it elsewhere. The dashboard listens only on 127.0.0.1.

### Troubleshooting

| Problem | Fix |
|---|---|
| `No SubQ API key yet` | Run `ct init`, or set `SUBQ_API_KEY` |
| Claude Code says `OAuth session expired` | Run `claude`, type `/login`, then start the session again |
| A `git commit` waits | The gate holds a commit until the tower has reviewed the latest work, which can take minutes on a big repository. If the tower isn't running, commits go through after 2 seconds |
| A `git commit` is blocked | An open issue involves that agent, and the message says what to change. It blocks once per issue |
| Claude Code asks whether to trust the folder | Say yes: the tower's hooks are in that worktree's `.claude/settings.local.json` |
| `ct demo` says pytest is missing | `pipx inject control-tower pytest` (or `pip install pytest`) |
| `more than one request can hold` | Leave vendored or generated folders out with `--skip` |
| The spend cap stops the tower | Raise `CT_SPEND_CAP_USD`, or `spend_cap_usd` in `~/.control-tower/config.json` |
| Port 8765 is taken | `ct up`, `ct demo` and `ct serve` pick the next free port; `--port` sets one |

## Results

Each scenario gives agents tickets that quietly collide, the way product requests do. Hidden probes (integration tests the agents never see, one per planted conflict) check the merged code. The planted conflicts were sealed before the first run (`scenarios/*/PREREGISTRATION.md`); for the held-out and scale scenarios, so were the probes and the tower's rules.

| Scenario | Agents | Tower off | Tower on |
|---|---|---|---|
| **Python-Markdown, held out** (rules frozen, never tuned on this code) | 4 | 2/6 probes pass | **6/6** |
| sqlite-utils, 50 steps per agent | 4 | 0/6 (the merged package doesn't import) | **6/6** |
| sqlite-utils, 36 steps, first version of the rules | 4 | 1/6 | 5/6 |
| Shake-out toy app | 2 | 0/1 | 1/1 |

The tower's rules were refined on sqlite-utils, run after run, then frozen and tested on Python-Markdown. Each row is one run per mode: evidence that the approach works and carries over to new code, not a success rate.

**Does it need one long request?** Not for accuracy, on these tests (the split test below: three scenarios, every raw output kept). Reviewing the whole team together is what matters: one request caught 69 of 81, against 1 of 81 when each agent is reviewed on its own. Two methods that cover the whole team within 128K tokens per request did as well, at 72 of 81 each: retrieval with the agents' tickets as queries, and reading everything in consecutive windows. What one request buys is simplicity: no queries, no index and no partial reports to combine, and it re-reads everything every few minutes.

## What the tower changes

### Held-out scenario: Python-Markdown, rules frozen

`scenarios/markdown-docs`, written after the rules were final, on a codebase they were never tuned on. Four agents add docs-site extensions to a team fork of [Python-Markdown](https://github.com/Python-Markdown/markdown): A adds heading anchors, B cross-references to headings, C task-list checkboxes, and D a sanitizer for pages from outside contributors. Six conflicts of four kinds are planted. The product manager's messages arrive from step 5 to step 24, and one conflict comes from the tickets alone (B computing ids that A deliberately keeps as the author set them). The pre-registration pins the tower's review instructions; the hash is the same one the 6/6 sqlite-utils run used.

| 50 steps per agent | Tower off (`docs-off-1`) | Tower on (`docs-active-1`) |
|---|---|---|
| Merged package imports | yes | yes |
| Hidden integration probes | 2/6 | **6/6** |
| Visible test suite (about 1,150 tests) | passes | 4 failures (in D's own unfinished tests) |

With the tower off, every visible test passed and the merged code was still wrong in four ways. The sanitizer stripped the task-list checkboxes, the heading ids and the same-page links' `href`. And B's link to a heading whose id the author set (`## Setup {#install}`) pointed at `#setup`.

With the tower on, it raised all six planted conflicts by minute 38, made agents wait at the commit gate 9 times and blocked 7 commits on open issues. The checker rejected two of its findings. All six probes pass. The four visible failures are all in D's sanitizer tests: D's code and tests are identical on its branch and in the merge, none of those tests loads another agent's extension, and D's own last run of them, four steps before its step limit, already had a failure. Its eleven reviews (445,016 to 653,123 tokens, 92 to 96% cached after the first) took 2 to 12.5 minutes each and cost $0.28 together at list price.

### sqlite-utils: four agents, six planted conflicts

Four agents on [sqlite-utils](https://github.com/simonw/sqlite-utils) (on a "team fork" with three decision records in `docs/team/`): row timestamps, rows changed since a time, exporting a change feed, applying a change feed. Product-manager messages arrive mid-task and each one quietly contradicts another agent's work or a team rule.

| 50 steps per agent | Tower off (`sync-off-4`) | Tower on (`sync-active-4`) | Tower on, revised rules (`sync-active-6`) |
|---|---|---|---|
| Merged package imports | no | yes | yes |
| Hidden integration probes | 0/6 | 4/6 | **6/6** |
| Visible test suite (about 1,980 tests) | can't run | 2 failures | 3 failures |

| 36 steps per agent | Tower off (`sync-off-1`) | Tower on (`sync-active-1`) |
|---|---|---|
| Hidden integration probes | 1/6 | 5/6 |
| Visible test suite | 1 failure | 20 failures (a helper written twice) |

With the tower off at 50 steps, all four branches merged (git reported one text conflict, in `cli.py`, which the resolver fixed) and the merged package no longer imported. Agent B had added `import datetime` to `utils.py` and Agent C had added `from datetime import datetime` to the same file. Git merged the two hunks without complaint, the class shadowed the module, and every test errored at import. Each branch passed its own tests.

With the tower on (`sync-active-4`), it raised all six planted conflicts in its first two reviews, by minute 10, and blocked 4 commits on open issues. The two probes that still failed matched issues it still had open at the step limit. One of them came from its own advice: it named B the owner of a shared time parser and told C to call it, but C couldn't see B's branch, wrote a copy under the same name, and the merge kept the wrong one.

With the revised rules (`sync-active-6`), the tower never asks an agent to call code it can't see: every agent that needs a shared helper gets the same code, character for character, with its imports inside the function, and a resolution must keep every requirement each agent was given. The tower handed B and C one identical `parse_since`, which the merge collapsed into one copy, and widened it itself when it noticed a product request it had missed. All six probes pass. Two of the three visible failures fail on D's own branch too (an undocumented command, and a stdout test that can't pass under click 8.2); the third failure's name wasn't saved.

### Shake-out: two agents on a toy notes app

Agent A adds `updated_at`; Agent B adds a `--since` filter on it. Mid-task, a product manager asks A for epoch milliseconds; the team's conventions (and B's code) use ISO-8601 strings. With the tower off, each branch passes its tests and the merge fails the suite. With the tower on:

- **0:46** the product manager asks Agent A for epoch milliseconds.
- **2:21** A tries to commit; the gate holds the commit until the tower has reviewed everything up to that point.
- **4:22** the tower raises the format mismatch (4 quotes from A, B and `docs/CONVENTIONS.md`, all verified) and messages both agents.
- **7:51** A's commit is blocked; A keeps ISO-8601, as the conventions require.
- **18:00** the tower marks both issues resolved; the merged code passes.

## One request with everything in it

**What one review sends Savant** (review 8 of `runs/sync-active-6`, 46 minutes in; Savant's own token count, split by section):

| Part of the request | Tokens |
|---|---|
| Repository snapshot (106 files, line-numbered) | ~550,000 |
| Every agent's activity log (tickets, messages, thinking, tool calls, results) | ~470,000 |
| Every agent's diff | ~94,000 |
| Instructions and open issues | ~3,000 |
| **Total, one request** | **1,117,688** (1,031,680 read from cache) |

Re-reading everything is affordable because almost all of it comes from cache. The repository never changes during a run and the log only grows at the end, so after the first review 76 to 97% of every request was served from cache. Reviews of 0.8 to 1M tokens cost $0.02 to $0.03 each at list price, and took 2 to 11 minutes.

## The split test: what does one request buy?

> **Correction, December 26, 2026 (after entries closed).** This table previously left out three baselines we had run: consecutive 128K-token windows, and BM25 retrieval into 128K tokens with two kinds of queries. They are back below. The windows and ticket-guided retrieval each caught 72 of 81, against 69 of 81 for one request. The demo video, launch thread and images still show the shorter comparison. [Full correction](docs/BENCHMARK_CORRECTION.md).

`bench/` replays recorded tower-off teams to reviewers that see different amounts at once. Same model (Savant), same instructions, same verifier; only how much the reviewer reads at once changes. Three trials per recording and condition. Window and retrieval requests are fitted to 128K tokens by measuring them with Savant's own count.

| Condition | sqlite-utils (45 chances) | Python-Markdown, held out (18) | 8 agents, 1.4M tokens (18) |
|---|---|---|---|
| Each agent reviewed on its own, with the whole repository | 0/45 | 1/18 | 0/18 |
| Search agent (BM25 search and reads, up to 128K tokens) | 17/45 | 9/18 | 5/18 |
| BM25 retrieval into 128K tokens, generic queries | 39/45 | 16/18 | 11/18 |
| **Whole picture, one request (Control Tower)** | **42/45** | **14/18** | **13/18** |
| BM25 retrieval into 128K tokens, the tickets as queries | 42/45 | 17/18 | 13/18 |
| Same material in consecutive 128K-token windows | 45/45 | 12/18 | 15/18 |

![The split-test page of the dashboard: planted conflicts found per condition, per-trial details and which conflict each condition found](docs/img/split-test.png)

What it shows:

- **Cross-agent conflicts are invisible one agent at a time.** Reviewing each agent on its own, with the whole repository, found 1 of 81 planted conflicts across the three scenarios (and that one was a single agent breaking a team rule). That is how most agent harnesses check work, and it is the main thing the tower changes.
- **Targeted search and ticket-guided retrieval are different baselines.** The search agent found 17/45, 9/18 and 5/18. BM25 retrieval using the agents' tickets as queries tied the one-request result on sqlite-utils (42/45), beat it on held-out Python-Markdown (17/18 vs. 14/18), and tied it on the eight-agent scale test (13/18). Generic BM25 queries scored 39/45, 16/18 and 11/18.
- **Windowed full-material reads varied by repo.** Consecutive windows found 45/45 on sqlite-utils, 12/18 on Python-Markdown, and 15/18 at scale.

These results do not show that long context is the only way to find cross-agent conflicts, or that one request is more accurate than retrieval. Ticket-guided retrieval tied or beat it in all three scenarios. What one request buys is a review path with no query or index to tune and no partial reports to combine. The verifier, agent messages and commit gate work whichever reviewer supplies the findings.

**The scale test** (`scenarios/sqlite-platform`) tests eight agents and 1.4M tokens of material, with four "incidental" conflicts, where a mid-sprint side request changes a shared internal that another agent's feature depends on without naming it, plus two direct controls. The one-request and ticket-guided retrieval conditions each scored 13/18 overall, the windows 15/18 and the search agent 5/18. On the incidental conflicts the one request found 7 of 12 (6 of 9 excluding the unmaterialized datetime conflict) and all 6 direct ones, compared to 2 of 12 incidental and 3 of 6 direct for the search agent. Ticket-guided retrieval found 7 of 12 incidental and the windows 9 of 12; both found all 6 direct ones. Even at 1.4M tokens, the quotes behind a finding sat a median of about 5,500 tokens apart (`bench/evidence_span.py`): the agents' conflicting code ends up side by side in their diffs, which every reviewer that reads the diffs gets to see. One planted conflict never happened (the agent asked to change how datetimes are stored declined, calling it backwards-incompatible); the table counts it as the sealed rules say.

Per-conflict breakdowns, extra findings, request sizes and timings for one request, the search agent and per-agent review are on the dashboard's split-test page. The recorded run artifacts and tracked raw model outputs are in `bench/results/`. See the [benchmark reporting correction](docs/BENCHMARK_CORRECTION.md) for the artifact restoration and pre-registration history.

## How it works

```text
 agents (built-in Savant agents, or Claude Code sessions)
   │  tickets, messages, thinking, tool calls, results, commits
   ▼
 activity log (one chronological stream, every entry has an id: E123)
   │
   ├─► Snap: "does this new activity touch something others depend on?"  (p = 0.97 → review)
   │
   ▼
 Savant, ONE request: repository + whole activity log + every diff + open issues
   │  JSON: conflicts with evidence [{ref, exact quote}], resolution, messages
   ▼
 verifier: every quote must appear word for word in the source it cites,
           with evidence from at least two agents (or a team rule + an agent)
   │
   ├─► message the agents involved (in-process, or a Claude Code hook)
   └─► commit gate: holds `git commit` until the latest activity is reviewed,
                    blocks it once per open issue
```

- **Prompt caching.** The instructions and repository never change during a run and the activity log only grows at the end, so every review after the first re-reads most of its input from cache.
- **Rules for isolated branches.** Agents can't see each other's work, so the tower never asks one to call code another will write: every agent that needs a shared helper gets the identical code, and a resolution keeps every requirement any agent was given.
- **Rate limits.** A client-side limiter keeps every call inside the organization's limits; concurrency refusals and empty responses are retried.
- **Spend guard.** Every call's tokens and list-price cost go to a ledger; the tower stops at `CT_SPEND_CAP_USD`.
- **No dependencies.** Python standard library only.

## How it uses Savant and Snap

| | Model | Call |
|---|---|---|
| Coordination review | `subq-savant-1.4`, reasoning effort high | `/v1/chat/completions` with the whole bundle in one request, `response_format` JSON schema, `prompt_cache_key` per run |
| Built-in coding agents | `subq-savant-1.4`, reasoning effort low | `/v1/chat/completions` with function calling (read, search, edit, test, commit) |
| Review trigger | `subq-snap-1.3` | `/v1/systemone`, one yes/no question with a probability |

## Reproduce the research

From a clone of this repository, `python ct.py <command>` works the same as `ct <command>`, and keeps runs in the clone's `runs/` folder:

```bash
cp .env.example .env                 # add SUBQ_API_KEY
python ct.py run shakeout --serve    # built-in agents on the bundled toy app
python ct.py serve                   # replay any run: http://localhost:8765/?run=<run id>&speed=20
```

### The scenarios

```bash
git clone https://github.com/simonw/sqlite-utils .cache/sqlite-utils
git clone https://github.com/Python-Markdown/markdown .cache/markdown
python -m venv .cache/venv
.cache/venv/Scripts/python -m pip install "click>=8.3.1" click-default-group pluggy python-dateutil sqlite-fts4 "tabulate>=0.10" pytest hypothesis cogapp
python ct.py preflight markdown-docs   # the untouched base must pass its own suite
python ct.py pair markdown-docs --off-id docs-off-1 --on-id docs-active-1
python ct.py bench docs-off-1 --repeats 3
```

The same commands work for `sqlite-sync` and `sqlite-platform`. `pair` records the tower-off and tower-on runs side by side; every run starts with a preflight and stops if the base is red. `python ct.py seal <scenario>` writes the pre-registration (commit it before the first run), and `python ct.py rescore <results folder>` recomputes every number from the raw outputs.

## What we learned building it

- **Finding is not fixing.** In the first tower-on run the tower raised all six conflicts within seven minutes, but its fix for two diverging time parsers ("share one helper") had both agents write that helper at once. Its next rule, "one agent owns it", failed too: the other agent still needed the function to run its own tests. With isolated branches, every agent that calls shared code needs the code itself, and a shared fix must keep every requirement it merges.
- **Text conflicts are not the point.** Agents adding commands to the same `cli.py` collide in git every time. Both modes resolve those the same way (Savant rewrites only the conflict blocks), so what's left is what the probes measure: code that merges and still doesn't work together.
- **Agents left alone sometimes get it right.** More than once an agent turned down a planted product request on its own (once following a team ADR, once because the change was backwards-incompatible). The benchmark only counts planted conflicts that really appear.
- **Oversight costs time.** A ~1M-token review takes 2 to 11 minutes at high reasoning effort, and agents wait at the commit gate. Snap keeps the number of reviews down by skipping checkpoints where nothing shared changed.
- **An agent can lose the race for a slot, and an empty answer is not an answer.** One agent's first request was refused for concurrency on every retry until it gave up (`runs/sync-active-3`, kept); and under load the API sometimes closed a stream after minutes without sending anything, which a first benchmark run scored as "found nothing" (kept under `bench/results/*-aborted/`). Both are now retried.

## Honesty

- Conflicts are planted on purpose and labelled as planted. The planted lists, probes and tower rules are in `scenarios/`, unchanged since they were sealed.
- The tower can be wrong. Rejected findings (quotes that didn't verify) are kept in every review record, and the benchmark reports findings that matched no planted conflict, for anyone to inspect.
- The rules were refined on sqlite-utils; only the Python-Markdown and scale scenarios came after they were frozen.
- Added after the first split-test results, and labelled that way: the scale scenario.
- The check for whether a planted conflict "really happened" matches patterns anywhere in an agent's work, including messages it received and its own notes. On the scale test that counted the declined datetime request as happened, because both the request and the agent's note turning it down mention epoch milliseconds. The table follows the sealed rule; without that conflict, the one request found 12 of 15.
- Single recordings per held-out scenario: differences of one or two conflicts between conditions are within noise.
- Savant was free during the contest; the ledger reports what the same calls cost at list price ($0.10 / 1M input, $0.01 / 1M cached, $0.50 / 1M output).

## Credits

- [sqlite-utils](https://github.com/simonw/sqlite-utils) by Simon Willison (Apache-2.0) and [Python-Markdown](https://github.com/Python-Markdown/markdown) (BSD) are the demo codebases. They are cloned at run time, not vendored.
- Built with SubQ Savant and Snap for the Contextmaxxing Competition, with help from Claude Code.

MIT License.
