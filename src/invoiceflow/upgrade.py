"""Brings an archive made by an older version up to date, keeping everything in it.

storage.connect() calls upgrade() first, then creates the tables that are still missing.
"""

import sqlite3

# Until December 2026 most names were Italian: table -> {old column: new column}.
RENAMED_COLUMNS = {
    "suppliers": {
        "id_paese": "country_code",
        "partita_iva": "vat_number",
        "nome": "name",
        "codice_fiscale": "tax_code",
    },
    "invoices": {
        "cedente_id": "supplier_id",
        "tipo_documento": "document_type",
        "numero": "number",
        "data": "issue_date",
        "divisa": "currency",
        "importo_totale_cents": "total_cents",
        "cessionario_nome": "customer_name",
        "cessionario_partita_iva": "customer_vat_number",
        "cessionario_codice_fiscale": "customer_tax_code",
        "bollo_cents": "stamp_duty_cents",
        "arrotondamento_cents": "rounding_cents",
    },
    "lines": {
        "numero_linea": "line_number",
        "descrizione": "description",
        "quantita": "quantity",
        "unita_misura": "unit",
        "prezzo_unitario": "unit_price",
        "prezzo_totale": "total_price",
        "aliquota_iva": "vat_rate",
        "natura": "exemption_code",
    },
    "vat_summary": {
        "aliquota_iva": "vat_rate",
        "imponibile_cents": "taxable_cents",
        "imposta_cents": "vat_cents",
        "esigibilita_iva": "vat_payability",
        "natura": "exemption_code",
        "arrotondamento": "rounding",
    },
    "adjustments": {"tipo": "kind", "percentuale": "percentage", "importo": "amount"},
    "pension_contributions": {
        "tipo": "kind",
        "aliquota": "rate",
        "importo_cents": "amount_cents",
        "aliquota_iva": "vat_rate",
        "natura": "exemption_code",
    },
    "payments": {
        "modalita": "method",
        "data_scadenza": "due_date",
        "importo_cents": "amount_cents",
    },
    "supplier_categories": {"cedente_id": "supplier_id"},
}

# Columns added later: (table, column, type). The invoices already in the archive get NULL there:
# nobody recorded those amounts, which is not the same as their being zero.
ADDED_COLUMNS = (
    ("invoices", "stamp_duty_cents", "INTEGER"),
    ("invoices", "rounding_cents", "INTEGER"),
    ("vat_summary", "rounding", "TEXT"),
)


def upgrade(connection: sqlite3.Connection) -> None:
    """Does nothing to a new archive, or to one that is already up to date."""
    if _columns(connection, "cedenti"):
        _rename_to_english(connection)
    for table, column, kind in ADDED_COLUMNS:
        existing = _columns(connection, table)
        if existing and column not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _rename_to_english(connection: sqlite3.Connection) -> None:
    with connection:  # one transaction: an archive is never left half renamed
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("ALTER TABLE cedenti RENAME TO suppliers")
        connection.execute("DROP INDEX IF EXISTS invoices_by_cedente")
        for table, names in RENAMED_COLUMNS.items():
            existing = _columns(connection, table)
            for old, new in names.items():
                if old in existing:
                    connection.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    """The columns of a table; none if the table does not exist."""
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
