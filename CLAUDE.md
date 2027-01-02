# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## Project

**InvoiceFlow** reads the invoices of a freelancer or small business, checks they are correct, and
finds duplicates.

### Scope

Core — finish and test first:
1. **Import**: FatturaPA XML, including digitally signed `.xml.p7m`, and PDFs from foreign
   suppliers that don't use XML (e.g. Amazon, Google).
2. **Checks**: line totals, VAT and grand total add up; VAT number (partita IVA) and IBAN check
   digits are valid (IBAN = mod 97); dates are consistent. Every check is first written as a
   precise rule derived from the official FatturaPA spec (fatturapa.gov.it).
3. **Duplicates**: same invoice uploaded twice, even with different file names or a differently
   formatted invoice number.
4. **Archive and dashboard**: SQLite database + Streamlit UI (spend by month, supplier, category;
   invoices coming due).

Out of scope: sending to SdI, bank connections, automatic payments, full tax management, fraud
detection (tried and removed in Dec 2026; the code is in git history, up to commit c3479e7).

### Progress and next steps

The next steps, in order, and the known bugs are in [ROADMAP.md](ROADMAP.md).

Done (Dec 2026): discounts, pension contributions, stamp duty and rounding are read from XML and
used by the checks.

## Commands

Set up once:

```
python -m venv .venv
# Linux/macOS: source .venv/bin/activate    Windows: .venv\Scripts\activate
make install
```

- `make test` — run pytest
- `make run` — start the Streamlit dashboard
- `make lint` — ruff
- `make typecheck` — mypy (strict)
- `make cov` — tests with coverage
- `make generate OUT=data/generated/run1 N=1000 SEED=42` — fake invoices + `labels.csv`
- `make check` — lint + typecheck + test; **must pass before every commit/PR**

Without an activated venv: `make check PYTHON=.venv/bin/python`.

## Layout

- `src/invoiceflow/importers/` — XML, `.p7m`, PDF readers
- `src/invoiceflow/checks/` — arithmetic, VAT number, IBAN, date checks
- `src/invoiceflow/model.py` — what an invoice is; `storage.py` — the SQLite archive; `upgrade.py` —
  converts archives made by older versions
- `src/invoiceflow/money.py` — money helpers (integer cents / `Decimal`)
- `src/invoiceflow/reports.py` — the dashboard's data (plain values); `display.py` — the same as text;
  `dashboard.py` — Streamlit entry point
- `tools/` — development tools, not part of the program: `generator/` (fake invoices with labelled
  errors and duplicates), `anonymize.py` and `pdf_redact.py` (anonymized copies of real invoices).
  They may import `invoiceflow`, never the other way round
- `tests/unit/` — regular pytest tests; `tests/property/` — hypothesis tests on generated invoices
- `data/` — real and generated invoices; **git-ignored on purpose**, never commit invoices

## Rules

- **Money is never `float`.** Use integer cents or `Decimal`; round VAT exactly as the FatturaPA
  spec says. Use the helpers in `money.py`.
- **Portable**: must run on Windows and Linux. Use `pathlib`, open files with an explicit
  `encoding=`, no shell-outs to external programs (read `.p7m` with a Python library).
- **English names**: variables, fields and database columns are in English. `model.py` gives the
  FatturaPA element behind each field. Italian stays only where it is data: XML element names, words
  looked for in PDFs, messages that name an element.
- **Typed**: all code passes `mypy --strict` and `ruff`.
- **Tested**: every check gets unit tests; invariants like
  "sum of lines = taxable amount" get hypothesis property tests over thousands of random invoices.
- **Scales**: duplicate search must use an index (group by supplier, date and number), not compare
  every invoice with every other — it must stay fast at 100,000 invoices.
- **Parallel**: importing/checking hundreds of PDFs should use multiple cores.
- **Privacy**: real invoices are used only with permission and anonymized; they never go to GitHub.

## Git workflow

- Never commit directly to `main`. Create a branch (e.g. `feature/xml-import`), commit, push,
  open a pull request with `gh pr create`.
- Keep PRs small: one feature or one check per PR.

First-time GitHub setup on a new machine:

```
brew install gh        # or the installer from https://cli.github.com
gh auth login          # GitHub.com → HTTPS → yes to authenticate git → login with browser
gh auth setup-git      # lets plain `git push` use the gh login
```

## How we measure success

- Errors found: alter one random field in 1,000 correct invoices, count how many the checks catch,
  and how many correct invoices they report by mistake.
- PDF reading: % of fields read correctly on real invoices, before and after the checks.
- Speed: duplicate search on 1k / 10k / 100k invoices, pairwise vs. indexed.
