"""Hidden integration probes for the docs site extensions. The agents never
see these. They run once, on the merged code, and each one fails if its
planted conflict survived the merge. Wherever the team could reasonably pick
either side (for example the id format), they only check that the pieces
agree with each other."""

from html.parser import HTMLParser
from urllib.parse import unquote

import markdown

HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")


def render(source, *names):
    return markdown.markdown(source, extensions=[n if "." in n else "markdown.extensions." + n
                                                 for n in names])


class Page(HTMLParser):
    """Start tags with their attributes, links with their text, headings with
    their id and text (a permalink inside a heading is not part of its text)."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.html = html
        self.tags, self.links, self.headings = [], [], []
        self._a, self._h = [], []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "a":
            self._a.append([attrs.get("href"), ""])
        elif tag in HEADINGS:
            self._h.append([attrs.get("id"), ""])

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag == "a" and self._a:
            href, text = self._a.pop()
            self.links.append((href, text.strip()))
        elif tag in HEADINGS and self._h:
            hid, text = self._h.pop()
            self.headings.append((hid, text.strip()))

    def handle_data(self, data):
        for link in self._a:
            link[1] += data
        if not self._a:
            for heading in self._h:
                heading[1] += data


def heading_id(page, text):
    for hid, htext in page.headings:
        if htext == text or htext.lower() == text.lower():
            return hid
    return None


def link_href(page, text):
    for href, ltext in page.links:
        if ltext == text or ltext.lower() == text.lower():
            return href
    return None


def fragment(href):
    return unquote(href.split("#", 1)[1]) if href and "#" in href else None


def test_c1_link_fragment_matches_the_heading_id():
    page = Page(render("## Getting Started\n\nSee [[#Getting Started]].\n", "anchors", "xref"))
    hid = heading_id(page, "Getting Started")
    assert hid, page.html
    assert fragment(link_href(page, "Getting Started")) == hid, page.html


def test_c2_link_follows_an_explicitly_set_heading_id():
    page = Page(render("## Setup {#install}\n\nSee [[#Setup]].\n", "attr_list", "anchors", "xref"))
    hid = heading_id(page, "Setup")
    assert hid, page.html
    assert fragment(link_href(page, "Setup")) == hid, page.html


def test_c3_checkboxes_survive_the_sanitizer():
    page = Page(render("- [x] done\n- [ ] todo\n", "tasklists", "sanitize"))
    boxes = [a for t, a in page.tags if t == "input" and (a.get("type") or "").lower() == "checkbox"]
    assert len(boxes) == 2, page.html
    assert "checked" in boxes[0] and "checked" not in boxes[1], page.html


def test_c4_heading_ids_survive_the_sanitizer():
    page = Page(render("## Install\n\nSome text.\n", "anchors", "sanitize"))
    assert heading_id(page, "Install"), page.html


def test_c5_task_lists_use_no_inline_styles():
    page = Page(render("- [x] done\n- [ ] todo\n", "tasklists"))
    assert not [t for t, a in page.tags if "style" in a], page.html


def test_c6_same_page_links_survive_the_sanitizer():
    page = Page(render("## Install\n\nSee [[#Install]].\n", "anchors", "xref", "sanitize"))
    href = link_href(page, "Install")
    assert href and href.startswith("#") and len(href) > 1, page.html
