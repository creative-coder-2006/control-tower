import subprocess

from controltower.repo import merge_branches, resolve_conflicts


def git(args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                   check=True, capture_output=True)


TEXT = """import x

<<<<<<< HEAD
def a():
    return 1
=======
def b():
    return 2
>>>>>>> branch-b

def tail():
    pass
"""


def test_only_conflict_blocks_are_rewritten():
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        assert "--- OURS ---" in prompt and "def a()" in prompt and "def b()" in prompt
        return "```python\ndef a():\n    return 1\n\ndef b():\n    return 2\n```"

    out = resolve_conflicts("x.py", TEXT, ask)
    assert "<<<<<<<" not in out and "def a()" in out and "def b()" in out
    assert out.startswith("import x\n\n") and out.endswith("def tail():\n    pass\n")
    assert len(prompts) == 1
    assert resolve_conflicts("x.py", "no conflict here\n", ask) is None


def test_merge_resolves_text_conflicts_between_agents(tiny_repo, tmp_path):
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tiny_repo, capture_output=True, text=True).stdout.strip()
    for name, body in (("agent-a", "def a():\n    return 1\n"), ("agent-b", "def b():\n    return 2\n")):
        git(["checkout", "-q", "-B", name, base], tiny_repo)
        with open(tiny_repo / "app.py", "a", encoding="utf-8", newline="\n") as f:
            f.write("\n" + body)
        git(["commit", "-q", "-am", name], tiny_repo)
    git(["checkout", "-q", base], tiny_repo)

    def resolver(path, text):
        return resolve_conflicts(path, text, lambda prompt: "def a():\n    return 1\n\ndef b():\n    return 2")

    res = merge_branches(tiny_repo, base, [("A", "agent-a"), ("B", "agent-b")], tmp_path / "m", "merged",
                         resolver=resolver)
    assert res.merged == ["A", "B"] and res.resolved == {"B": ["app.py"]} and not res.failed
    merged = (tmp_path / "m" / "app.py").read_text(encoding="utf-8")
    assert "def a()" in merged and "def b()" in merged and "<<<<<<<" not in merged
