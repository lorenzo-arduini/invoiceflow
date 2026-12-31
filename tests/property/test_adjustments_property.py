"""Property tests on random invoices with discounts, pension contributions, stamp duty and
rounding: correct ones pass, wrong ones are still caught, and XML and the archive keep every
field."""

from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from random import Random

from hypothesis import given, settings
from hypothesis import strategies as st

from invoiceflow import reports, storage
from invoiceflow.checks import check_invoice
from invoiceflow.checks.schema import schema_findings
from invoiceflow.importers.xml_parser import parse_invoices
from invoiceflow.model import Adjustment, Invoice, PensionContribution
from tools.generator import (
    corrupt,
    invoice_to_xml,
    make_client,
    make_invoice,
    make_supplier,
)

CENT = Decimal("0.01")


def rounded(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


@st.composite
def invoices(draw: st.DrawFn) -> Invoice:
    """A generated invoice, rebuilt with extras. The amounts are computed here on their own,
    without the code of the checks."""
    rng = Random(draw(st.integers(min_value=0, max_value=2**32)))
    base = make_invoice(rng, make_supplier(rng), make_client(rng), date(2026, 3, 1), "7")

    lines = []
    for line in base.lines:
        price, sconti = line.prezzo_unitario, []
        for rate in draw(st.lists(st.integers(1, 5000), max_size=2)):
            percentage = Decimal(rate) / 100
            if draw(st.booleans()):
                sconti.append(Adjustment(tipo="SC", percentuale=percentage))
                price *= 1 - percentage / 100
            else:
                sconti.append(Adjustment(tipo="MG", percentuale=percentage))
                price *= 1 + percentage / 100
        assert line.quantita is not None
        total = rounded(price * line.quantita)
        lines.append(replace(line, sconti=tuple(sconti), prezzo_totale=total))

    casse = []
    if draw(st.booleans()):
        first = lines[0]
        casse.append(PensionContribution(
            tipo="TC01", aliquota=Decimal(4), importo_cents=draw(st.integers(1, 100_000)),
            aliquota_iva=first.aliquota_iva, natura=first.natura,
        ))

    summaries = []
    for summary in base.vat_summary:
        key = (summary.aliquota_iva, summary.natura)
        rounding = Decimal(draw(st.integers(-99, 99))) / 100
        taxable = sum((x.prezzo_totale for x in lines if (x.aliquota_iva, x.natura) == key),
                      rounding)
        taxable += sum(Decimal(c.importo_cents) / 100 for c in casse
                       if (c.aliquota_iva, c.natura) == key)
        vat = rounded(taxable * summary.aliquota_iva / 100)
        summaries.append(replace(
            summary, arrotondamento=rounding, imponibile_cents=int(taxable * 100),
            imposta_cents=int(vat * 100),
        ))

    stamp_duty = draw(st.sampled_from((0, 200)))
    rounding_cents = draw(st.integers(-99, 99))
    total_cents = sum(s.imponibile_cents + s.imposta_cents for s in summaries)
    total_cents += draw(st.sampled_from((0, stamp_duty))) + draw(
        st.sampled_from((0, rounding_cents))
    )
    return replace(
        base, lines=lines, casse=tuple(casse), vat_summary=summaries, bollo_cents=stamp_duty,
        arrotondamento_cents=rounding_cents, importo_totale_cents=total_cents,
        payments=[replace(base.payments[0], importo_cents=total_cents)],
    )


@settings(max_examples=1000, deadline=None)
@given(invoices())
def test_correct_invoices_with_extras_pass_every_check(invoice: Invoice) -> None:
    assert check_invoice(invoice) == []


@settings(max_examples=1000, deadline=None)
@given(
    invoices(),
    st.sampled_from(("line_total", "taxable_amount", "vat_amount")),
    st.integers(min_value=0),
)
def test_planted_errors_are_still_caught(invoice: Invoice, kind: str, seed: int) -> None:
    corrupted, _, _ = corrupt(invoice, Random(seed), kind)
    assert kind in {finding.code for finding in check_invoice(corrupted)}


@settings(max_examples=1000, deadline=None)
@given(invoices(), st.integers(min_value=500, max_value=50_000), st.booleans())
def test_totals_off_by_more_than_the_extras_are_caught(
    invoice: Invoice, error: int, too_high: bool
) -> None:
    # at least 5.00: more than stamp duty (2.00) and twice the rounding (0.99) together
    assert invoice.importo_totale_cents is not None
    wrong = invoice.importo_totale_cents + (error if too_high else -error)
    codes = {f.code for f in check_invoice(replace(invoice, importo_totale_cents=wrong))}
    assert {"document_total", "payment_amount"} <= codes


@settings(max_examples=300, deadline=None)
@given(invoices())
def test_xml_is_valid_and_read_back_unchanged(invoice: Invoice) -> None:
    xml = invoice_to_xml(invoice, "00001")
    assert schema_findings(xml) == []
    assert parse_invoices(xml) == [invoice]


@st.composite
def adjustments(draw: st.DrawFn) -> Adjustment:
    """Any discount or surcharge, even one that would not add up: here only storage matters."""
    amounts = st.none() | st.decimals(min_value=0, max_value=10**6, places=8)
    return Adjustment(tipo=draw(st.sampled_from(("SC", "MG"))), percentuale=draw(amounts),
                      importo=draw(amounts))


@settings(max_examples=300, deadline=None)
@given(invoices(), st.lists(adjustments(), max_size=3), st.lists(adjustments(), max_size=3))
def test_the_archive_gives_back_what_it_was_given(
    base: Invoice, on_document: list[Adjustment], on_last_line: list[Adjustment]
) -> None:
    lines = [*base.lines[:-1], replace(base.lines[-1], sconti=tuple(on_last_line))]
    invoice = replace(base, sconti=tuple(on_document), lines=lines)
    connection = storage.connect(Path(":memory:"))
    try:
        assert storage.save_invoice(connection, invoice, 0)
        detail = reports.invoice_detail(connection, 1)
    finally:
        connection.close()
    assert detail.lines == invoice.lines
    assert (detail.sconti, detail.casse) == (invoice.sconti, invoice.casse)
    assert detail.bollo_cents == invoice.bollo_cents
    assert detail.arrotondamento_cents == invoice.arrotondamento_cents
    assert detail.vat_summary == invoice.vat_summary
    assert detail.payments == invoice.payments
