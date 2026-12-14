"""Checks that the amounts of an invoice add up.

The rules, from the FatturaPA specification (fields of DatiBeniServizi and
DatiGeneraliDocumento):

1. line_total      PrezzoTotale = (PrezzoUnitario +- ScontoMaggiorazione) x Quantita
                   (Quantita missing = 1), within LINE_TOLERANCE (SdI error 00423).
2. taxable_amount  for every DatiRiepilogo, ImponibileImporto = the sum of PrezzoTotale of the
                   lines, plus ImportoContributoCassa of the pension fund contributions, with the
                   same AliquotaIVA and Natura, plus the Arrotondamento of the DatiRiepilogo,
                   rounded half up to the cent, within TAXABLE_TOLERANCE_CENTS (invoicing
                   software rounds in different ways) (SdI error 00422);
                   every (AliquotaIVA, Natura) used has its DatiRiepilogo.
3. vat_amount      Imposta = ImponibileImporto x AliquotaIVA / 100, rounded half up to the cent,
                   within VAT_TOLERANCE_CENTS.
4. document_total  ImportoTotaleDocumento = sum of ImponibileImporto + sum of Imposta
                   (only when ImportoTotaleDocumento is present: it is optional), with or without
                   each of these, when the invoice declares it: the ScontoMaggiorazione of the
                   document, the stamp duty (DatiBollo), the Arrotondamento of the document.
5. payment_amount  the ImportoPagamento of all instalments add up to ImportoTotaleDocumento,
                   with or without its Arrotondamento, and with or without taking away the
                   withholding tax (DatiRitenuta), which the customer pays to the State instead
                   of the supplier.

Choices where the specification is silent:
- several discounts on a line apply one after the other (10% then 5% is 14.5%, not 15%), and an
  Importo wins over a Percentuale when both are written;
- rule 4 says "with or without" because the specification gives no formula for the total. The
  supplier may pay the stamp duty itself, or charge it as a line; a document discount may be
  already inside the line prices. The price of this tolerance: a total that is wrong by exactly
  one of those declared amounts is not reported.

The SdI applies its own, sometimes looser, tolerances; ours are tighter on purpose, because a
correct invoice adds up to the cent.
"""

from collections.abc import Iterable
from decimal import Decimal

from invoiceflow.checks.finding import Finding
from invoiceflow.model import Adjustment, Invoice
from invoiceflow.money import from_cents, to_cents

LINE_TOLERANCE = Decimal("0.01")  # euro
TAXABLE_TOLERANCE_CENTS = 1
VAT_TOLERANCE_CENTS = 1


DISCOUNT = "SC"  # the other Tipo is MG, a surcharge


def adjusted(amount: Decimal, adjustments: Iterable[Adjustment]) -> Decimal:
    """The amount after its discounts and surcharges, applied one after the other."""
    for adjustment in adjustments:
        if adjustment.importo is not None:
            change = adjustment.importo
        else:
            change = amount * (adjustment.percentuale or Decimal(0)) / 100
        amount += -change if adjustment.tipo == DISCOUNT else change
    return amount


def check_line_totals(invoice: Invoice) -> list[Finding]:
    findings = []
    for line in invoice.lines:
        quantity = Decimal(1) if line.quantita is None else line.quantita
        price = adjusted(line.prezzo_unitario, line.sconti)
        expected = quantity * price
        if abs(expected - line.prezzo_totale) > LINE_TOLERANCE:
            before = f" ({line.prezzo_unitario} before discounts)" if line.sconti else ""
            findings.append(
                Finding(
                    "line_total",
                    f"DettaglioLinee[{line.numero_linea}]/PrezzoTotale",
                    f"line {line.numero_linea}: {quantity} x {price}{before} = "
                    f"{expected}, but PrezzoTotale is {line.prezzo_totale}",
                )
            )
    return findings


def check_taxable_amounts(invoice: Invoice) -> list[Finding]:
    findings = []
    sums: dict[tuple[Decimal, str], Decimal] = {}
    for line in invoice.lines:
        key = (line.aliquota_iva, line.natura)
        sums[key] = sums.get(key, Decimal(0)) + line.prezzo_totale
    for contribution in invoice.casse:
        key = (contribution.aliquota_iva, contribution.natura)
        sums[key] = sums.get(key, Decimal(0)) + from_cents(contribution.importo_cents)
    items = "lines and pension contributions" if invoice.casse else "lines"
    summarised = set()
    for summary in invoice.vat_summary:
        key = (summary.aliquota_iva, summary.natura)
        summarised.add(key)
        expected = to_cents(sums.get(key, Decimal(0)) + summary.arrotondamento)
        if abs(expected - summary.imponibile_cents) > TAXABLE_TOLERANCE_CENTS:
            findings.append(
                Finding(
                    "taxable_amount",
                    f"DatiRiepilogo[{_rate(key)}]/ImponibileImporto",
                    f"the {items} at {_rate(key)} add up to {from_cents(expected)}, "
                    f"but ImponibileImporto is {from_cents(summary.imponibile_cents)}",
                )
            )
    for key in sums.keys() - summarised:
        findings.append(
            Finding(
                "taxable_amount",
                "DatiRiepilogo",
                f"there are {items} at {_rate(key)} but no DatiRiepilogo for that rate",
            )
        )
    return findings


def check_vat_amounts(invoice: Invoice) -> list[Finding]:
    findings = []
    for summary in invoice.vat_summary:
        expected = to_cents(from_cents(summary.imponibile_cents) * summary.aliquota_iva / 100)
        if abs(expected - summary.imposta_cents) > VAT_TOLERANCE_CENTS:
            key = (summary.aliquota_iva, summary.natura)
            findings.append(
                Finding(
                    "vat_amount",
                    f"DatiRiepilogo[{_rate(key)}]/Imposta",
                    f"{from_cents(summary.imponibile_cents)} x {summary.aliquota_iva}% = "
                    f"{from_cents(expected)}, but Imposta is {from_cents(summary.imposta_cents)}",
                )
            )
    return findings


def check_document_total(invoice: Invoice) -> list[Finding]:
    if invoice.importo_totale_cents is None:
        return []
    expected = sum(s.imponibile_cents + s.imposta_cents for s in invoice.vat_summary)
    discounted = to_cents(adjusted(from_cents(expected), invoice.sconti))
    accepted = {
        amount + stamp_duty + rounding
        for amount in (expected, discounted)
        for stamp_duty in (0, invoice.bollo_cents)
        for rounding in (0, invoice.arrotondamento_cents)
    }
    if invoice.importo_totale_cents in accepted:
        return []
    others = ", ".join(str(from_cents(amount)) for amount in sorted(accepted - {expected}))
    with_extras = f" (or {others} with discounts, stamp duty or rounding)" if others else ""
    return [
        Finding(
            "document_total",
            "DatiGeneraliDocumento/ImportoTotaleDocumento",
            f"taxable amounts plus VAT add up to {from_cents(expected)}{with_extras}, but "
            f"ImportoTotaleDocumento is {from_cents(invoice.importo_totale_cents)}",
        )
    ]


def check_payment_amounts(invoice: Invoice) -> list[Finding]:
    amounts = [p.importo_cents for p in invoice.payments if p.importo_cents is not None]
    if not amounts or invoice.importo_totale_cents is None:
        return []
    paid = sum(amounts)
    net = invoice.importo_totale_cents - invoice.ritenuta_cents
    if paid - invoice.importo_totale_cents in {
        rounding - withheld
        for rounding in (0, invoice.arrotondamento_cents)
        for withheld in (0, invoice.ritenuta_cents)
    }:
        return []
    withholding = (
        f" ({from_cents(net)} after withholding tax)" if invoice.ritenuta_cents else ""
    )
    return [
        Finding(
            "payment_amount",
            "DatiPagamento/DettaglioPagamento/ImportoPagamento",
            f"the payments add up to {from_cents(paid)}, but ImportoTotaleDocumento is "
            f"{from_cents(invoice.importo_totale_cents)}{withholding}",
        )
    ]


def _rate(key: tuple[Decimal, str]) -> str:
    rate, natura = key
    return f"{rate}%" if not natura else f"{rate}% {natura}"
