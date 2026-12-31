"""Fake-invoice generator: correct invoices plus labelled errors and duplicates.

    from tools.generator import DatasetConfig, generate_dataset

    dataset = generate_dataset(DatasetConfig(n_invoices=1000, seed=42))

Command line: `python -m tools.generator --help`.
"""

from tools.generator.core import SupplierProfile, make_client, make_invoice, make_supplier
from tools.generator.dataset import (
    Dataset,
    DatasetConfig,
    GeneratedInvoice,
    generate_dataset,
)
from tools.generator.output import write_dataset
from tools.generator.scenarios import ERROR_KINDS, corrupt
from tools.generator.xml_writer import invoice_to_xml

__all__ = [
    "ERROR_KINDS",
    "Dataset",
    "DatasetConfig",
    "GeneratedInvoice",
    "SupplierProfile",
    "corrupt",
    "generate_dataset",
    "invoice_to_xml",
    "make_client",
    "make_invoice",
    "make_supplier",
    "write_dataset",
]
