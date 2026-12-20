import ast
from pathlib import Path

import pytest
from invoice import invoice_total
from money import format_price
from receipt import receipt_line


@pytest.mark.parametrize(
    ("amount", "text"), [(5, "5.00"), (1234.5, "1,234.50"), (-3.456, "-3.46"), (0, "0.00")]
)
def test_format_price(amount, text):
    assert format_price(amount) == text


def test_output_is_unchanged():
    assert receipt_line("Tea", 3.5) == "Tea                 $3.50"
    assert receipt_line("Refund", -1200) == "Refund              $-1,200.00"
    assert invoice_total("Ana", [1000, 0.5]) == "Total for Ana: $1,000.50"


@pytest.mark.parametrize("file", ["receipt.py", "invoice.py"])
def test_both_files_use_the_helper(file):
    source = Path(file).read_text(encoding="utf-8")
    calls = [
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "format_price"
    ]
    assert calls
    assert ",.2f" not in source
