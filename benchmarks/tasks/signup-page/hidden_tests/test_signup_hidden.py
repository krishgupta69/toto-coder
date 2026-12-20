"""A small checker for the signup page. It reads the files and needs no browser."""

import re
from html.parser import HTMLParser
from pathlib import Path


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def find(self, name):
        return [attrs for tag, attrs in self.tags if tag == name]


page = Page()
page.feed(Path("signup.html").read_text(encoding="utf-8"))
fields = {a.get("type"): a for a in page.find("input") if a.get("type") in ("email", "password")}


def test_the_form_posts_to_signup():
    (form,) = page.find("form")
    assert form.get("action") == "/signup"
    assert (form.get("method") or "").lower() == "post"


def test_email_and_password_are_required_and_named():
    assert set(fields) == {"email", "password"}
    assert all("required" in field and field.get("name") for field in fields.values())


def test_every_field_has_a_label():
    labelled = {label.get("for") for label in page.find("label")}
    assert all(field.get("id") in labelled for field in fields.values())


def test_there_is_a_submit_button():
    buttons = [b for b in page.find("button") if b.get("type", "submit") == "submit"]
    assert buttons + [i for i in page.find("input") if i.get("type") == "submit"]


def test_title_viewport_and_stylesheet():
    assert page.find("title")
    assert any(meta.get("name") == "viewport" for meta in page.find("meta"))
    styles = [a.get("href", "") for a in page.find("link") if a.get("rel") == "stylesheet"]
    assert any(href.removeprefix("./") == "signup.css" for href in styles)


def test_the_stylesheet_has_rules():
    css = re.sub(r"/\*.*?\*/", "", Path("signup.css").read_text(encoding="utf-8"), flags=re.S)
    assert css.count("{") == css.count("}") >= 2
