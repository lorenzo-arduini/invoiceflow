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
    """Everything the archive knows about one invoice."""

    supplier: str
    supplier_vat: str  # with the country, e.g. "IT01234567897"
    customer: str
    tipo_documento: str
    numero: str
    data: str  # ISO date
    total_cents: int
    source_path: str
    # None = not recorded: the invoice was archived before these two, the discounts and the
    # pension contributions were stored.
    bollo_cents: int | None
    arrotondamento_cents: int | None
    lines: list[Line]
    sconti: tuple[Adjustment, ...]  # on the whole document
    casse: tuple[PensionContribution, ...]
    vat_summary: list[VatSummary]
    payments: list[Payment]


def invoice_detail(connection: sqlite3.Connection, invoice_id: int) -> InvoiceDetail:
    supplier, vat, customer, tipo, numero, data, total, source, stamp_duty, rounding = (
        connection.execute(
            "SELECT c.nome, c.id_paese || c.partita_iva, i.cessionario_nome, i.tipo_documento,"
            f" i.numero, i.data, {storage.INVOICE_TOTAL_CENTS}, i.source_path,"
            " i.bollo_cents, i.arrotondamento_cents"
            " FROM invoices i JOIN cedenti c ON c.id = i.cedente_id WHERE i.id = ?",
            (invoice_id,),
        ).fetchone()
    )
    adjustments = _adjustments(connection, invoice_id)
    return InvoiceDetail(
        supplier=supplier,
        supplier_vat=vat,
        customer=customer,
        tipo_documento=tipo,
        numero=numero,
        data=data,
        total_cents=total,
        source_path=source,
        bollo_cents=stamp_duty,
        arrotondamento_cents=rounding,
        lines=_lines(connection, invoice_id, adjustments),
        sconti=adjustments.get(None, ()),
        casse=_pension_contributions(connection, invoice_id),
        vat_summary=_vat_summary(connection, invoice_id),
        payments=_payments(connection, invoice_id),
    )


def _adjustments(
    connection: sqlite3.Connection, invoice_id: int
) -> dict[int | None, tuple[Adjustment, ...]]:
    """Line position -> its discounts and surcharges, in the order they apply. The position
    None holds those on the whole document."""
    found: dict[int | None, tuple[Adjustment, ...]] = {}
    for position, tipo, percentage, amount in connection.execute(
        "SELECT line_position, tipo, percentuale, importo FROM adjustments"
        " WHERE invoice_id = ? ORDER BY rowid",
        (invoice_id,),
    ):
        adjustment = Adjustment(
            tipo=tipo,
            percentuale=None if percentage is None else Decimal(percentage),
            importo=None if amount is None else Decimal(amount),
        )
        found[position] = (*found.get(position, ()), adjustment)
    return found


def _lines(
    connection: sqlite3.Connection,
    invoice_id: int,
    adjustments: dict[int | None, tuple[Adjustment, ...]],
) -> list[Line]:
    rows = connection.execute(
        "SELECT numero_linea, descrizione, quantita, unita_misura, prezzo_unitario,"
        " prezzo_totale, aliquota_iva, natura FROM lines WHERE invoice_id = ? ORDER BY rowid",
        (invoice_id,),
    )
    lines = [
        Line(
            numero_linea=number,
            descrizione=description,
            quantita=None if quantity is None else Decimal(quantity),
            unita_misura=unit,
            prezzo_unitario=Decimal(price),
            prezzo_totale=Decimal(total),
            aliquota_iva=Decimal(rate),
            natura=natura,
            sconti=adjustments.get(position, ()),
        )
        for position, (number, description, quantity, unit, price, total, rate, natura)
        in enumerate(rows)
    ]
    return sorted(lines, key=lambda line: line.numero_linea)


def _pension_contributions(
    connection: sqlite3.Connection, invoice_id: int
) -> tuple[PensionContribution, ...]:
    return tuple(
        PensionContribution(
            tipo=tipo,
            aliquota=Decimal(rate),
            importo_cents=amount,
            aliquota_iva=Decimal(vat_rate),
            natura=natura,
        )
        for tipo, rate, amount, vat_rate, natura in connection.execute(
            "SELECT tipo, aliquota, importo_cents, aliquota_iva, natura"
            " FROM pension_contributions WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    )


def _vat_summary(connection: sqlite3.Connection, invoice_id: int) -> list[VatSummary]:
    return [
        VatSummary(
            aliquota_iva=Decimal(rate),
            imponibile_cents=taxable,
            imposta_cents=vat,
            esigibilita_iva=when_due,
            natura=natura,
            arrotondamento=Decimal(rounding or 0),
        )
        for rate, taxable, vat, when_due, natura, rounding in connection.execute(
            "SELECT aliquota_iva, imponibile_cents, imposta_cents, esigibilita_iva, natura,"
            " arrotondamento FROM vat_summary WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    ]


def _payments(connection: sqlite3.Connection, invoice_id: int) -> list[Payment]:
    return [
        Payment(
            modalita=method,
            data_scadenza=None if due is None else date.fromisoformat(due),
            importo_cents=amount,
            iban=iban,
        )
        for method, due, amount, iban in connection.execute(
            "SELECT modalita, data_scadenza, importo_cents, iban"
            " FROM payments WHERE invoice_id = ? ORDER BY rowid",
            (invoice_id,),
        )
    ]
