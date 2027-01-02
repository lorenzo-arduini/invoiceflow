import sqlite3
from dataclasses import replace
from pathlib import Path

from invoiceflow import reports, storage
from invoiceflow.importers.xml_parser import parse_invoices
from tests.unit.test_xml_parser import SAMPLE


def make_old_archive(path: Path) -> None:
    """An archive with one invoice, as it was before discounts, pension contributions, stamp
    duty and rounding were stored."""
    [invoice] = parse_invoices(SAMPLE.read_bytes(), source_sha256="old")
    connection = storage.connect(path)
    storage.save_invoice(connection, invoice, 0)
    storage.set_category(connection, invoice.cedente.partita_iva, "office")
    connection.executescript(
        "DROP TABLE adjustments; DROP TABLE pension_contributions;"
        "ALTER TABLE invoices DROP COLUMN bollo_cents;"
        "ALTER TABLE invoices DROP COLUMN arrotondamento_cents;"
        "ALTER TABLE vat_summary DROP COLUMN arrotondamento;"
    )
    connection.close()


def columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]


def test_an_older_archive_keeps_its_data_and_accepts_new_invoices(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite"
    make_old_archive(path)

    connection = storage.connect(path)
    try:
        old = reports.invoice_detail(connection, 1)
        assert old.header["Total"] == "€ 128.52"
        assert old.other_amounts is None  # not recorded, which is not the same as zero
        assert [row["rounding"] for row in old.vat_summary] == ["", ""]
        assert reports.supplier_summary(connection, skip_ids=set())[0].category == "office"

        [invoice] = parse_invoices(SAMPLE.read_bytes(), source_sha256="new")
        assert storage.save_invoice(connection, replace(invoice, bollo_cents=200), 0)
        assert reports.invoice_detail(connection, 2).other_amounts == [
            {"what": "Stamp duty", "amount": "€ 2.00"}
        ]
    finally:
        connection.close()


def test_opening_an_archive_again_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite"
    make_old_archive(path)
    for _ in range(2):
        connection = storage.connect(path)
        found = {table: columns(connection, table) for table in ("invoices", "vat_summary")}
        connection.close()
    new = storage.connect(tmp_path / "new.sqlite")
    assert found == {table: columns(new, table) for table in found}
    new.close()
