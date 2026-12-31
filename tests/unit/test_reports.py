import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from invoiceflow import reports, storage
from invoiceflow.importers.xml_parser import parse_invoices
from invoiceflow.model import Adjustment, Invoice
from tests.unit.test_xml_parser import SAMPLE


@pytest.fixture
def sample() -> Invoice:
    [invoice] = parse_invoices(SAMPLE.read_bytes(), source_sha256="a")
    return invoice  # total 128.52, paid in two instalments of 64.26


@pytest.fixture
def connection(tmp_path: Path, sample: Invoice) -> Iterator[sqlite3.Connection]:
    db = storage.connect(tmp_path / "archive.sqlite")
    march = replace(sample, number="1", issue_date=date(2026, 3, 5), source_sha256="b")
    storage.save_invoice(db, sample, 0)
    storage.save_invoice(db, march, 0)
    yield db
    db.close()


def test_spend_by_month_supplier_and_category(
    connection: sqlite3.Connection, sample: Invoice
) -> None:
    supplier = storage.display_name(sample.supplier)
    assert storage.set_category(connection, sample.supplier.vat_number, "office")
    spends = reports.load_spend(connection, skip_ids=set())
    assert reports.total_by(spends, lambda s: s.supplier) == {supplier: 2 * 12852}
    assert reports.total_by(spends, lambda s: s.category) == {"office": 2 * 12852}
    months = reports.total_by(spends, reports.by_month)
    assert months["2026-03"] == 12852 and sum(months.values()) == 2 * 12852


def test_skipped_invoices_and_credit_notes(connection: sqlite3.Connection) -> None:
    connection.execute("UPDATE invoices SET document_type = 'TD04' WHERE number = '1'")
    spends = reports.load_spend(connection, skip_ids=set())
    assert sum(s.amount_cents for s in spends) == 0  # the credit note cancels the invoice
    assert len(reports.load_spend(connection, skip_ids={1})) == 1
    assert spends[0].category == reports.UNCATEGORISED


def test_missing_total_falls_back_to_the_vat_summary(connection: sqlite3.Connection) -> None:
    connection.execute("UPDATE invoices SET total_cents = NULL")
    spends = reports.load_spend(connection, skip_ids=set())
    assert [s.amount_cents for s in spends] == [12852, 12852]


def test_unknown_supplier_gets_no_category(connection: sqlite3.Connection) -> None:
    assert not storage.set_category(connection, "00000000000", "office")


def test_coming_due(connection: sqlite3.Connection, sample: Invoice) -> None:
    due = sample.payments[0].due_date
    assert due is not None
    found = reports.coming_due(connection, due, due, skip_ids=set())
    assert [p.amount_cents for p in found] == [6426, 6426]  # first of two instalments
    assert reports.coming_due(connection, due, due, skip_ids={1, 2}) == []


def test_supplier_summary_and_removing_a_category(
    connection: sqlite3.Connection, sample: Invoice
) -> None:
    vat = sample.supplier.vat_number
    [row] = reports.supplier_summary(connection, skip_ids=set())
    assert (row.vat_number, row.category, row.invoices, row.spend_cents) == (vat, "", 2, 25704)
    assert reports.supplier_summary(connection, skip_ids={1})[0].invoices == 1

    assert storage.set_category(connection, vat, "office")
    assert reports.supplier_summary(connection, skip_ids=set())[0].category == "office"
    assert storage.remove_category(connection, vat)
    assert reports.supplier_summary(connection, skip_ids=set())[0].category == ""
    assert not storage.remove_category(connection, vat)  # nothing left to remove


def test_invoice_summaries(connection: sqlite3.Connection, sample: Invoice) -> None:
    summaries = reports.invoice_summaries(connection, {2})
    assert list(summaries) == [2]
    assert (summaries[2].number, summaries[2].issue_date, summaries[2].total_cents) == (
        "1", "2026-03-05", 12852,
    )
    assert summaries[2].supplier == storage.display_name(sample.supplier)


def test_invoice_detail(connection: sqlite3.Connection, sample: Invoice) -> None:
    detail = reports.invoice_detail(connection, 1)
    assert detail.supplier == storage.display_name(sample.supplier)
    assert detail.supplier_vat == "IT01234567897"
    assert detail.customer == "Giulia Bianchi"
    assert (detail.document_type, detail.number) == ("TD01", "2026/123")
    assert detail.issue_date == "2026-10-15"
    assert (detail.total_cents, detail.stamp_duty_cents, detail.rounding_cents) == (12852, 0, 0)
    assert (detail.adjustments, detail.pension_contributions) == ((), ())
    assert detail.lines == sample.lines
    assert detail.vat_summary == sample.vat_summary
    assert detail.payments == sample.payments


def test_discounts_stay_on_their_line_even_when_line_numbers_repeat(
    connection: sqlite3.Connection, sample: Invoice
) -> None:
    first, second = sample.lines
    discount = Adjustment(kind="SC", percentage=Decimal("10.00"))
    second = replace(second, line_number=first.line_number, adjustments=(discount,))
    storage.save_invoice(connection, replace(sample, source_sha256="c", lines=[first, second]), 0)
    assert reports.invoice_detail(connection, 3).lines == [first, second]
