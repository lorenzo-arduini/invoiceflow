"""Ways to make a correct invoice wrong (errors) or a re-upload (duplicates).

Errors change exactly ONE field, so the invoice breaks exactly one check. Amount changes are at
least 2 cents, beyond the 1-cent rounding tolerance the FatturaPA rules allow.
"""

import re
from dataclasses import replace
from datetime import timedelta
from random import Random

from invoiceflow.model import Invoice
from invoiceflow.money import from_cents, to_cents

ERROR_KINDS: tuple[str, ...] = (
    "line_total",             # one PrezzoTotale != Quantita x PrezzoUnitario
    "vat_amount",             # one Imposta != ImponibileImporto x AliquotaIVA
    "taxable_amount",         # one ImponibileImporto != sum of its lines
    "document_total",         # ImportoTotaleDocumento != taxable amounts + VAT
    "payment_amount",         # ImportoPagamento != ImportoTotaleDocumento
    "supplier_vat_number",    # one digit of the supplier's VAT number changed
    "iban",                   # one digit of the IBAN changed
    "due_date_before_issue",  # DataScadenzaPagamento before Data
)


def _amount_delta(rng: Random, current: int) -> int:
    """A nonzero change of at least 2 cents that keeps the amount non-negative."""
    magnitude = rng.randint(2, max(2, min(50_000, current // 2 or 2)))
    if current - magnitude < 0 or rng.random() < 0.5:
        return magnitude
    return -magnitude


def _change_one_digit(value: str, rng: Random, start: int = 0) -> str:
    positions = [i for i in range(start, len(value)) if value[i].isdigit()]
    i = rng.choice(positions)
    new_digit = rng.choice([d for d in "0123456789" if d != value[i]])
    return value[:i] + new_digit + value[i + 1:]


def corrupt(invoice: Invoice, rng: Random, kind: str | None = None) -> tuple[Invoice, str, str]:
    """Alter one field of a correct invoice. Returns (invoice, kind, human-readable detail)."""
    kind = kind if kind is not None else rng.choice(ERROR_KINDS)
    if kind == "line_total":
        i = rng.randrange(len(invoice.lines))
        line = invoice.lines[i]
        old = to_cents(line.total_price)
        new = old + _amount_delta(rng, old)
        lines = list(invoice.lines)
        lines[i] = replace(line, total_price=from_cents(new))
        detail = (f"line {line.line_number} PrezzoTotale {line.total_price}"
                  f" -> {from_cents(new)}")
        return replace(invoice, lines=lines), kind, detail
    if kind in ("vat_amount", "taxable_amount"):
        i = rng.randrange(len(invoice.vat_summary))
        summary = invoice.vat_summary[i]
        summaries = list(invoice.vat_summary)
        if kind == "vat_amount":
            new = summary.vat_cents + _amount_delta(rng, summary.vat_cents)
            summaries[i] = replace(summary, vat_cents=new)
            old = summary.vat_cents
        else:
            new = summary.taxable_cents + _amount_delta(rng, summary.taxable_cents)
            summaries[i] = replace(summary, taxable_cents=new)
            old = summary.taxable_cents
        detail = f"VAT summary {summary.vat_rate}%: {from_cents(old)} -> {from_cents(new)}"
        return replace(invoice, vat_summary=summaries), kind, detail
    if kind == "document_total":
        old = invoice.total_cents or 0
        new = old + _amount_delta(rng, old)
        detail = f"ImportoTotaleDocumento {from_cents(old)} -> {from_cents(new)}"
        return replace(invoice, total_cents=new), kind, detail
    if kind == "payment_amount":
        payment = invoice.payments[0]
        old = payment.amount_cents or 0
        new = old + _amount_delta(rng, old)
        payments = [replace(payment, amount_cents=new), *invoice.payments[1:]]
        detail = f"ImportoPagamento {from_cents(old)} -> {from_cents(new)}"
        return replace(invoice, payments=payments), kind, detail
    if kind == "supplier_vat_number":
        old_vat = invoice.supplier.vat_number
        new_vat = _change_one_digit(old_vat, rng)
        supplier = replace(invoice.supplier, vat_number=new_vat, tax_code=new_vat)
        return replace(invoice, supplier=supplier), kind, f"VAT number {old_vat} -> {new_vat}"
    if kind == "iban":
        payment = invoice.payments[0]
        new_iban = _change_one_digit(payment.iban, rng, start=5)  # BBAN digits after the CIN
        payments = [replace(payment, iban=new_iban), *invoice.payments[1:]]
        return replace(invoice, payments=payments), kind, f"IBAN {payment.iban} -> {new_iban}"
    if kind == "due_date_before_issue":
        payment = invoice.payments[0]
        due = invoice.issue_date - timedelta(days=rng.randint(1, 60))
        payments = [replace(payment, due_date=due), *invoice.payments[1:]]
        detail = f"due date {due.isoformat()} before issue date {invoice.issue_date.isoformat()}"
        return replace(invoice, payments=payments), kind, detail
    raise ValueError(f"unknown error kind {kind!r}")


def reformat_number(number: str, rng: Random) -> str:
    """The same invoice number written differently (padding, separators, prefix, case)."""
    candidates = {
        number.replace("/", "-"),
        number.replace("-", "/"),
        number.replace("/", " / "),
        re.sub(r"\d+", lambda m: m.group().lstrip("0") or "0", number),
        re.sub(r"\d+", lambda m: m.group().zfill(6) if len(m.group()) < 4 else m.group(), number),
        f"N. {number}",
        number.lower(),
    }
    candidates.discard(number)
    return rng.choice(sorted(candidates))
