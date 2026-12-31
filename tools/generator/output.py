"""Write a generated dataset to disk: one XML per invoice, plus ground-truth CSV files."""

import csv
from pathlib import Path

from invoiceflow.money import from_cents
from tools.generator.dataset import Dataset
from tools.generator.xml_writer import invoice_to_xml

LABELS_FILE = "labels.csv"
SUPPLIERS_FILE = "suppliers.csv"
INVOICES_DIR = "invoices"

LABEL_COLUMNS = ("file", "number", "issue_date", "supplier_name", "supplier_vat", "total",
                 "spend_category", "label", "kind", "detail", "duplicate_of")


def invoice_path(file_id: str) -> str:
    """Path of an invoice's XML relative to the dataset directory, e.g. 'invoices/IT..._00000.xml'.

    Always written with '/' so labels.csv is the same on Windows and Linux.
    """
    return f"{INVOICES_DIR}/{file_id}.xml"


def write_dataset(dataset: Dataset, out_dir: Path) -> None:
    """Write `invoices/<file_id>.xml` files, `labels.csv` and `suppliers.csv` into `out_dir`.

    The XMLs are kept apart from the CSVs so that the importer can read `invoices/` without
    ever seeing the ground truth. `labels.csv` is the ground truth used to measure the checks;
    `suppliers.csv` lists the suppliers with their spending category, which the importer can
    load. Paths in `labels.csv` are relative to `out_dir`.
    """
    (out_dir / INVOICES_DIR).mkdir(parents=True, exist_ok=True)
    with open(out_dir / LABELS_FILE, "w", encoding="utf-8", newline="") as labels:
        writer = csv.writer(labels)
        writer.writerow(LABEL_COLUMNS)
        for item in dataset.invoices:
            path = invoice_path(item.file_id)
            file_number = item.file_id.rsplit("_", 1)[1]
            (out_dir / path).write_bytes(invoice_to_xml(item.invoice, file_number))
            inv = item.invoice
            total = inv.total_cents
            writer.writerow((
                path, inv.number, inv.issue_date.isoformat(), inv.supplier.company_name,
                inv.supplier.vat_number, "" if total is None else f"{from_cents(total):.2f}",
                item.spend_category, item.label, item.kind, item.detail,
                invoice_path(item.duplicate_of) if item.duplicate_of else "",
            ))
    with open(out_dir / SUPPLIERS_FILE, "w", encoding="utf-8", newline="") as suppliers:
        writer = csv.writer(suppliers)
        writer.writerow(("name", "vat_number", "iban", "category"))
        for s in dataset.suppliers:
            writer.writerow((s.name, s.party.vat_number, s.iban, s.category))
