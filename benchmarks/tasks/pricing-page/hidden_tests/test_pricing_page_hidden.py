"""Reads the page like a small browser would, without running anything."""

import re
from html.parser import HTMLParser
from pathlib import Path


class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.rows, self.cell, self.in_caption, self.caption = [], [], None, False, ""

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self.cell = ""
        elif tag == "caption":
            self.in_caption = True

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.rows[-1].append(" ".join(self.cell.split()))
            self.cell = None
        elif tag == "caption":
            self.in_caption = False

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data
        if self.in_caption:
            self.caption += data


page = Table()
page.feed(Path("pricing.html").read_text(encoding="utf-8"))
rows = [row for row in page.rows if row]


def find(name):
    return [attrs for tag, attrs in page.tags if tag == name]


def test_caption_and_header():
    assert page.caption.strip()
    assert rows[0] == ["Plan", "Price", "Projects"]
    assert any(tag == "th" for tag, _ in page.tags)


def test_the_three_plans():
    plans = {row[0]: row[1:] for row in rows[1:]}
    assert set(plans) == {"Free", "Team", "Business"}
    assert [plans["Free"][0], plans["Team"][0], plans["Business"][0]] == ["$0", "$12", "$49"]
    assert plans["Free"][1].startswith("1")
    assert plans["Team"][1].startswith("10")
    assert plans["Business"][1].lower().startswith("unlimited")


def test_title_viewport_styles_and_way_back():
    assert find("title")
    assert any(meta.get("name") == "viewport" for meta in find("meta"))
    styles = [a.get("href", "") for a in find("link") if a.get("rel") == "stylesheet"]
    assert any(href.removeprefix("./") == "pricing.css" for href in styles)
    assert any(a.get("href", "").removeprefix("./") == "index.html" for a in find("a"))


def test_the_stylesheet_has_rules():
    css = re.sub(r"/\*.*?\*/", "", Path("pricing.css").read_text(encoding="utf-8"), flags=re.S)
    assert css.count("{") == css.count("}") >= 2
