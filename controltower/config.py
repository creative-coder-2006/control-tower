"""Settings and where things live.

A source checkout (the repository, with ct.py) keeps everything inside the
repository: recorded runs, cloned scenario repos, agent worktrees. An
installed copy (pip or pipx) keeps user data in ~/.control-tower instead, or
wherever CT_HOME points; setting CT_HOME also moves a checkout's data there.

The SubQ API key comes from, in order: the SUBQ_API_KEY environment variable,
a .env file in a source checkout, then ~/.control-tower/config.json (written
by `ct init`)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_CHECKOUT = (ROOT / "ct.py").is_file()
HOME = Path(os.environ["CT_HOME"]).expanduser() if os.environ.get("CT_HOME") else Path.home() / ".control-tower"
IN_REPO = SOURCE_CHECKOUT and not os.environ.get("CT_HOME")
CACHE = ROOT / ".cache" if IN_REPO else HOME / "cache"
RUNS = ROOT / "runs" if IN_REPO else HOME / "runs"
WORKTREES = ROOT / ".worktrees" if IN_REPO else HOME / "worktrees"
CONFIG_FILE = HOME / "config.json"


def launcher() -> str:
    """The command that runs `ct` from any folder (Claude Code hooks use it)."""
    py = f'"{sys.executable}"'
    return f'{py} "{ROOT / "ct.py"}"' if SOURCE_CHECKOUT else f"{py} -m controltower"


def read_config() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(values: dict) -> Path:
    """Merge values into ~/.control-tower/config.json, readable only by you
    where the platform allows it."""
    data = read_config()
    data.update(values)
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_FILE, 0o600)
    except OSError:
        pass
    return CONFIG_FILE


def api_key_source() -> str | None:
    """Where the API key would come from, without revealing it."""
    if os.environ.get("SUBQ_API_KEY") and not _from_dotenv.get("SUBQ_API_KEY"):
        return "the SUBQ_API_KEY environment variable"
    if _from_dotenv.get("SUBQ_API_KEY"):
        return f".env in {ROOT}"
    if read_config().get("api_key"):
        return str(CONFIG_FILE)
    return None


def _path_patterns():
    import re
    pats = []
    s = str(ROOT)
    for v in {s, s.replace("\\", "/"), s.replace("\\", "\\\\")}:
        pats.append((re.compile(re.escape(v), re.IGNORECASE), "<project>"))
    h = str(Path.home())
    for v in {h, h.replace("\\", "/"), h.replace("\\", "\\\\")}:
        pats.append((re.compile(re.escape(v), re.IGNORECASE), "~"))
    # pytest's temp folders carry the account name: .../pytest-of-<user>/...
    pats.append((re.compile(r"pytest-of-" + re.escape(Path.home().name), re.IGNORECASE), "pytest-of-user"))
    return pats  # project first: it lives under home


def _path_tails() -> list[tuple[str, str]]:
    """A tool's output can be cut mid-path ("[... earlier output omitted ...]"),
    leaving the project path without its start. Every tail of the project path
    that keeps at least its last two folders, in each separator style, longest
    first. (Two, not three: in a short path such as ~/Desktop/project the third
    folder from the end is the account name itself.)"""
    parts = list(ROOT.parts[1:])
    tails = []
    for k in range(0, len(parts) - 1):
        for sep in ("\\\\", "\\", "/"):  # JSON-escaped Windows, Windows, POSIX
            tails.append((sep.join(parts[k:]).lower(), sep))
    return tails


_PATH_PATTERNS = _path_patterns()
_PATH_TAILS = _path_tails()
_NOT_IN_NAME = set(" \t\r\n\"'\\/")


def _cut_tails(text: str) -> str:
    """Replace truncated project paths, plus the partial folder name in front
    of them (which may be part of the account name). Literal search, so it
    stays fast on long logs."""
    low = text.lower()
    for tail, sep in _PATH_TAILS:
        if tail not in low:
            continue
        out, pos = [], 0
        while True:
            i = low.find(tail, pos)
            if i < 0:
                break
            j = i
            if text[j - len(sep):j] == sep:  # the separator before the tail...
                j -= len(sep)
                k = j
                while k > pos and j - k < 64 and text[k - 1] not in _NOT_IN_NAME:
                    k -= 1  # ...and the partial folder name before that
                j = k
            out.append(text[pos:j])
            out.append("<project>")
            pos = i + len(tail)
        out.append(text[pos:])
        text = "".join(out)
        low = text.lower()
    return text


def scrub(obj):
    """Replace local absolute paths (project folder, home folder) in logs and
    receipts, so recorded runs can be published without personal details."""
    if isinstance(obj, str):
        for rx, label in _PATH_PATTERNS:
            obj = rx.sub(label, obj)
        return _cut_tails(obj)
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


_from_dotenv: dict[str, str] = {}


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Read KEY=VALUE lines into os.environ without overriding real env vars."""
    if not SOURCE_CHECKOUT or not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value
            _from_dotenv[key] = value


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    api_key: str
    base_url: str = "https://api.subq.ai/v1"
    savant_model: str = "subq-savant-1.4"
    snap_model: str = "subq-snap-1.3"
    # Worker agents default to Savant too; point them at any OpenAI-compatible
    # endpoint with CT_WORKER_BASE_URL / CT_WORKER_API_KEY / CT_WORKER_MODEL.
    worker_base_url: str = "https://api.subq.ai/v1"
    worker_api_key: str = ""
    worker_model: str = "subq-savant-1.4"
    worker_effort: str = "low"
    tower_effort: str = "high"
    # List-price spend cap across all runs (USD). Savant is free during the
    # promo, but the ledger always tracks what the same calls would cost.
    spend_cap_usd: float = 40.0
    # Savant default organization limits (docs.subq.ai/using-the-api/rate-limits).
    savant_concurrency: int = 10
    savant_concurrent_input: int = 5_000_000
    savant_input_tpm: int = 5_000_000
    savant_rpm: int = 250
    # Under heavy load Savant answers the HTTP headers at once and then sends
    # nothing until the request reaches the front of the queue (observed:
    # 17 minutes for a one-word reply), so both timeouts are generous.
    request_timeout: float = 3600.0   # whole request, seconds
    idle_timeout: float = 2400.0      # no bytes for this long = dead connection


def settings() -> Settings:
    load_dotenv()
    cfg = read_config()
    key = os.environ.get("SUBQ_API_KEY") or cfg.get("api_key", "")
    return Settings(
        api_key=key,
        base_url=_env("SUBQ_BASE_URL", "https://api.subq.ai/v1"),
        savant_model=_env("CT_SAVANT_MODEL", "subq-savant-1.4"),
        snap_model=_env("CT_SNAP_MODEL", "subq-snap-1.3"),
        worker_base_url=_env("CT_WORKER_BASE_URL", _env("SUBQ_BASE_URL", "https://api.subq.ai/v1")),
        worker_api_key=_env("CT_WORKER_API_KEY", key),
        worker_model=_env("CT_WORKER_MODEL", "subq-savant-1.4"),
        worker_effort=_env("CT_WORKER_EFFORT", "low"),
        tower_effort=_env("CT_TOWER_EFFORT", cfg.get("tower_effort", "high")),
        spend_cap_usd=float(_env("CT_SPEND_CAP_USD", str(cfg.get("spend_cap_usd", 40)))),
        request_timeout=float(_env("CT_REQUEST_TIMEOUT", "3600")),
        idle_timeout=float(_env("CT_IDLE_TIMEOUT", "2400")),
    )
