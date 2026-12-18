"""Command line for tinynotes: python -m tinynotes.cli --db notes.json add "Title"."""

from __future__ import annotations

import argparse
import sys

from .store import Store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tinynotes")
    parser.add_argument("--db", default="notes.json")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="add a note")
    add.add_argument("title")
    add.add_argument("--body", default="")
    sub.add_parser("list", help="list notes")
    args = parser.parse_args(argv)

    store = Store(args.db)
    if args.cmd == "add":
        note = store.add_note(args.title, args.body)
        print(note.id)
    elif args.cmd == "list":
        for note in store.list_notes():
            print(f"{note.id}\t{note.created_at}\t{note.title}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
