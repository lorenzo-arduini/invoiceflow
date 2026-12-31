import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from invoiceflow import reports, storage
from invoiceflow.importers.xml_parser import parse_invoices
from invoiceflow.model import Adjustment, Invoice, PensionContribution
from tests.unit.test_xml_parser import SAMPLE


@pytest.fixture
def sample() -> Invoice:
    [invoice] = parse_invoices(SAMPLE.read_bytes(), source_sha256="a")
    return invoice  # total 128.52, paid in two instalments of 64.26


@pytest.fixture
def connection(tmp_path: Path, sample: Invoice) -> Iterator[sqlite3.Connection]:
    db = storage.connect(tmp_path / "archive.sqlite")
    march = replace(sample, numero="1", data=date(2026, 3, 5), source_sha256="b")
    storage.save_invoice(db, sample, 0)
    storage.save_invoice(db, march, 0)
    yield db
    db.close()


def test_spend_by_month_supplier_and_category(
    connection: sqlite3.Connection, sample: Invoice
) -> None:
    supplier = storage.display_name(sample.cedente)
    assert storage.set_category(connection, sample.cedente.partita_iva, "office")
    spends = reports.load_spend(connection, skip_ids=set())
    assert reports.total_by(spends, lambda s: s.supplier) == {supplier: 2 * 12852}
    assert reports.total_by(spends, lambda s: s.category) == {"office": 2 * 12852}
    months = reports.total_by(spends, reports.by_month)
    assert months["2026-03"] == 12852 and sum(months.values()) == 2 * 12852


def test_skipped_invoices_and_credit_notes(connection: sqlite3.Connection) -> None:
    connection.execute("UPDATE invoices SET tipo_documento = 'TD04' WHERE numero = '1'")
    spends = reports.load_spend(connection, skip_ids=set())
    assert sum(s.amount_cents for s in spends) == 0  # the credit note cancels the invoice
    assert len(reports.load_spend(connection, skip_ids={1})) == 1
    assert spends[0].category == reports.UNCATEGORISED


def test_missing_total_falls_back_to_the_vat_summary(connection: sqlite3.Connection) -> None:
    connection.execute("UPDATE invoices SET importo_totale_cents = NULL")
    spends = reports.load_spend(connection, skip_ids=set())
    assert [s.amount_cents for s in spends] == [12852, 12852]


def test_unknown_supplier_gets_no_category(connection: sqlite3.Connection) -> None:
    assert not storage.set_category(connection, "00000000000", "office")


def test_coming_due(connection: sqlite3.Connection, sample: Invoice) -> None:
    due = sample.payments[0].data_scadenza
    assert due is not None
    found = reports.coming_due(connection, due, due, skip_ids=set())
    assert [p.amount_cents for p in found] == [6426, 6426]  # first of two instalments
    assert reports.coming_due(connection, due, due, skip_ids={1, 2}) == []


def test_money_formatting() -> None:
    assert reports.euros(123456) == "€ 1,234.56"
    assert [reports.whole_euros(c) for c in (149, 150, 0)] == [1, 2, 0]


def test_supplier_summary_and_removing_a_category(
    connection: sqlite3.Connection, sample: Invoice
) -> None:
    vat = sample.cedente.partita_iva
    [row] = reports.supplier_summary(connection, skip_ids=set())
    assert (row.partita_iva, row.category, row.invoices, row.spend_cents) == (vat, "", 2, 25704)
    assert reports.supplier_summary(connection, skip_ids={1})[0].invoices == 1

    assert storage.set_category(connection, vat, "office")
    assert reports.supplier_summary(connection, skip_ids=set())[0].category == "office"
    assert storage.remove_category(connection, vat)
    assert reports.supplier_summary(connection, skip_ids=set())[0].category == ""
    assert not storage.remove_category(connection, vat)  # nothing left to remove


def test_invoice_summaries(connection: sqlite3.Connection, sample: Invoice) -> None:
    summaries = reports.invoice_summaries(connection, {2})
    assert list(summaries) == [2]
    assert (summaries[2].numero, summaries[2].data, summaries[2].total_cents) == (
        "1", "2026-03-05", 12852,
    )
    assert summaries[2].supplier == storage.display_name(sample.cedente)



def test_invoice_detail(connection: sqlite3.Connection, sample: Invoice) -> None:
    detail = reports.invoice_detail(connection, 1)
    assert detail.header["Total"] == "€ 128.52"
    assert sample.numero in detail.header["Document"]
    assert len(detail.lines) == len(sample.lines)
    assert len(detail.vat_summary) == len(sample.vat_summary)
    assert [p["amount"] for p in detail.payments] == ["€ 64.26", "€ 64.26"]


def test_invoice_detail_shows_discounts_contributions_stamp_duty_and_rounding(
    connection: sqlite3.Connection, sample: Invoice
) -> None:
    ten_percent = Adjustment(tipo="SC", percentuale=Decimal("10.00"))
    half_euro = Adjustment(tipo="MG", percentuale=Decimal(3), importo=Decimal("0.50"))
    first, second = sample.lines
    invoice = replace(
        sample,
        source_sha256="extras",
        sconti=(replace(half_euro, tipo="SC"),),
        casse=(
            PensionContribution(tipo="TC01", aliquota=Decimal("4.00"), importo_cents=360,
                                aliquota_iva=Decimal("22.00")),
            PensionContribution(tipo="TC22", aliquota=Decimal("2.00"), importo_cents=180,
                                aliquota_iva=Decimal("0.00"), natura="N2.2"),
        ),
        bollo_cents=200,
        arrotondamento_cents=-52,
        # both lines have the same number: the discounts must still end up on the right one
        lines=[first, replace(second, numero_linea=first.numero_linea,
                              sconti=(ten_percent, half_euro))],
        vat_summary=[replace(sample.vat_summary[0], arrotondamento=Decimal("0.00333333")),
                     sample.vat_summary[1]],
    )
    assert storage.save_invoice(connection, invoice, 0)
    detail = reports.invoice_detail(connection, 3)
    # an amount wins over a percentage when both are written, as in the checks
    assert [line["discounts"] for line in detail.lines] == ["", "-10.00%, € +0.50"]
    assert detail.other_amounts is not None
    assert [(row["what"], row["amount"]) for row in detail.other_amounts] == [
        ("Discount or surcharge on the whole document", "€ -0.50"),
        ("Pension contribution TC01 4.00% (VAT 22.00%)", "€ 3.60"),
        ("Pension contribution TC22 2.00% (VAT 0.00% N2.2)", "€ 1.80"),
        ("Stamp duty", "€ 2.00"),
        ("Rounding of the total", "€ -0.52"),
    ]
    assert [row["rounding"] for row in detail.vat_summary] == ["+0.00333333", ""]


def test_an_invoice_without_other_amounts_shows_none(connection: sqlite3.Connection) -> None:
    detail = reports.invoice_detail(connection, 1)
    assert detail.other_amounts == []
    assert all(line["discounts"] == "" for line in detail.lines)
