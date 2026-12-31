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
    sign = -1 if item.tipo == DISCOUNT else 1
    if item.importo is not None:  # as in the checks, an amount wins over a percentage
        return f"€ {signed(sign * item.importo)}"
    return f"{signed(sign * (item.percentuale or Decimal(0)))}%"


def header(detail: InvoiceDetail) -> Row:
    return {
        "Supplier": f"{detail.supplier} ({detail.supplier_vat})",
        "Customer": detail.customer,
        "Document": f"{detail.tipo_documento} n. {detail.numero} of {detail.data}",
        "Total": euros(detail.total_cents),
        "File": detail.source_path,
    }


def line_rows(lines: Iterable[Line]) -> list[Row]:
    return [
        {
            "#": str(line.numero_linea),
            "description": line.descrizione,
            "quantity": "" if line.quantita is None else str(line.quantita),
            "unit price": str(line.prezzo_unitario),
            "discounts": ", ".join(adjustment(item) for item in line.sconti),
            "total": str(line.prezzo_totale),
            "VAT %": str(line.aliquota_iva),
            "natura": line.natura,
        }
        for line in lines
    ]


def other_amount_rows(detail: InvoiceDetail) -> list[Row]:
    """Discounts on the whole document, pension contributions, stamp duty and rounding."""
    rows = [
        {"what": "Discount or surcharge on the whole document", "amount": adjustment(item)}
        for item in detail.sconti
    ]
    for item in detail.casse:
        vat = f"{item.aliquota_iva}% {item.natura}".strip()
        what = f"Pension contribution {item.tipo} {item.aliquota}% (VAT {vat})"
        rows.append({"what": what, "amount": euros(item.importo_cents)})
    if detail.bollo_cents:
        rows.append({"what": "Stamp duty", "amount": euros(detail.bollo_cents)})
    if detail.arrotondamento_cents:
        rows.append({"what": "Rounding of the total", "amount": euros(detail.arrotondamento_cents)})
    return rows


def vat_rows(summaries: Iterable[VatSummary]) -> list[Row]:
    return [
        {
            "VAT %": str(summary.aliquota_iva),
            "natura": summary.natura,
            "rounding": signed(summary.arrotondamento) if summary.arrotondamento else "",
            "taxable": euros(summary.imponibile_cents),
            "VAT": euros(summary.imposta_cents),
        }
        for summary in summaries
    ]


def payment_rows(payments: Iterable[Payment]) -> list[Row]:
    return [
        {
            "method": payment.modalita,
            "due": "" if payment.data_scadenza is None else payment.data_scadenza.isoformat(),
            "amount": "" if payment.importo_cents is None else euros(payment.importo_cents),
            "IBAN": payment.iban,
        }
        for payment in payments
    ]
