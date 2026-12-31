"""The numbers shown by the dashboard, computed from the SQLite archive.

Kept apart from dashboard.py so that they can be tested without Streamlit.
All amounts are integer cents.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from invoiceflow import storage
from invoiceflow.checks.arithmetic import DISCOUNT
from invoiceflow.money import from_cents

UNCATEGORISED = "(no category)"
CREDIT_NOTE = "TD04"  # nota di credito: money coming back, so it lowers the spend


@dataclass(frozen=True)
class Spend:
    """One archived invoice, seen as an expense."""

    invoice_id: int
    data: str  # ISO date, YYYY-MM-DD
    supplier: str
    category: str
    amount_cents: int


@dataclass(frozen=True)
class DuePayment:
    invoice_id: int
    due: str  # ISO date
    supplier: str
    numero: str
    amount_cents: int
    iban: str


@dataclass(frozen=True)
class SupplierRow:
    """One supplier, with its category and what it was paid in total."""

    partita_iva: str
    name: str
    category: str  # "" when the supplier has no category yet
    invoices: int
    spend_cents: int


@dataclass(frozen=True)
class InvoiceSummary:
    """The few facts needed to recognise an invoice at a glance."""

    numero: str
    data: str  # ISO date
    supplier: str
    total_cents: int


def invoice_summaries(connection: sqlite3.Connection, ids: set[int]) -> dict[int, InvoiceSummary]:
    """Invoice id -> its number, date, supplier and total, for the given invoices."""
    rows = connection.execute(
        f"SELECT i.id, i.numero, i.data, c.nome, {storage.INVOICE_TOTAL_CENTS}"
        " FROM invoices i JOIN cedenti c ON c.id = i.cedente_id"
    ).fetchall()
    return {row[0]: InvoiceSummary(*row[1:]) for row in rows if row[0] in ids}


def load_spend(connection: sqlite3.Connection, skip_ids: set[int]) -> list[Spend]:
    """Every invoice except those in skip_ids (e.g. the extra copies of a duplicate).
    The amount is ImportoTotaleDocumento, or, when the invoice omits it (it is optional),
    the sum of taxable amount and VAT of its summaries."""
    rows = connection.execute(
        "SELECT i.id, i.data, c.nome, sc.category, i.tipo_documento,"
        f" {storage.INVOICE_TOTAL_CENTS}"
        " FROM invoices i JOIN cedenti c ON c.id = i.cedente_id"
        " LEFT JOIN supplier_categories sc ON sc.cedente_id = c.id"
        " ORDER BY i.data"
    ).fetchall()
    spends = []
    for invoice_id, data, supplier, category, tipo, amount in rows:
        if invoice_id in skip_ids:
            continue
        sign = -1 if tipo == CREDIT_NOTE else 1
        spends.append(Spend(invoice_id, data, supplier, category or UNCATEGORISED, sign * amount))
    return spends


def supplier_summary(connection: sqlite3.Connection, skip_ids: set[int]) -> list[SupplierRow]:
    """Every supplier, even one without invoices, by name. Invoices in skip_ids are left out
    and credit notes lower the spend, as in load_spend."""
    rows = connection.execute(
        "SELECT c.id, c.partita_iva, c.nome, COALESCE(sc.category, ''), i.id, i.tipo_documento,"
        f" {storage.INVOICE_TOTAL_CENTS}"
        " FROM cedenti c LEFT JOIN supplier_categories sc ON sc.cedente_id = c.id"
        " LEFT JOIN invoices i ON i.cedente_id = c.id"
        " ORDER BY c.nome, c.id"
    ).fetchall()
    summary: dict[int, SupplierRow] = {}
    for supplier_id, vat, name, category, invoice_id, tipo, amount in rows:
        row = summary.setdefault(supplier_id, SupplierRow(vat, name, category, 0, 0))
        if invoice_id is None or invoice_id in skip_ids:
            continue
        sign = -1 if tipo == CREDIT_NOTE else 1
        summary[supplier_id] = SupplierRow(
            vat, name, category, row.invoices + 1, row.spend_cents + sign * amount
        )
    return list(summary.values())


def total_by(spends: list[Spend], key: Callable[[Spend], str]) -> dict[str, int]:
    """Sum the amounts grouped by key, e.g. total_by(spends, lambda s: s.supplier)."""
    totals: dict[str, int] = {}
    for spend in spends:
        totals[key(spend)] = totals.get(key(spend), 0) + spend.amount_cents
    return totals


def by_month(spend: Spend) -> str:
    return spend.data[:7]  # "2026-03-15" -> "2026-03"


def coming_due(
    connection: sqlite3.Connection, start: date, end: date, skip_ids: set[int]
) -> list[DuePayment]:
    """Payments whose due date (DataScadenzaPagamento) falls between start and end."""
    rows = connection.execute(
        "SELECT i.id, p.data_scadenza, c.nome, i.numero, COALESCE(p.importo_cents, 0), p.iban"
        " FROM payments p JOIN invoices i ON i.id = p.invoice_id"
        " JOIN cedenti c ON c.id = i.cedente_id"
        " WHERE p.data_scadenza BETWEEN ? AND ? ORDER BY p.data_scadenza",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    return [DuePayment(*row) for row in rows if row[0] not in skip_ids]


@dataclass(frozen=True)
class InvoiceDetail:
    """One archived invoice as the dashboard shows it: a header and four small tables,
    with amounts already written in euros."""

    header: dict[str, str]
    lines: list[dict[str, str]]
    # Discounts on the whole document, pension contributions, stamp duty and rounding.
    # None = not known: the invoice was archived before these were stored.
    other_amounts: list[dict[str, str]] | None
    vat_summary: list[dict[str, str]]
    payments: list[dict[str, str]]


def invoice_detail(connection: sqlite3.Connection, invoice_id: int) -> InvoiceDetail:
    """Header, lines, other amounts, VAT summary and payments of one invoice."""
    supplier, vat, customer, tipo, numero, data, total, source, stamp_duty, rounding = (
        connection.execute(
            "SELECT c.nome, c.id_paese || c.partita_iva, i.cessionario_nome, i.tipo_documento,"
            f" i.numero, i.data, {storage.INVOICE_TOTAL_CENTS}, i.source_path,"
            " i.bollo_cents, i.arrotondamento_cents"
            " FROM invoices i JOIN cedenti c ON c.id = i.cedente_id WHERE i.id = ?",
            (invoice_id,),
        ).fetchone()
    )
    header = {
        "Supplier": f"{supplier} ({vat})",
        "Customer": customer,
        "Document": f"{tipo} n. {numero} of {data}",
        "Total": euros(total),
        "File": source,
    }
    adjustments = _adjustments(connection, invoice_id)
    lines = [
        {"#": str(n), "description": text, "quantity": quantity or "", "unit price": price,
         "discounts": ", ".join(adjustments.get(position, [])),
         "total": line_total, "VAT %": rate, "natura": natura}
        for position, n, text, quantity, price, line_total, rate, natura in connection.execute(
            "SELECT ROW_NUMBER() OVER (ORDER BY rowid) - 1, numero_linea, descrizione, quantita,"
            " prezzo_unitario, prezzo_totale, aliquota_iva, natura"
            " FROM lines WHERE invoice_id = ? ORDER BY numero_linea, rowid",
            (invoice_id,),
        )
    ]
    other_amounts = None
    if stamp_duty is not None:
        other_amounts = [
            {"what": "Discount or surcharge on the whole document", "amount": text}
            for text in adjustments.get(None, [])
        ]
        other_amounts += _pension_contributions(connection, invoice_id)
        if stamp_duty:
            other_amounts.append({"what": "Stamp duty", "amount": euros(stamp_duty)})
        if rounding:
            other_amounts.append({"what": "Rounding of the total", "amount": euros(rounding)})
    vat_summary = [
        {"VAT %": rate, "natura": natura,
         "rounding": _signed(Decimal(rounded)) if Decimal(rounded or 0) else "",
         "taxable": euros(taxable), "VAT": euros(tax)}
        for rate, natura, rounded, taxable, tax in connection.execute(
            "SELECT aliquota_iva, natura, arrotondamento, imponibile_cents, imposta_cents"
            " FROM vat_summary WHERE invoice_id = ?",
            (invoice_id,),
        )
    ]
    payments = [
        {"method": method, "due": due or "", "amount": "" if amount is None else euros(amount),
         "IBAN": iban}
        for method, due, amount, iban in connection.execute(
            "SELECT modalita, data_scadenza, importo_cents, iban"
            " FROM payments WHERE invoice_id = ?",
            (invoice_id,),
        )
    ]
    return InvoiceDetail(header, lines, other_amounts, vat_summary, payments)


def _adjustments(connection: sqlite3.Connection, invoice_id: int) -> dict[int | None, list[str]]:
    """Line position -> its discounts and surcharges, in the order they apply, e.g. "-10.00%"
    or "€ +0.50". The position None holds those on the whole document."""
    found: dict[int | None, list[str]] = {}
    for position, tipo, percentage, amount in connection.execute(
        "SELECT line_position, tipo, percentuale, importo FROM adjustments"
        " WHERE invoice_id = ? ORDER BY rowid",
        (invoice_id,),
    ):
        sign = -1 if tipo == DISCOUNT else 1
        if amount is not None:  # as in the checks, an amount wins over a percentage
            text = f"€ {_signed(sign * Decimal(amount))}"
        else:
            text = f"{_signed(sign * Decimal(percentage or 0))}%"
        found.setdefault(position, []).append(text)
    return found


def _pension_contributions(
    connection: sqlite3.Connection, invoice_id: int
) -> list[dict[str, str]]:
    return [
        {"what": f"Pension contribution {tipo} {rate}% (VAT {f'{vat_rate}% {natura}'.strip()})",
         "amount": euros(amount)}
        for tipo, rate, amount, vat_rate, natura in connection.execute(
            "SELECT tipo, aliquota, importo_cents, aliquota_iva, natura"
            " FROM pension_contributions WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    ]


def _signed(number: Decimal) -> str:
    """With its sign and all its decimals, e.g. "+0.00333333"."""
    return f"{number:+,f}"


def euros(cents: int) -> str:
    """For display: 123456 -> "€ 1,234.56"."""
    return f"€ {from_cents(cents):,.2f}"


def whole_euros(cents: int) -> int:
    """For charts, which need plain numbers: cents rounded to whole euros, without float."""
    return (cents + 50) // 100
