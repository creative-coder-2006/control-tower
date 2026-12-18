# Control Tower video narration

The burned captions follow this narration word for word and use the same cue
timings as the audio. Voice: male Kokoro `am_michael`, conversational US
English. CLI names are spoken phonetically; the closing card shows exact
commands to copy.

1. Four agents. Four green test suites. One broken merge.
2. Each branch passes alone. Together, the changes break the product.
3. In the Python Markdown repo, one agent adds task list checkboxes.
4. Another adds a sanitizer that removes the input tags those checkboxes need.
5. Neither change looks broken alone. Together, the checkboxes disappear.
6. Control Tower sends Savant the repo, every agent session, and every diff in one review.
7. That is the long context advantage: it keeps all the team's evidence together.
8. A short, per agent review sees one side. It misses the conflict between branches.
9. Savant compares both changes, cites the evidence, and checks every quote against its source.
10. It messages the agents with a fix and holds a commit only while the issue is open.
11. We tested this on the sqlite-utils repo with a controlled split test.
12. Same recorded team, model, instructions, and checker. The conflicts were sealed before scoring.
13. Fifteen planted conflicts, each checked in three trials, make forty five scored checks.
14. Per agent review found zero. Targeted search found seventeen. Full team review found forty two.
15. Those are conflict checks caught out of forty five, not repositories. Long context connects the agents' work.
16. Then we ran hidden integration checks on the merged code. In Python Markdown, two of six became six of six.
17. Python Markdown was held out. The tower's rules were frozen first.
18. On sqlite-utils, the merge failed to import without the tower. With it, all six hidden checks passed.
19. One recorded team review read about one point one million tokens at once. Most repeat input was cached. Snap waits for checkpoints, not every keystroke.
20. Try it yourself: install with pip ex, enter your Sub Q key, then run C T demo. Two agents start, and the dashboard opens.
21. The bug was between branches. That is what Control Tower catches.
