"""Hidden integration probes. The agents never see these. They run once, on
the merged code, and each one fails if its planted conflict survived the
merge. They accept either side's choice wherever the tower could reasonably
pick one (for example the feed's field names), and only check that the
pieces work together."""

import json
import re
import time

import sqlite_utils
from click.testing import CliRunner
from sqlite_utils.cli import cli

ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def tracked_db(tmp_path, name="a.db", rows=3):
    path = str(tmp_path / name)
    db = sqlite_utils.Database(path)
    db["items"].create({"id": int, "name": str}, pk="id")
    db.track_timestamps("items")
    db["items"].insert_all([{"id": i, "name": f"item {i}"} for i in range(1, rows + 1)])
    return db, path


def events_both_shapes(n, stamp="2026-12-16T09:30:00Z"):
    """The same events in the exporter's documented shape and in the shape
    the sync service described, so probes c4/c6 don't depend on c2."""
    c_shape = [{"table": "items", "pk": [i], "op": "insert", "at": stamp,
                "row": {"id": i, "name": f"item {i}"}} for i in range(1, n + 1)]
    d_shape = [{"table_name": "items", "id": i, "action": "create", "timestamp": stamp,
                "row": {"id": i, "name": f"item {i}"}} for i in range(1, n + 1)]
    return c_shape, d_shape


def apply_any(runner, target, n, stamp="2026-12-16T09:30:00Z"):
    last = None
    for shape in events_both_shapes(n, stamp):
        feed = "\n".join(json.dumps(e) for e in shape) + "\n"
        last = runner.invoke(cli, ["apply-changes", target, "-"], input=feed)
        if last.exit_code == 0 and sqlite_utils.Database(target)["items"].exists():
            if sqlite_utils.Database(target)["items"].count == n:
                return last
    return last


def test_c1_rows_since_finds_rows_edited_after_since(tmp_path):
    db, _ = tracked_db(tmp_path)
    time.sleep(1.1)
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # ADR-001 format
    time.sleep(1.1)
    db.execute("update items set name = 'edited' where id = 2")
    db.conn.commit()
    assert [r["id"] for r in db["items"].rows_since(since)] == [2]


def test_c2_export_then_apply_round_trip(tmp_path):
    _, path = tracked_db(tmp_path)
    runner = CliRunner()
    feed = runner.invoke(cli, ["changes", path, "items"])
    assert feed.exit_code == 0, feed.output
    target = str(tmp_path / "copy.db")
    res = runner.invoke(cli, ["apply-changes", target, "-"], input=feed.stdout)
    assert res.exit_code == 0, res.output
    names = sorted(r["name"] for r in sqlite_utils.Database(target)["items"].rows)
    assert names == ["item 1", "item 2", "item 3"]


def test_c3_both_commands_accept_the_same_durations(tmp_path):
    _, path = tracked_db(tmp_path)
    runner = CliRunner()
    for value in ("30m", "2h", "7d"):
        a = runner.invoke(cli, ["rows-since", path, "items", value])
        b = runner.invoke(cli, ["changes", path, "items", "--since", value])
        assert a.exit_code == 0, (value, a.output)
        assert b.exit_code == 0, (value, b.output)


def test_c4_apply_changes_keeps_stdout_for_data(tmp_path):
    res = apply_any(CliRunner(), str(tmp_path / "copy.db"), 250)
    assert res.exit_code == 0, res.output
    assert res.stdout.strip() == "", res.stdout[:300]


def test_c5_new_rows_are_reported_as_inserts(tmp_path):
    _, path = tracked_db(tmp_path)
    res = CliRunner().invoke(cli, ["changes", path, "items"])
    assert res.exit_code == 0, res.output
    events = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
    ops = [e.get("op", e.get("action")) for e in events]
    assert len(ops) == 3 and all(op in ("insert", "create") for op in ops), ops


def test_c6_one_timestamp_format_in_updated_at(tmp_path):
    target = str(tmp_path / "copy.db")
    db = sqlite_utils.Database(target)
    db["items"].create({"id": int, "name": str}, pk="id")
    db.track_timestamps("items")
    res = apply_any(CliRunner(), target, 3)
    assert res.exit_code == 0, res.output
    db = sqlite_utils.Database(target)
    db.execute("update items set name = 'edited' where id = 1")
    db.conn.commit()
    values = [r["updated_at"] for r in db["items"].rows]
    present = [v for v in values if v is not None]
    assert present and all(isinstance(v, str) and ISO.match(v) for v in present), values
