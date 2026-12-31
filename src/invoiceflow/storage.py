"""SQLite archive of imported invoices.

Columns are named like the fields of invoiceflow.model.
Amounts are stored as integer cents; quantities, unit prices, line totals, discounts, the
rounding of a VAT summary (up to 8 decimals) and rates as text, so that a Decimal goes in and
comes out exactly.

The problems found by the checks when the invoice was imported are stored with it, in the
findings table, so the dashboard can list them without checking every invoice again.

Loading the same file twice does not duplicate anything: every invoice remembers the
SHA-256 of the file it came from and its position in that file. The same invoice arriving
in a *different* file is stored again on purpose: finding those duplicates is a separate
check, which needs to see both copies.
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from invoiceflow.checks.finding import Finding
from invoiceflow.model import Adjustment, Invoice, Party
from invoiceflow.upgrade import upgrade

SCHEMA = """
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY,
    country_code TEXT NOT NULL,
    vat_number TEXT NOT NULL,
    name TEXT NOT NULL,
    tax_code TEXT NOT NULL,
    UNIQUE (country_code, vat_number)
);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers (id),
    document_type TEXT NOT NULL,
    number TEXT NOT NULL,
    issue_date TEXT NOT NULL,
    currency TEXT NOT NULL,
    total_cents INTEGER,
    customer_name TEXT NOT NULL,
    customer_vat_number TEXT NOT NULL,
    customer_tax_code TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    position_in_file INTEGER NOT NULL,
    stamp_duty_cents INTEGER,
    rounding_cents INTEGER,
    UNIQUE (source_sha256, position_in_file)
);
CREATE TABLE IF NOT EXISTS lines (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    line_number INTEGER NOT NULL,
    description TEXT NOT NULL,
    quantity TEXT,
    unit TEXT NOT NULL,
    unit_price TEXT NOT NULL,
    total_price TEXT NOT NULL,
    vat_rate TEXT NOT NULL,
    exemption_code TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vat_summary (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    vat_rate TEXT NOT NULL,
    taxable_cents INTEGER NOT NULL,
    vat_cents INTEGER NOT NULL,
    vat_payability TEXT NOT NULL,
    exemption_code TEXT NOT NULL,
    rounding TEXT
);
CREATE TABLE IF NOT EXISTS adjustments (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    line_position INTEGER, -- 0 = first line of the invoice; NULL = on the whole document
    kind TEXT NOT NULL,
    percentage TEXT,
    amount TEXT
);
CREATE TABLE IF NOT EXISTS pension_contributions (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    kind TEXT NOT NULL,
    rate TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    vat_rate TEXT NOT NULL,
    exemption_code TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    method TEXT NOT NULL,
    due_date TEXT,
    amount_cents INTEGER,
    iban TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS supplier_categories (
    supplier_id INTEGER PRIMARY KEY REFERENCES suppliers (id),
    category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    rule TEXT NOT NULL,
    field TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS findings_by_invoice ON findings (invoice_id);
CREATE INDEX IF NOT EXISTS invoices_by_supplier ON invoices (supplier_id, total_cents);
CREATE INDEX IF NOT EXISTS adjustments_by_invoice ON adjustments (invoice_id);
CREATE INDEX IF NOT EXISTS pension_contributions_by_invoice ON pension_contributions (invoice_id);
"""

# SQL for the total of invoice "i". ImportoTotaleDocumento is optional: when it is missing,
# the total is rebuilt from the VAT summaries (taxable amount + VAT).
INVOICE_TOTAL_CENTS = (
    "COALESCE(i.total_cents, (SELECT SUM(v.taxable_cents + v.vat_cents)"
    " FROM vat_summary v WHERE v.invoice_id = i.id), 0)"
)


def connect(path: Path) -> sqlite3.Connection:
    """Open (and if needed create) the archive."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    upgrade(connection)  # an archive made by an older version
    connection.executescript(SCHEMA)
    return connection


def display_name(party: Party) -> str:
    """The company name, or first and last name for a person."""
    return party.company_name or f"{party.first_name} {party.last_name}".strip()


def save_invoice(
    connection: sqlite3.Connection,
    invoice: Invoice,
    position_in_file: int,
    findings: Sequence[Finding] = (),
) -> bool:
    """Store one invoice with its lines, discounts, pension contributions, VAT summaries,
    payments and the problems the checks found in it, all or nothing. Returns False if it was
    already there (same source file, same position in it)."""
    with connection:  # one transaction: commit at the end, rollback on any error
        already = connection.execute(
            "SELECT 1 FROM invoices WHERE source_sha256 = ? AND position_in_file = ?",
            (invoice.source_sha256, position_in_file),
        ).fetchone()
        if already:
            return False
        supplier_id = _supplier_id(connection, invoice.supplier)
        customer = invoice.customer
        cursor = connection.execute(
            "INSERT INTO invoices (supplier_id, document_type, number, issue_date, currency,"
            " total_cents, customer_name, customer_vat_number, customer_tax_code, source_path,"
            " source_sha256, position_in_file, stamp_duty_cents, rounding_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                supplier_id,
                invoice.document_type,
                invoice.number,
                invoice.issue_date.isoformat(),
                invoice.currency,
                invoice.total_cents,
                display_name(customer),
                customer.vat_number,
                customer.tax_code,
                invoice.source_path,
                invoice.source_sha256,
                position_in_file,
                invoice.stamp_duty_cents,
                invoice.rounding_cents,
            ),
        )
        invoice_id = cursor.lastrowid
        connection.executemany(
            "INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    invoice_id,
                    line.line_number,
                    line.description,
                    None if line.quantity is None else str(line.quantity),
                    line.unit,
                    str(line.unit_price),
                    str(line.total_price),
                    str(line.vat_rate),
                    line.exemption_code,
                )
                for line in invoice.lines
            ],
        )
        adjustments: list[tuple[int | None, Adjustment]] = [(None, a) for a in invoice.adjustments]
        for position, line in enumerate(invoice.lines):
            adjustments += [(position, a) for a in line.adjustments]
        connection.executemany(
            "INSERT INTO adjustments VALUES (?, ?, ?, ?, ?)",
            [
                (
                    invoice_id,
                    line_position,
                    a.kind,
                    None if a.percentage is None else str(a.percentage),
                    None if a.amount is None else str(a.amount),
                )
                for line_position, a in adjustments
            ],
        )
        connection.executemany(
            "INSERT INTO pension_contributions VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    invoice_id,
                    c.kind,
                    str(c.rate),
                    c.amount_cents,
                    str(c.vat_rate),
                    c.exemption_code,
                )
                for c in invoice.pension_contributions
            ],
        )
        connection.executemany(
            "INSERT INTO vat_summary VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    invoice_id,
                    str(s.vat_rate),
                    s.taxable_cents,
                    s.vat_cents,
                    s.vat_payability,
                    s.exemption_code,
                    str(s.rounding),
                )
                for s in invoice.vat_summary
            ],
        )
        connection.executemany(
            "INSERT INTO payments VALUES (?, ?, ?, ?, ?)",
            [
                (
                    invoice_id,
                    p.method,
                    None if p.due_date is None else p.due_date.isoformat(),
                    p.amount_cents,
                    p.iban,
                )
                for p in invoice.payments
            ],
        )
        connection.executemany(
            "INSERT INTO findings VALUES (?, ?, ?, ?)",
            [(invoice_id, f.code, f.field, f.message) for f in findings],
        )
    return True


@dataclass(frozen=True)
class InvoiceProblems:
    """An archived invoice that failed one or more checks, with what is wrong."""

    invoice_id: int
    supplier: str
    number: str
    issue_date: str  # ISO date
    source_path: str
    findings: tuple[Finding, ...]


def load_problems(connection: sqlite3.Connection) -> list[InvoiceProblems]:
    """Every archived invoice with at least one finding, oldest first."""
    rows = connection.execute(
        "SELECT i.id, s.name, i.number, i.issue_date, i.source_path, f.rule, f.field, f.message"
        " FROM findings f JOIN invoices i ON i.id = f.invoice_id"
        " JOIN suppliers s ON s.id = i.supplier_id"
        " ORDER BY i.issue_date, i.id, f.rowid"
    ).fetchall()
    grouped: dict[int, tuple[tuple[str, str, str, str], list[Finding]]] = {}
    for invoice_id, supplier, number, issue_date, source, rule, field, message in rows:
        _, findings = grouped.setdefault(invoice_id, ((supplier, number, issue_date, source), []))
        findings.append(Finding(rule, field, message))
    return [
        InvoiceProblems(invoice_id, *about, tuple(findings))
        for invoice_id, (about, findings) in grouped.items()
    ]


def set_category(connection: sqlite3.Connection, vat_number: str, category: str) -> bool:
    """Give a spending category (e.g. "software") to a known supplier.
    Returns False if no supplier has that VAT number."""
    with connection:
        cursor = connection.execute(
            "INSERT OR REPLACE INTO supplier_categories (supplier_id, category)"
            " SELECT id, ? FROM suppliers WHERE vat_number = ?",
            (category.strip(), vat_number.strip()),
        )
    return cursor.rowcount > 0


def remove_category(connection: sqlite3.Connection, vat_number: str) -> bool:
    """Take the category away from a supplier, e.g. after a typing mistake.
    Returns False if that supplier had no category."""
    with connection:
        cursor = connection.execute(
            "DELETE FROM supplier_categories"
            " WHERE supplier_id IN (SELECT id FROM suppliers WHERE vat_number = ?)",
            (vat_number.strip(),),
        )
    return cursor.rowcount > 0


def _supplier_id(connection: sqlite3.Connection, supplier: Party) -> int:
    """The supplier is identified by its VAT number; the first name seen is kept."""
    if not supplier.country_code or not supplier.vat_number:
        raise ValueError(f"supplier {display_name(supplier)!r} has no VAT number")
    key = (supplier.country_code, supplier.vat_number)
    connection.execute(
        "INSERT OR IGNORE INTO suppliers (country_code, vat_number, name, tax_code)"
        " VALUES (?, ?, ?, ?)",
        (*key, display_name(supplier), supplier.tax_code),
    )
    row = connection.execute(
        "SELECT id FROM suppliers WHERE country_code = ? AND vat_number = ?", key
    ).fetchone()
    return int(row[0])
