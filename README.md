# InvoiceFlow

InvoiceFlow reads the invoices a freelancer or small business receives, checks that each one is
correct and finds duplicates. A Streamlit dashboard shows spending and payments coming due.

It reads Italian e-invoices (FatturaPA XML, including digitally signed `.xml.p7m`) and Italian
PDF invoices.

## Setup

Needs Python 3.11 or newer and GNU `make`. It runs on Linux, macOS and Windows.

```
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
make install
```

Activate the virtual environment in every new terminal, or add `PYTHON=.venv/bin/python` to each
`make` command.

## Try it in two minutes

The generator creates realistic fake invoices with planted errors and duplicates, so you can try
everything without real data:

```
make generate OUT=data/generated/demo N=1000 SEED=42
make import IN=data/generated/demo/invoices CATEGORIES=data/generated/demo/suppliers.csv
make run
```

`make run` opens the dashboard at http://localhost:8501. A menu on the left opens one page at a
time:

- spending by month, supplier and category;
- payments coming due in a chosen period;
- invoices that failed the checks, as a table you can filter by check;
- invoices uploaded more than once, and which copy is counted;
- one invoice in detail: header, lines with their discounts, pension contributions, stamp duty,
  rounding, VAT summary, payments and everything found in it;
- supplier categories, which you can set and remove.

You can also drop `.xml`, `.xml.p7m` and `.pdf` files on **Add invoices** in the sidebar. They
are imported and checked on the spot, and a box at the top of the page says what was found in
each one: a duplicate, failed checks, or all clear. The dashboard starts
with an empty archive if none exists yet.

The generator refuses to write into a folder that already holds invoices: choose a new `OUT`.

## Use your own invoices

1. **Anonymize them:**
   ```
   make anonymize ORIGINALS=path/to/your/invoices ANONYMIZED=data/real/xml
   ```
   Originals are only read. XML copies go to `data/real/xml`, PDF copies to `data/real/pdf`.
   Names, VAT numbers, tax codes, IBANs and addresses are replaced by consistent fakes;
   amounts, dates and invoice numbers are kept. The secret key is created in
   `data/anonymize.key`: keep it private.
2. **Import them:** `make import IN=data/real`. Subfolders are included, and importing the same
   files again adds nothing. For a few files, you can instead drop them on **Add invoices** in
   the dashboard sidebar.
3. **Open the dashboard:** `make run`.

An archive made by an older version still opens, but check results, discounts, pension
contributions, stamp duty and rounding are saved at import time: to fill them in for old invoices,
delete `data/invoiceflow.sqlite` and import again. This also deletes the supplier categories, and
you need the original files, including those you dropped on the dashboard.

## Commands

| Command | What it does |
|---|---|
| `make generate OUT= N= SEED=` | Fake invoices in `OUT/invoices/`, with the answer key in `OUT/labels.csv` |
| `make import IN= [DB=] [CATEGORIES=]` | Read `.xml`, `.xml.p7m` and `.pdf` files into the SQLite archive and check them |
| `make run` | Start the dashboard, where you can also drop new invoices |
| `make duplicates [DB=]` | List invoices uploaded more than once |
| `make anonymize ORIGINALS= ANONYMIZED=` | Make anonymized copies of real invoices |
| `python -m invoiceflow.checks.evaluate DIR` | Measure the checks on a generated dataset |
| `python -m invoiceflow.checks.schema FILE...` | Validate XML files against the official schema |

The archive is `data/invoiceflow.sqlite` unless you pass `DB=`.

## What it checks

**Correctness:** each rule comes from the FatturaPA specification.
- Line totals equal quantity × unit price, after any discounts and surcharges.
- Each VAT summary equals its lines plus pension fund contributions (*cassa previdenziale*),
  within 1 cent.
- VAT equals taxable amount × rate.
- The grand total equals taxable amounts plus VAT, with or without the stamp duty (*bollo*),
  discount and rounding the invoice declares.
- Payments add up to the total, with or without its declared rounding and withholding tax.
- VAT number and IBAN check digits are valid.
- Due dates are not before the invoice date.
- XML files are valid against the official schema.

**Duplicates:** the same supplier, date and invoice number, even when the number is written
differently (`2026/007`, `2026-7` and `N. 2026/007` all match).

Invoices that fail a check stay in the spending totals, with a note, so a real cost never
disappears because of a warning.

## Results

Measured on 10,000 generated invoices (seed 12345), with 476 planted errors and 300 duplicates.

| Measurement | Caught | Planted | False alarms |
|---|---|---|---|
| Errors, all eight kinds | 476 | 476 | 0 on 9,524 invoices that should pass |

To reproduce:

```
make generate OUT=data/generated/seed12345 N=10000 SEED=12345
python -m invoiceflow.checks.evaluate data/generated/seed12345
```

## Limits

- **Not built:** checking that VAT numbers exist (EU VIES), and importing on several cores.
- **PDFs:** scans are refused (no OCR).  Outside the official SdI layout, item lines are not read.
- **Discounts, pension contributions, stamp duty and rounding** are read from XML but not from
  PDFs, so a PDF using them can still get a warning.
- **Grand total:** a total that is wrong by exactly the declared stamp duty, discount or rounding
  is not reported, because the specification does not say whether the total includes them.
- **Signed files** named `.p7m` without `.xml` are not picked up by the import.
- **Anonymized copies** keep dates, amounts and invoice numbers.

## Project layout

| Path | Contents |
|---|---|
| `src/invoiceflow/model.py` | The shared description of an invoice, used by every module |
| `src/invoiceflow/money.py` | Money as integer cents or `Decimal`, never `float` |
| `src/invoiceflow/importers/` | XML, `.p7m` and PDF readers, and the folder import |
| `src/invoiceflow/storage.py`, `upgrade.py` | The SQLite archive, and the conversion of older ones |
| `src/invoiceflow/checks/` | Correctness checks and the official schema |
| `src/invoiceflow/duplicates.py` | Duplicate search, grouped by key instead of comparing every pair |
| `src/invoiceflow/reports.py` | The data the dashboard shows, read and computed from the archive |
| `src/invoiceflow/display.py`, `dashboard.py` | That data written as text, and the Streamlit pages |
| `tools/generator/` | Fake invoices with labelled errors and duplicates |
| `tools/anonymize.py`, `pdf_redact.py` | Anonymizer for XML, `.p7m` and PDF |
| `tests/unit/`, `tests/property/` | pytest tests, and hypothesis tests on thousands of random invoices |

## Development

- `make check` runs ruff, `mypy --strict` and the tests, and must pass before every commit.
- `make cov` shows test coverage.
- Never commit to `main`: work on a branch and open a pull request.
- `data/` is git-ignored on purpose. Real invoices, anonymized copies and the anonymizer key
  never go to GitHub.
