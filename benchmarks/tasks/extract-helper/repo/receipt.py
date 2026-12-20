"""Shop receipts."""


def receipt_line(item, amount):
    """One line of a receipt."""
    text = f"{abs(amount):,.2f}"
    if amount < 0:
        text = "-" + text
    return f"{item:<20}${text}"
