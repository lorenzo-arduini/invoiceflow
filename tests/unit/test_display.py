from datetime import date
from decimal import Decimal

from invoiceflow import display
from invoiceflow.model import Adjustment, Line, Payment, PensionContribution, VatSummary
from invoiceflow.reports import InvoiceDetail

DETAIL = InvoiceDetail(
    supplier="Alfa S.r.l.",
    supplier_vat="IT01234567897",
    customer="Giulia Bianchi",
    tipo_documento="TD01",
    numero="7",
    data="2026-03-05",
    total_cents=123456,
    source_path="a/b.xml",
    bollo_cents=200,
    arrotondamento_cents=-52,
    lines=[],
    sconti=(Adjustment(tipo="SC", importo=Decimal("0.50")),),
    casse=(
        PensionContribution(tipo="TC01", aliquota=Decimal("4.00"), importo_cents=360,
                            aliquota_iva=Decimal("22.00")),
        PensionContribution(tipo="TC22", aliquota=Decimal("2.00"), importo_cents=180,
                            aliquota_iva=Decimal("0.00"), natura="N2.2"),
    ),
    vat_summary=[],
    payments=[],
)


def test_money() -> None:
    assert display.euros(123456) == "€ 1,234.56"
    assert [display.whole_euros(cents) for cents in (149, 150, 0)] == [1, 2, 0]


def test_discounts_and_surcharges() -> None:
    assert display.adjustment(Adjustment(tipo="SC", percentuale=Decimal("10.00"))) == "-10.00%"
    surcharge = Adjustment(tipo="MG", importo=Decimal("0.12345678"))
    assert display.adjustment(surcharge) == "€ +0.12345678"
    # an amount wins over a percentage when both are written, as in the checks
    both = Adjustment(tipo="MG", percentuale=Decimal(3), importo=Decimal("0.50"))
    assert display.adjustment(both) == "€ +0.50"


def test_header() -> None:
    assert display.header(DETAIL) == {
        "Supplier": "Alfa S.r.l. (IT01234567897)",
        "Customer": "Giulia Bianchi",
        "Document": "TD01 n. 7 of 2026-03-05",
        "Total": "€ 1,234.56",
        "File": "a/b.xml",
    }


def test_other_amounts() -> None:
    assert [(row["what"], row["amount"]) for row in display.other_amount_rows(DETAIL)] == [
        ("Discount or surcharge on the whole document", "€ -0.50"),
        ("Pension contribution TC01 4.00% (VAT 22.00%)", "€ 3.60"),
        ("Pension contribution TC22 2.00% (VAT 0.00% N2.2)", "€ 1.80"),
        ("Stamp duty", "€ 2.00"),
        ("Rounding of the total", "€ -0.52"),
    ]


def test_lines() -> None:
    discounts = (Adjustment(tipo="SC", percentuale=Decimal(10)),
                 Adjustment(tipo="MG", importo=Decimal(1)))
    line = Line(numero_linea=1, descrizione="Carta", prezzo_unitario=Decimal("4.50"),
                prezzo_totale=Decimal("5.05"), aliquota_iva=Decimal("22.00"), sconti=discounts)
    [row] = display.line_rows([line])
    assert (row["#"], row["quantity"], row["unit price"]) == ("1", "", "4.50")
    assert (row["discounts"], row["total"]) == ("-10%, € +1", "5.05")


def test_vat_summary_and_payments() -> None:
    summary = VatSummary(aliquota_iva=Decimal("22.00"), imponibile_cents=9000, imposta_cents=1980)
    rounded = VatSummary(aliquota_iva=Decimal("4.00"), imponibile_cents=1800, imposta_cents=72,
                         arrotondamento=Decimal("0.00333333"))
    rows = display.vat_rows([summary, rounded])
    assert [row["rounding"] for row in rows] == ["", "+0.00333333"]
    assert (rows[0]["taxable"], rows[0]["VAT"]) == ("€ 90.00", "€ 19.80")

    due = Payment(modalita="MP05", data_scadenza=date(2026, 4, 1), importo_cents=6426)
    rows = display.payment_rows([due, Payment()])
    assert [(row["due"], row["amount"]) for row in rows] == [("2026-04-01", "€ 64.26"), ("", "")]
