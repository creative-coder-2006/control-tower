import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _git(args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                   check=True, capture_output=True)


@pytest.fixture
def tiny_repo(tmp_path):
    """A two-file git repo to test tools, diffs and snapshots."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def created_at():\n    return now()\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo\nTimestamps are ISO-8601 UTC strings.\n", encoding="utf-8")
    _git(["init", "-q"], repo)
    _git(["config", "core.autocrlf", "false"], repo)
    _git(["add", "-A"], repo)
    _git(["commit", "-q", "-m", "base"], repo)
    return repo


SAMPLE_DIFF_A = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,2 +1,3 @@
 def created_at():
-    return now()
+    # store as ISO-8601 UTC string
+    return now().strftime("%Y-%m-%dT%H:%M:%SZ")
"""

SAMPLE_DIFF_B = """diff --git a/export.py b/export.py
new file mode 100644
index 0000000..3333333
--- /dev/null
+++ b/export.py
@@ -0,0 +1,3 @@
+def changed_since(rows, since_ms):
+    # updated_at is epoch milliseconds
+    return [r for r in rows if r["updated_at"] > since_ms]
"""


@pytest.fixture
def team():
    events = [
        {"seq": 1, "t": 0.0, "agent": "A", "kind": "task", "title": "Timestamps", "text": "Add created_at."},
        {"seq": 2, "t": 1.0, "agent": "B", "kind": "task", "title": "Export", "text": "Export changed rows."},
        {"seq": 3, "t": 5.0, "agent": "B", "kind": "message", "sender": "product manager",
         "text": "Compare updated_at as epoch milliseconds, the mobile app needs it."},
        {"seq": 4, "t": 9.0, "agent": "A", "kind": "assistant", "text": "I will store created_at as an ISO-8601 UTC string.",
         "reasoning": ""},
        {"seq": 5, "t": 10.0, "agent": "tower", "kind": "triage", "p": 0.9},
    ]
    diffs = {"A": SAMPLE_DIFF_A, "B": SAMPLE_DIFF_B}
    repo_files = {"app.py": "def created_at():\n    return now()\n",
                  "README.md": "# Demo\nTimestamps are ISO-8601 UTC strings.\n"}
    return events, diffs, repo_files
