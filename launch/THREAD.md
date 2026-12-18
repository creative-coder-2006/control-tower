# Control Tower: Contextmaxxing launch thread

Ten-post draft. Post 1 carries the video; each later post replies to the one
before it. Numbers are from recorded runs in this repository. Media and video
captions are under `launch/media/`.

**Video:** `media/control-tower-demo.mp4` — rebuilt 133-second explainer with a male
Kokoro narration and burned captions generated from the same spoken script.
It opens on the hook, shows the recorded Python-Markdown run at 90× (labelled
as a replay), then explains the sqlite-utils split test, hidden merge checks,
and how to run the demo.

---

## 1/10 · video: `media/control-tower-demo.mp4`

Four agents. Four green suites. One broken merge.

Control Tower gives SubQ Savant a full-team view, verifies evidence, messages
fixes, and gates affected commits.

Code + demo: https://github.com/creative-coder-2006/control-tower
@subquadratic #BuiltWithSavant #contest

---

## 2/10 · image: `media/02-collision.png`

The bugs live between agents.

In the Python-Markdown repo, one branch adds task-list checkboxes as
`<input>`. Another adds a sanitizer that strips `<input>`. Both branches pass
alone. Merged, the checkboxes vanish.

The issue was in the space between the agents' work.

> Alt text: Two agents' work side by side in the Python-Markdown repository. One branch renders task-list checkboxes as input elements. Another branch's sanitizer allows only a fixed set of tags and drops input. Both branches pass their own tests, but the merged checkboxes disappear. Control Tower quotes the conflicting code and tells the agents what to fix.

---

## 3/10 · image: `media/03-one-request.png`

One Savant request reads the repo, agent tickets, messages, tool results, and
diffs together.

Recorded SQLite Utils review: **1,117,688 tokens** (550K repo, 470K agent
activity, 94K diffs, 3K instructions/issues). About 92% cached; 2–4¢ at list
price.

> Alt text: One recorded SQLite Utils review in a single Savant request: a 550K-token repository snapshot, 470K tokens of agent activity, 94K tokens of diffs, and 3K tokens of instructions and open issues. Total: 1,117,688 tokens, with 1,031,680 read from cache.

---

## 4/10 · image: `media/04-results.png`

We checked the merged code with hidden integration tests the agents never saw.

**Python-Markdown repo, held out with rules frozen:** 2/6 → 6/6

**sqlite-utils repo:** 0/6 → 6/6

*(tower off → tower on)*

> Alt text: Hidden integration checks on merged code, tower off versus on. In the held-out Python-Markdown repository, with the tower's rules frozen before the run, results went from two of six checks to six of six. On the sqlite-utils repository, they went from zero of six to six of six; without the tower, the merged package did not import.

---

## 5/10 · image: `media/05-live.png`

Snap chooses review checkpoints. Savant checks the whole team. Control Tower:

→ quotes both sides and verifies each quote against the source

→ messages each agent with a concrete fix

→ gates only commits affected by an open issue

> Alt text: The Control Tower dashboard during a recorded Python-Markdown run: four agents' live activity, a whole-team review, and coordination issues with verified evidence and messages to the agents involved.

---

## 6/10 · image: `media/06-agent-benchmarks.png`

Same sqlite-utils recording, model, instructions, and checker:

• Per-agent review: **0/45**

• Targeted search: **17/45**

• Full-team review: **42/45**

**45 checks = 15 planted conflict cases × 3 trials.** Not 45 repositories.

> Alt text: A three-way comparison on the sqlite-utils benchmark: per-agent review found zero, targeted search found seventeen, and full-team review found forty-two of forty-five planted-conflict checks. The forty-five checks are fifteen seeded conflict cases evaluated across three trials with the same model, instructions, and checker.

---

## 7/10 · no media

These bugs need evidence from two branches. The full-team request sees every
agent's tickets, messages, repo, and diffs together, then compares assumptions
without guessing which two pieces will conflict.

---

## 8/10 · image: `media/07-verified.png`

Every finding must cite agent code or messages. A checker compares each quote
word for word with the source. Unsupported findings are dropped, so you can
inspect what passed and what did not.

> Alt text: One issue from a recorded run, with exact quotes from two agents, the checker’s word-for-word verification, the resolution, and the message each agent received.

---

## 9/10 · image: `media/08-cli.png`

Try it: install from GitHub, run `ct init`, add your SubQ key, then run
`ct demo` to launch two agents and open the dashboard. `ct team new` creates
Claude Code worktrees; `ct review` checks branches from any tool, including CI.

> Alt text: A terminal showing the install command, `ct init`, and `ct demo`, beside the dashboard from a recorded `ct review` of four branches. The review found three conflicts in one request and verified every quote.

---

## 10/10 · no media

Reviews run at checkpoints, not after every tool step. A recorded review
around one million tokens takes 2–11 minutes; later passes reuse most input
from cache while the agents keep working.

---

## Draft status

This is copy and media prepared for review. It has not been posted or submitted
to the entry form.
