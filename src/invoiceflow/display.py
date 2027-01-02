"""How the dashboard writes an invoice: amounts in euros, and the rows of the details tables.

Only text is made here: the data comes from reports.py, and the pages are in dashboard.py.
"""

from collections.abc import Iterable
from decimal import Decimal

from invoiceflow.checks.arithmetic import DISCOUNT
from invoiceflow.model import Adjustment, Line, Payment, VatSummary
from invoiceflow.money import from_cents
from invoiceflow.reports import InvoiceDetail

Row = dict[str, str]  # column title -> text


def euros(cents: int) -> str:
    """123456 -> "€ 1,234.56"."""
    return f"€ {from_cents(cents):,.2f}"


def whole_euros(cents: int) -> int:
    """For charts, which need plain numbers: cents rounded to whole euros, without float."""
    return (cents + 50) // 100


def signed(number: Decimal) -> str:
    """With its sign and all its decimals, e.g. "+0.00333333"."""
    return f"{number:+,f}"


def adjustment(item: Adjustment) -> str:
    """A discount or surcharge, e.g. "-10.00%" or "€ +0.50"."""
    sign = -1 if item.kind == DISCOUNT else 1
    if item.amount is not None:  # as in the checks, an amount wins over a percentage
        return f"€ {signed(sign * item.amount)}"
    return f"{signed(sign * (item.percentage or Decimal(0)))}%"


def header(detail: InvoiceDetail) -> Row:
    return {
        "Supplier": f"{detail.supplier} ({detail.supplier_vat})",
        "Customer": detail.customer,
        "Document": f"{detail.document_type} n. {detail.number} of {detail.issue_date}",
        "Total": euros(detail.total_cents),
        "File": detail.source_path,
    }


def line_rows(lines: Iterable[Line]) -> list[Row]:
    return [
        {
            "#": str(line.line_number),
            "description": line.description,
            "quantity": "" if line.quantity is None else str(line.quantity),
            "unit price": str(line.unit_price),
            "discounts": ", ".join(adjustment(item) for item in line.adjustments),
            "total": str(line.total_price),
            "VAT %": str(line.vat_rate),
            "natura": line.exemption_code,
        }
        for line in lines
    ]


def other_amount_rows(detail: InvoiceDetail) -> list[Row]:
    """Discounts on the whole document, pension contributions, stamp duty and rounding."""
    rows = [
        {"what": "Discount or surcharge on the whole document", "amount": adjustment(item)}
        for item in detail.adjustments
    ]
    for item in detail.pension_contributions:
        vat = f"{item.vat_rate}% {item.exemption_code}".strip()
        what = f"Pension contribution {item.kind} {item.rate}% (VAT {vat})"
        rows.append({"what": what, "amount": euros(item.amount_cents)})
    if detail.stamp_duty_cents:
        rows.append({"what": "Stamp duty", "amount": euros(detail.stamp_duty_cents)})
    if detail.rounding_cents:
        rows.append({"what": "Rounding of the total", "amount": euros(detail.rounding_cents)})
    return rows


def vat_rows(summaries: Iterable[VatSummary]) -> list[Row]:
    return [
        {
            "VAT %": str(summary.vat_rate),
            "natura": summary.exemption_code,
            "rounding": signed(summary.rounding) if summary.rounding else "",
            "taxable": euros(summary.taxable_cents),
            "VAT": euros(summary.vat_cents),
        }
        for summary in summaries
    ]


def payment_rows(payments: Iterable[Payment]) -> list[Row]:
    return [
        {
            "method": payment.method,
            "due": "" if payment.due_date is None else payment.due_date.isoformat(),
            "amount": "" if payment.amount_cents is None else euros(payment.amount_cents),
            "IBAN": payment.iban,
        }
        for payment in payments
    ]
