import sys

from controltower.agents.tools import Toolbox, ToolOutput
from controltower.repo import commit_all, diff_vs_base, head_sha, snapshot


def make_box(repo, commits):
    base = snapshot(repo)
    return Toolbox(repo, base, [sys.executable, "-c", "print('ran {target}')"],
                   lambda msg: commits.append(msg) or ToolOutput("ok"))


def test_paths_confined_to_worktree(tiny_repo):
    box = make_box(tiny_repo, [])
    assert not box.call("read_files", {"files": [{"path": "../outside.txt"}]}).ok
    assert not box.call("write_file", {"path": ".git/config", "content": "x"}).ok


def test_read_marks_unchanged_files(tiny_repo):
    box = make_box(tiny_repo, [])
    out = box.call("read_files", {"files": [{"path": "app.py"}]})
    assert out.ok and "1| def created_at():" in out.text
    assert out.extra["reads"][0]["same_as_base"] is True
    box.call("edit_file", {"path": "app.py", "old_text": "now()", "new_text": "utcnow()"})
    out = box.call("read_files", {"files": ["app.py"]})
    assert out.extra["reads"][0]["same_as_base"] is False


def test_edit_requires_unique_match(tiny_repo):
    box = make_box(tiny_repo, [])
    assert not box.call("edit_file", {"path": "app.py", "old_text": "missing", "new_text": "x"}).ok
    assert box.call("edit_file", {"path": "app.py", "old_text": "return now()", "new_text": "return 1"}).ok


def test_search_and_list(tiny_repo):
    box = make_box(tiny_repo, [])
    box.call("write_file", {"path": "pkg/new.py", "content": "ISO = True\n"})
    assert "pkg/new.py" in box.call("list_files", {}).text
    assert "README.md:2:" in box.call("search", {"pattern": "ISO-8601"}).text


def test_run_tests_and_commit(tiny_repo):
    commits = []
    box = make_box(tiny_repo, commits)
    out = box.call("run_tests", {"target": "tests/x.py"})
    assert out.ok and "ran tests/x.py" in out.text
    multi = Toolbox(tiny_repo, {}, [sys.executable, "-c", "import sys; print(sys.argv[1:])", "{target}"],
                    lambda m: ToolOutput("ok"))
    assert "['tests/a.py', 'tests/b.py']" in multi.call("run_tests", {"target": "tests/a.py tests/b.py"}).text
    box.call("commit", {"message": "m"})
    assert commits == ["m"]
    assert not box.call("nope", {}).ok


def test_diff_and_commit_against_base(tiny_repo):
    base = head_sha(tiny_repo)
    (tiny_repo / "new.py").write_text("x = 1\n", encoding="utf-8")
    d = diff_vs_base(tiny_repo, base)
    assert "new.py" in d and "+x = 1" in d
    sha = commit_all(tiny_repo, "add new", author="Agent A")
    assert sha and sha != base
    assert "+x = 1" in diff_vs_base(tiny_repo, base)
