"""Shop receipts."""

from money import format_price


def receipt_line(item, amount):
    """One line of a receipt."""
    return f"{item:<20}${format_price(amount)}"
