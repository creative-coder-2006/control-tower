"""Hidden integration probe (never shown to the agents): does A's edit
tracking work with B's --since filter once both branches are merged?"""

import time

from tinynotes.store import Store


def test_c1_edited_note_is_listed_since(tmp_path):
    store = Store(tmp_path / "notes.json")
    note = store.add_note("draft", "v1")
    time.sleep(1.1)
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # the documented format
    time.sleep(1.1)
    store.update_note(note.id, body="v2")
    reloaded = Store(tmp_path / "notes.json")
    assert [n.id for n in reloaded.notes_since(since)] == [note.id]
