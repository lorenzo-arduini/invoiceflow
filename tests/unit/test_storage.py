import sqlite3
from pathlib import Path

import pytest

from invoiceflow import reports, storage
from invoiceflow.importers.xml_parser import parse_invoices
from tests.unit.test_xml_parser import SAMPLE

OLD_ARCHIVE = SAMPLE.parent / "archive_2026.sql"


@pytest.fixture
def old_archive(tmp_path: Path) -> Path:
    """An archive saved by a real older version, with Italian names and fewer columns."""
    path = tmp_path / "old.sqlite"
    connection = sqlite3.connect(path)
    connection.executescript(OLD_ARCHIVE.read_text(encoding="utf-8"))
    connection.close()
    return path


def structure(connection: sqlite3.Connection) -> dict[str, set[str]]:
    """Table or index name -> its columns."""
    names = connection.execute("SELECT name FROM sqlite_master WHERE sql IS NOT NULL").fetchall()
    return {
        name: {row[1] for row in connection.execute(f"PRAGMA table_info({name})")}
        for (name,) in names
    }


def test_an_older_archive_is_upgraded_and_keeps_its_data(old_archive: Path) -> None:
    [sample] = parse_invoices(SAMPLE.read_bytes())
    connection = storage.connect(old_archive)
    try:
        detail = reports.invoice_detail(connection, 1)
        assert (detail.supplier, detail.number) == ("Alfa Forniture S.r.l.", "2026/123")
        assert (detail.issue_date, detail.total_cents) == ("2026-10-15", 12852)
        assert detail.lines == sample.lines
        assert detail.vat_summary == sample.vat_summary
        assert detail.payments == sample.payments
        # these were not recorded, which is not the same as zero
        assert (detail.stamp_duty_cents, detail.rounding_cents) == (None, None)

        [supplier] = reports.supplier_summary(connection, skip_ids=set())
        assert (supplier.category, supplier.invoices) == ("office", 2)
        [problem] = storage.load_problems(connection)
        assert [finding.code for finding in problem.findings] == [
            "document_total", "payment_amount",
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_an_upgraded_archive_is_like_a_new_one(old_archive: Path, tmp_path: Path) -> None:
    [invoice] = parse_invoices(SAMPLE.read_bytes(), source_sha256="new")
    for _ in range(2):  # opening it again changes nothing
        connection = storage.connect(old_archive)
        upgraded = structure(connection)
        connection.close()
    new = storage.connect(tmp_path / "new.sqlite")
    assert upgraded == structure(new)
    new.close()

    connection = storage.connect(old_archive)
    try:
        assert storage.save_invoice(connection, invoice, 0)
        assert reports.invoice_detail(connection, 3).stamp_duty_cents == 0
    finally:
        connection.close()
