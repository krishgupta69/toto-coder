"""Invoices for customers."""

from money import format_price


def invoice_total(customer, amounts):
    """The last line of an invoice."""
    return f"Total for {customer}: ${format_price(sum(amounts))}"
