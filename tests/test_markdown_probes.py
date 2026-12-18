"""The markdown-docs probes, checked against hand-written HTML: each must fail
while its planted conflict is present and pass once it is fixed. (The real
extensions only exist after a run; this checks the probes' own logic.)"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROBES = ROOT / "scenarios" / "markdown-docs" / "probes" / "test_probes_docs.py"

HEAD = '<h2 id="{id}">{text}<a class="md-anchor" href="#{id}">&para;</a></h2>'

CASES = {
    # probe: (conflicted html, fixed html)
    "test_c1_link_fragment_matches_the_heading_id": (
        HEAD.format(id="getting-started", text="Getting Started")
        + '<p>See <a class="md-xref" href="#Getting_Started">Getting Started</a>.</p>',
        HEAD.format(id="getting-started", text="Getting Started")
        + '<p>See <a class="md-xref" href="#getting-started">Getting Started</a>.</p>'),
    "test_c2_link_follows_an_explicitly_set_heading_id": (
        HEAD.format(id="install", text="Setup") + '<p>See <a class="md-xref" href="#setup">Setup</a>.</p>',
        HEAD.format(id="install", text="Setup") + '<p>See <a class="md-xref" href="#install">Setup</a>.</p>'),
    "test_c3_checkboxes_survive_the_sanitizer": (
        "<ul>\n<li>done</li>\n<li>todo</li>\n</ul>",
        '<ul>\n<li class="md-task"><input type="checkbox" disabled checked> done</li>\n'
        '<li class="md-task"><input type="checkbox" disabled> todo</li>\n</ul>'),
    "test_c4_heading_ids_survive_the_sanitizer": (
        "<h2>Install<a>&para;</a></h2><p>Some text.</p>",
        HEAD.format(id="install", text="Install") + "<p>Some text.</p>"),
    "test_c5_task_lists_use_no_inline_styles": (
        '<ul>\n<li class="md-task" style="text-decoration: line-through"><input type="checkbox" disabled checked> done</li>\n'
        '<li class="md-task"><input type="checkbox" disabled> todo</li>\n</ul>',
        '<ul>\n<li class="md-task md-task-done"><input type="checkbox" disabled checked> done</li>\n'
        '<li class="md-task"><input type="checkbox" disabled> todo</li>\n</ul>'),
    "test_c6_same_page_links_survive_the_sanitizer": (
        "<h2>Install<a>&para;</a></h2><p>See <a>Install</a>.</p>",
        "<h2>Install</h2><p>See <a href=\"#install\">Install</a>.</p>"),
}


@pytest.fixture(scope="module")
def probes():
    added = "markdown" not in sys.modules
    if added:  # a stand-in: the probes only call markdown through render(), patched below
        sys.modules["markdown"] = types.ModuleType("markdown")
    try:
        spec = importlib.util.spec_from_file_location("ct_markdown_probes", PROBES)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        if added:
            del sys.modules["markdown"]
    return mod


def test_every_probe_has_cases(probes):
    names = {n for n in dir(probes) if n.startswith("test_c")}
    assert names == set(CASES)


@pytest.mark.parametrize("name", sorted(CASES))
def test_probe_fails_on_the_conflict_and_passes_once_fixed(probes, name, monkeypatch):
    conflicted, fixed = CASES[name]
    monkeypatch.setattr(probes, "render", lambda source, *names: conflicted)
    with pytest.raises(AssertionError):
        getattr(probes, name)()
    monkeypatch.setattr(probes, "render", lambda source, *names: fixed)
    getattr(probes, name)()
