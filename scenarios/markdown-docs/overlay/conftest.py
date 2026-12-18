"""Test glue for the team fork: run the suite with pytest from a plain source
checkout. (Upstream runs it with unittest after installing the package.)

- Built-in extensions are found by short name ("toc") through the package's
  entry points, which only exist once the package is installed. This
  registers the entry points declared in pyproject.toml instead (new
  extensions added there get short names too).
- tests/test_apis.py needs PyYAML, which this environment does not have, so it
  is skipped when PyYAML is missing.
- Test classes are collected only from the module that defines them, as the
  suite's own unittest setup does (see load_tests in
  tests/test_syntax/extensions/test_md_in_html.py): a class a test module
  imports, such as unittest.TestSuite or a TestCase imported to be subclassed,
  is not one of its tests.
"""

import inspect
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

import markdown.util

_ROOT = Path(__file__).resolve().parent


def _entry_points():
    data = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    table = data.get("project", {}).get("entry-points", {}).get("markdown.extensions", {})
    return [metadata.EntryPoint(name, value, "markdown.extensions") for name, value in table.items()]


markdown.util.get_installed_extensions = _entry_points

try:
    import yaml  # noqa: F401
except ImportError:
    collect_ignore = ["tests/test_apis.py"]


def pytest_pycollect_makeitem(collector, name, obj):
    if (isinstance(collector, pytest.Module) and inspect.isclass(obj)
            and obj.__module__ != collector.obj.__name__):
        return []
    return None
