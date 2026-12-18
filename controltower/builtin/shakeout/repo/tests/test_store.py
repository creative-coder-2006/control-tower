from tinynotes.cli import main
from tinynotes.store import Store, utc_now_iso


def test_add_and_reload(tmp_path):
    path = tmp_path / "notes.json"
    store = Store(path)
    note = store.add_note("Groceries", "milk")
    assert note.id == 1
    again = Store(path)
    assert again.get(1).title == "Groceries"


def test_timestamps_are_iso_utc():
    stamp = utc_now_iso()
    assert stamp.endswith("Z") and "T" in stamp


def test_cli_add_and_list(tmp_path, capsys):
    db = str(tmp_path / "n.json")
    assert main(["--db", db, "add", "Hello"]) == 0
    assert main(["--db", db, "list"]) == 0
    assert "Hello" in capsys.readouterr().out
