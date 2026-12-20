import pytest
from textkit.text import first_line, shout, slugify


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Hello World", "hello-world"),
        ("Café & Crème!", "cafe-creme"),
        ("  --Already--slugged--  ", "already-slugged"),
        ("snake_case and 123", "snake-case-and-123"),
        ("a...b", "a-b"),
        ("ÀÉÎÕÜ", "aeiou"),
        ("", ""),
        ("!!!", ""),
    ],
)
def test_slugify(text, slug):
    assert slugify(text) == slug


def test_the_other_functions_still_work():
    assert shout("hi") == "HI!"
    assert first_line("a\nb") == "a"
