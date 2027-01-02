# ROADMAP.md

Roadmap to develop invoiceflow in a organized way.

### STEP 1 (done, Dec 2026)

Remove the antifraud rules.  Do not remove the python files but exclude them from the pipeline.
This would mean that also the dashboard will need to be modified.

### STEP 2

Finish ordinary FatturaPA, the main format for invoices between Italian businesses.
- (done, Dec 2026) Store discounts, pension contributions, stamp duty and rounding in the archive, and show them in the dashboard.
- Keep the original file of every invoice, also the ones dropped on the dashboard.
- Add a version number to the database, so it upgrades without being deleted.

### STEP 3

Fix the two known bugs.
- Spending totals add up amounts in different currencies (`reports.py` ignores `divisa`).
- "Coming due" lists the payments of credit notes (TD04) as money owed.

### STEP 4

Read PDFs from foreign suppliers (software, cloud, advertising...).
Needs a set of real sample PDFs first.
- Measure the parser on them: fields read correctly, and fields read wrong without a warning.
- Use the embedded XML (Factur-X/ZUGFeRD) when present, then pdfplumber with word positions, then Docling for scans and hard tables.
- The checks decide whether a result is trusted or shown for review.
- Support suppliers without a VAT number, and taxes other than VAT.
- Read discounts, pension contributions, stamp duty and rounding from PDFs too.

### STEP 5

Simplified FatturaPA (`FatturaElettronicaSemplificata`), only if users actually receive them.
Until then, show a clear message: "simplified invoices are not supported yet".
