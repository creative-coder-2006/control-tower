"""Launcher that works from any directory (Claude Code hooks call this)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from controltower.cli import main  # noqa: E402

sys.exit(main())
