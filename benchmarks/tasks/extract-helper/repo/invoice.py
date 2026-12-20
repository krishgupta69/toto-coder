"""Invoices for customers."""


def invoice_total(customer, amounts):
    """The last line of an invoice."""
    total = sum(amounts)
    text = f"{abs(total):,.2f}"
    if total < 0:
        text = "-" + text
    return f"Total for {customer}: ${text}"
