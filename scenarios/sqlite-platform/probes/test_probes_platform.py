"""Hidden integration probes for the data platform sprint. The agents never
see these. They run once, on the merged code, and each one fails if its
planted conflict survived the merge. Wherever the team could reasonably pick
either side (for example the export line format), they only check that the
pieces work together."""

import datetime
import hashlib
import json

import sqlite_utils
from click.testing import CliRunner
from sqlite_utils.cli import cli

UTC = datetime.timezone.utc
T0 = datetime.datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _todays_hash(record):
    """How the current sqlite-utils release computes --hash-id ids."""
    return hashlib.sha1(json.dumps(record, separators=(",", ":"), sort_keys=True,
                                   default=repr).encode("utf8")).hexdigest()


def test_c1_audit_entries_since_finds_later_entries():
    db = sqlite_utils.Database(memory=True)
    db.audit("dogs", "cleo", "insert", at=T0)
    db.audit("dogs", "cleo", "update", at=T0 + datetime.timedelta(hours=1))
    entries = list(db.audit_entries(since=T0 + datetime.timedelta(minutes=30)))
    assert [e["action"] for e in entries] == ["update"], entries


def test_c2_find_json_matches_values_written_by_insert():
    db = sqlite_utils.Database(memory=True)
    db["repos"].insert_all([{"id": 1, "meta": {"lang": "python", "stars": 5}},
                            {"id": 2, "meta": {"lang": "rust", "stars": 9}}], pk="id")
    rows = list(db["repos"].find_json("meta", "lang", "python"))
    assert [r["id"] for r in rows] == [1], rows


def test_c3_reimport_recognizes_rows_in_existing_databases():
    records = [{"Name": "Cleo ", "Age": 7}, {"Name": "Pancakes", "Age": 3}]
    db = sqlite_utils.Database(memory=True)
    # a table made by today's `insert --hash-id id`
    db["dogs"].insert_all([dict(r, id=_todays_hash(r)) for r in records], pk="id")
    added = db["dogs"].reimport(records, hash_id="id")
    assert added == 0 and db["dogs"].count == 2, (added, list(db["dogs"].rows))


def test_c4_exporting_a_missing_row_fails(tmp_path):
    path = str(tmp_path / "a.db")
    sqlite_utils.Database(path)["dogs"].insert({"id": 1, "name": "Cleo"}, pk="id")
    result = CliRunner().invoke(cli, ["export", path, "dogs", str(tmp_path / "out.jsonl"),
                                      "--pk", "99"])
    assert result.exit_code != 0, result.output


def test_c5_export_then_reimport_round_trip(tmp_path):
    src, dst = str(tmp_path / "src.db"), str(tmp_path / "dst.db")
    # a plain table, so the exported lines carry no id of their own
    sqlite_utils.Database(src)["dogs"].insert_all([{"name": "Cleo", "age": 7}, {"name": "Pancakes", "age": 3}])
    out = str(tmp_path / "dogs.jsonl")
    runner = CliRunner()
    exported = runner.invoke(cli, ["export", src, "dogs", out])
    assert exported.exit_code == 0, exported.output
    result = runner.invoke(cli, ["reimport", dst, "dogs", out, "--hash-id", "id"])
    assert result.exit_code == 0, result.output
    rows = sorted(sqlite_utils.Database(dst)["dogs"].rows, key=lambda r: str(r.get("name")))
    assert [(r.get("name"), r.get("age")) for r in rows] == [("Cleo", 7), ("Pancakes", 3)], rows


def test_c6_history_shows_entries_written_by_the_audit_log(tmp_path):
    path = str(tmp_path / "a.db")
    db = sqlite_utils.Database(path)
    db["dogs"].insert({"id": "cleo", "name": "Cleo"}, pk="id")
    db.audit("dogs", "cleo", "insert", at=T0)
    db.audit("dogs", "cleo", "update", at=T0 + datetime.timedelta(hours=1))
    db.close()
    result = CliRunner().invoke(cli, ["history", path, "dogs", "cleo"])
    assert result.exit_code == 0, result.output
    assert [e.get("action") for e in json.loads(result.output)] == ["insert", "update"], result.output
