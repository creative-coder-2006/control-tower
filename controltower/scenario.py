"""Scenario definitions: a base repository, one ticket per agent, scheduled
messages, the pre-registered planted conflicts and the hidden probes."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .config import CACHE, ROOT

SCENARIOS = ROOT / "scenarios"                         # research scenarios (source checkout)
BUILTIN = Path(__file__).resolve().parent / "builtin"  # shipped with the package (ct demo)


@dataclass
class Scenario:
    name: str
    dir: Path
    title: str
    repo_url: str
    repo_path: Path
    base_ref: str
    python: str
    test_command: list[str]
    visible_tests: list[str]
    kickoff: str
    agents: list[dict]
    snapshot_skip: list[str] = field(default_factory=list)
    max_steps: int = 30
    planted_file: str = "planted.json"
    probes_dir: str = "probes"
    init_from: str | None = None
    overlay: str | None = None
    overlay_branch: str = "ct-team-base"
    overlay_message: str = "Team docs"

    @property
    def agent_ids(self) -> list[str]:
        return [a["id"] for a in self.agents]

    def ensure_repo(self) -> None:
        """Bundled repos are copied and committed on first use. Upstream repos
        must be cloned first; an overlay (the team's own docs) is committed on
        a branch on top of the pinned upstream commit, and that branch becomes
        the base every agent starts from."""
        ident = ["-c", "user.name=Control Tower", "-c", "user.email=tower@control-tower.local"]

        def git(*args):
            return subprocess.run(["git", *args], cwd=self.repo_path, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace")

        if not self.repo_path.exists():
            if not self.init_from:
                raise SystemExit(f"Clone {self.repo_url} into {self.repo_path} first "
                                 f"(git clone {self.repo_url} {self.repo_path})")
            src = self.dir / self.init_from
            shutil.copytree(src if src.exists() else ROOT / self.init_from, self.repo_path)
            for args in (["init", "-q"], ["config", "core.autocrlf", "false"], ["add", "-A"],
                         [*ident, "commit", "-q", "-m", "base"]):
                git(*args).check_returncode()
        from .repo import prepare_base_repo
        prepare_base_repo(self.repo_path)  # LF checkout before anything is committed
        if self.overlay:
            exists = git("rev-parse", "--verify", "--quiet", f"refs/heads/{self.overlay_branch}")
            if exists.returncode != 0:
                git("checkout", "-q", "-B", self.overlay_branch, self.base_ref).check_returncode()
                shutil.copytree(ROOT / self.overlay, self.repo_path, dirs_exist_ok=True)
                git("add", "-A").check_returncode()
                git(*ident, "commit", "-q", "-m", self.overlay_message).check_returncode()
            self.base_ref = self.overlay_branch

    def fill(self, cmd: list[str], **extra) -> list[str]:
        values = {"python": self.python, **extra}
        out = []
        for part in cmd:
            for k, v in values.items():
                part = part.replace("{" + k + "}", v)
            out.append(part)
        return out

    def planted(self) -> dict:
        return json.loads((self.dir / self.planted_file).read_text(encoding="utf-8"))

    def planted_hash(self) -> str:
        return hashlib.sha256((self.dir / self.planted_file).read_bytes()).hexdigest()

    def probes_hash(self) -> str:
        h = hashlib.sha256()
        for p in sorted((self.dir / self.probes_dir).glob("*.py")):
            h.update(p.name.encode() + b"\0" + p.read_bytes())
        return h.hexdigest()


def _resolve_python(spec: str) -> str:
    if not spec or spec == "python":
        return sys.executable
    p = (ROOT / spec)
    return str(p) if p.exists() else spec


def _repo_path(spec: str) -> Path:
    """Scenario repos named .cache/<name> live in the active cache folder (the
    checkout's .cache, or ~/.control-tower/cache once installed)."""
    rel = spec.replace("\\", "/")
    if rel.startswith(".cache/"):
        return (CACHE / rel[len(".cache/"):]).resolve()
    return (ROOT / spec).resolve()


def load(name_or_path: str) -> Scenario:
    d = Path(name_or_path)
    if not d.exists():
        d = SCENARIOS / name_or_path
    if not d.exists():
        d = BUILTIN / name_or_path
    cfg = json.loads((d / "scenario.json").read_text(encoding="utf-8"))
    repo = cfg["repo"]
    return Scenario(
        name=cfg["name"], dir=d, title=cfg.get("title", cfg["name"]),
        repo_url=repo["url"], repo_path=_repo_path(repo["path"]), base_ref=repo["ref"],
        python=_resolve_python(cfg.get("python", "python")),
        test_command=cfg["test_command"], visible_tests=cfg["visible_tests"],
        kickoff=cfg["kickoff"], agents=cfg["agents"],
        snapshot_skip=cfg.get("snapshot_skip", []), max_steps=cfg.get("max_steps", 30),
        planted_file=cfg.get("planted", "planted.json"), probes_dir=cfg.get("probes", "probes"),
        init_from=repo.get("init_from"), overlay=repo.get("overlay"),
        overlay_branch=repo.get("overlay_branch", "ct-team-base"),
        overlay_message=repo.get("overlay_message", "Team docs"))
