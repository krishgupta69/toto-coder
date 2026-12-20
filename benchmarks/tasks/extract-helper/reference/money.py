"""Money formatting."""


def format_price(amount):
    """Two decimals with thousands separators, and a minus in front when below zero."""
    text = f"{abs(amount):,.2f}"
    return "-" + text if amount < 0 else text
