"""The data shown by the dashboard, read and computed from the SQLite archive.

Only plain values, with amounts in integer cents: display.py turns them into text. Kept apart
from dashboard.py so that they can be tested without Streamlit.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from invoiceflow import storage
from invoiceflow.model import Adjustment, Line, Payment, PensionContribution, VatSummary

UNCATEGORISED = "(no category)"
CREDIT_NOTE = "TD04"  # nota di credito: money coming back, so it lowers the spend


@dataclass(frozen=True)
class Spend:
    """One archived invoice, seen as an expense."""

    invoice_id: int
    issue_date: str  # ISO date, YYYY-MM-DD
    supplier: str
    category: str
    amount_cents: int


@dataclass(frozen=True)
class DuePayment:
    invoice_id: int
    due: str  # ISO date
    supplier: str
    number: str
    amount_cents: int
    iban: str


@dataclass(frozen=True)
class SupplierRow:
    """One supplier, with its category and what it was paid in total."""

    vat_number: str
    name: str
    category: str  # "" when the supplier has no category yet
    invoices: int
    spend_cents: int


@dataclass(frozen=True)
class InvoiceSummary:
    """The few facts needed to recognise an invoice at a glance."""

    number: str
    issue_date: str  # ISO date
    supplier: str
    total_cents: int


def invoice_summaries(connection: sqlite3.Connection, ids: set[int]) -> dict[int, InvoiceSummary]:
    """Invoice id -> its number, date, supplier and total, for the given invoices."""
    rows = connection.execute(
        f"SELECT i.id, i.number, i.issue_date, s.name, {storage.INVOICE_TOTAL_CENTS}"
        " FROM invoices i JOIN suppliers s ON s.id = i.supplier_id"
    ).fetchall()
    return {row[0]: InvoiceSummary(*row[1:]) for row in rows if row[0] in ids}


def load_spend(connection: sqlite3.Connection, skip_ids: set[int]) -> list[Spend]:
    """Every invoice except those in skip_ids (e.g. the extra copies of a duplicate).
    The amount is ImportoTotaleDocumento, or, when the invoice omits it (it is optional),
    the sum of taxable amount and VAT of its summaries."""
    rows = connection.execute(
        "SELECT i.id, i.issue_date, s.name, sc.category, i.document_type,"
        f" {storage.INVOICE_TOTAL_CENTS}"
        " FROM invoices i JOIN suppliers s ON s.id = i.supplier_id"
        " LEFT JOIN supplier_categories sc ON sc.supplier_id = s.id"
        " ORDER BY i.issue_date"
    ).fetchall()
    spends = []
    for invoice_id, issue_date, supplier, category, kind, amount in rows:
        if invoice_id in skip_ids:
            continue
        sign = -1 if kind == CREDIT_NOTE else 1
        category = category or UNCATEGORISED
        spends.append(Spend(invoice_id, issue_date, supplier, category, sign * amount))
    return spends


def supplier_summary(connection: sqlite3.Connection, skip_ids: set[int]) -> list[SupplierRow]:
    """Every supplier, even one without invoices, by name. Invoices in skip_ids are left out
    and credit notes lower the spend, as in load_spend."""
    rows = connection.execute(
        "SELECT s.id, s.vat_number, s.name, COALESCE(sc.category, ''), i.id, i.document_type,"
        f" {storage.INVOICE_TOTAL_CENTS}"
        " FROM suppliers s LEFT JOIN supplier_categories sc ON sc.supplier_id = s.id"
        " LEFT JOIN invoices i ON i.supplier_id = s.id"
        " ORDER BY s.name, s.id"
    ).fetchall()
    summary: dict[int, SupplierRow] = {}
    for supplier_id, vat, name, category, invoice_id, kind, amount in rows:
        row = summary.setdefault(supplier_id, SupplierRow(vat, name, category, 0, 0))
        if invoice_id is None or invoice_id in skip_ids:
            continue
        sign = -1 if kind == CREDIT_NOTE else 1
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
    return spend.issue_date[:7]  # "2026-03-15" -> "2026-03"


def coming_due(
    connection: sqlite3.Connection, start: date, end: date, skip_ids: set[int]
) -> list[DuePayment]:
    """Payments whose due date (DataScadenzaPagamento) falls between start and end."""
    rows = connection.execute(
        "SELECT i.id, p.due_date, s.name, i.number, COALESCE(p.amount_cents, 0), p.iban"
        " FROM payments p JOIN invoices i ON i.id = p.invoice_id"
        " JOIN suppliers s ON s.id = i.supplier_id"
        " WHERE p.due_date BETWEEN ? AND ? ORDER BY p.due_date",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    return [DuePayment(*row) for row in rows if row[0] not in skip_ids]


@dataclass(frozen=True)
class InvoiceDetail:
    """Everything the archive knows about one invoice."""

    supplier: str
    supplier_vat: str  # with the country, e.g. "IT01234567897"
    customer: str
    document_type: str
    number: str
    issue_date: str  # ISO date
    total_cents: int
    source_path: str
    # None = not recorded: the invoice was archived before these two, the discounts and the
    # pension contributions were stored.
    stamp_duty_cents: int | None
    rounding_cents: int | None
    lines: list[Line]
    adjustments: tuple[Adjustment, ...]  # on the whole document
    pension_contributions: tuple[PensionContribution, ...]
    vat_summary: list[VatSummary]
    payments: list[Payment]


def invoice_detail(connection: sqlite3.Connection, invoice_id: int) -> InvoiceDetail:
    supplier, vat, customer, kind, number, issue_date, total, source, stamp_duty, rounding = (
        connection.execute(
            "SELECT s.name, s.country_code || s.vat_number, i.customer_name, i.document_type,"
            f" i.number, i.issue_date, {storage.INVOICE_TOTAL_CENTS}, i.source_path,"
            " i.stamp_duty_cents, i.rounding_cents"
            " FROM invoices i JOIN suppliers s ON s.id = i.supplier_id WHERE i.id = ?",
            (invoice_id,),
        ).fetchone()
    )
    adjustments = _adjustments(connection, invoice_id)
    return InvoiceDetail(
        supplier=supplier,
        supplier_vat=vat,
        customer=customer,
        document_type=kind,
        number=number,
        issue_date=issue_date,
        total_cents=total,
        source_path=source,
        stamp_duty_cents=stamp_duty,
        rounding_cents=rounding,
        lines=_lines(connection, invoice_id, adjustments),
        adjustments=adjustments.get(None, ()),
        pension_contributions=_pension_contributions(connection, invoice_id),
        vat_summary=_vat_summary(connection, invoice_id),
        payments=_payments(connection, invoice_id),
    )


def _adjustments(
    connection: sqlite3.Connection, invoice_id: int
) -> dict[int | None, tuple[Adjustment, ...]]:
    """Line position -> its discounts and surcharges, in the order they apply. The position
    None holds those on the whole document."""
    found: dict[int | None, tuple[Adjustment, ...]] = {}
    for position, kind, percentage, amount in connection.execute(
        "SELECT line_position, kind, percentage, amount FROM adjustments"
        " WHERE invoice_id = ? ORDER BY rowid",
        (invoice_id,),
    ):
        adjustment = Adjustment(
            kind=kind,
            percentage=None if percentage is None else Decimal(percentage),
            amount=None if amount is None else Decimal(amount),
        )
        found[position] = (*found.get(position, ()), adjustment)
    return found


def _lines(
    connection: sqlite3.Connection,
    invoice_id: int,
    adjustments: dict[int | None, tuple[Adjustment, ...]],
) -> list[Line]:
    rows = connection.execute(
        "SELECT line_number, description, quantity, unit, unit_price,"
        " total_price, vat_rate, exemption_code FROM lines WHERE invoice_id = ? ORDER BY rowid",
        (invoice_id,),
    )
    lines = [
        Line(
            line_number=number,
            description=description,
            quantity=None if quantity is None else Decimal(quantity),
            unit=unit,
            unit_price=Decimal(price),
            total_price=Decimal(total),
            vat_rate=Decimal(rate),
            exemption_code=exemption_code,
            adjustments=adjustments.get(position, ()),
        )
        for position, (number, description, quantity, unit, price, total, rate, exemption_code)
        in enumerate(rows)
    ]
    return sorted(lines, key=lambda line: line.line_number)


def _pension_contributions(
    connection: sqlite3.Connection, invoice_id: int
) -> tuple[PensionContribution, ...]:
    return tuple(
        PensionContribution(
            kind=kind,
            rate=Decimal(rate),
            amount_cents=amount,
            vat_rate=Decimal(vat_rate),
            exemption_code=exemption_code,
        )
        for kind, rate, amount, vat_rate, exemption_code in connection.execute(
            "SELECT kind, rate, amount_cents, vat_rate, exemption_code"
            " FROM pension_contributions WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    )


def _vat_summary(connection: sqlite3.Connection, invoice_id: int) -> list[VatSummary]:
    return [
        VatSummary(
            vat_rate=Decimal(rate),
            taxable_cents=taxable,
            vat_cents=vat,
            vat_payability=when_due,
            exemption_code=exemption_code,
            rounding=Decimal(rounding or 0),
        )
        for rate, taxable, vat, when_due, exemption_code, rounding in connection.execute(
            "SELECT vat_rate, taxable_cents, vat_cents, vat_payability, exemption_code,"
            " rounding FROM vat_summary WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    ]


def _payments(connection: sqlite3.Connection, invoice_id: int) -> list[Payment]:
    return [
        Payment(
            method=method,
            due_date=None if due is None else date.fromisoformat(due),
            amount_cents=amount,
            iban=iban,
        )
        for method, due, amount, iban in connection.execute(
            "SELECT method, due_date, amount_cents, iban"
            " FROM payments WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    ]
