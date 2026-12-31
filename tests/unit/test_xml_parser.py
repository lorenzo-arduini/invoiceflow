from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from invoiceflow.importers.xml_parser import InvoiceFormatError, parse_invoices
from invoiceflow.model import Adjustment, PensionContribution

SAMPLE = Path(__file__).parent.parent / "fixtures" / "IT01234567897_00001.xml"


def sample_bytes() -> bytes:
    return SAMPLE.read_bytes()


def test_reads_the_sample_invoice() -> None:
    [invoice] = parse_invoices(sample_bytes())
    assert invoice.document_type == "TD01"
    assert invoice.currency == "EUR"
    assert invoice.issue_date == date(2026, 10, 15)
    assert invoice.number == "2026/123"
    assert invoice.total_cents == 12852


def test_reads_supplier_and_customer() -> None:
    [invoice] = parse_invoices(sample_bytes())
    supplier, customer = invoice.supplier, invoice.customer
    assert supplier.company_name == "Alfa Forniture S.r.l."
    assert (supplier.country_code, supplier.vat_number) == ("IT", "01234567897")
    assert supplier.address == "Via Roma 1"  # NumeroCivico appended
    assert supplier.province == "MI"
    assert (customer.first_name, customer.last_name) == ("Giulia", "Bianchi")  # a person
    assert customer.company_name == ""
    assert customer.vat_number == ""  # a private customer has no partita IVA
    assert customer.tax_code == "BNCGLI85M41L219Q"


def test_reads_lines_vat_summary_and_payments() -> None:
    [invoice] = parse_invoices(sample_bytes())
    first, second = invoice.lines
    assert (first.line_number, first.quantity, first.unit_price) == (
        1,
        Decimal("20.00"),
        Decimal("4.50"),
    )
    assert (first.total_price, first.vat_rate) == (Decimal("90.00"), Decimal("22.00"))
    assert second.description == "Manuale di contabilità"  # accented letters survive
    summaries = [(s.vat_rate, s.taxable_cents, s.vat_cents) for s in invoice.vat_summary]
    assert summaries == [(Decimal("22.00"), 9000, 1980), (Decimal("4.00"), 1800, 72)]
    assert invoice.vat_summary[0].vat_payability == "I"
    assert [(p.amount_cents, p.due_date) for p in invoice.payments] == [
        (6426, date(2026, 11, 15)),
        (6426, date(2026, 12, 15)),
    ]
    assert invoice.payments[0].method == "MP05"
    assert invoice.payments[0].iban == "IT60X0542811101000000123456"


def test_line_totals_keep_all_their_decimals() -> None:
    # PrezzoTotale may have up to 8 decimals; rounding each line to the cent would make
    # three lines of 0.333333 add up to 0.99 instead of the 1.00 of ImponibileImporto.
    xml = sample_bytes().replace(
        b"<PrezzoTotale>90.00</PrezzoTotale>", b"<PrezzoTotale>0.33333333</PrezzoTotale>"
    )
    [invoice] = parse_invoices(xml)
    assert invoice.lines[0].total_price == Decimal("0.33333333")


def test_source_is_recorded() -> None:
    [invoice] = parse_invoices(sample_bytes(), source_path="a/b.xml", source_sha256="abc")
    assert (invoice.source_path, invoice.source_sha256) == ("a/b.xml", "abc")


def test_a_file_with_two_bodies_holds_two_invoices() -> None:
    text = sample_bytes().decode("utf-8")
    start = text.index("<FatturaElettronicaBody>")
    end = text.index("</FatturaElettronicaBody>") + len("</FatturaElettronicaBody>")
    second = text[start:end].replace("2026/123", "2026/124")
    invoices = parse_invoices((text[:end] + second + text[end:]).encode("utf-8"))
    assert [invoice.number for invoice in invoices] == ["2026/123", "2026/124"]
    assert invoices[0].supplier == invoices[1].supplier


def test_any_namespace_prefix_works() -> None:
    renamed = sample_bytes().replace(b"p:FatturaElettronica", b"ns2:FatturaElettronica")
    renamed = renamed.replace(b"xmlns:p=", b"xmlns:ns2=")
    assert parse_invoices(renamed)[0].number == "2026/123"


def test_windows_1252_files_are_read() -> None:
    text = sample_bytes().decode("utf-8").replace('encoding="UTF-8"', 'encoding="windows-1252"')
    [invoice] = parse_invoices(text.encode("cp1252"))
    assert invoice.lines[1].description == "Manuale di contabilità"


def test_optional_total_may_be_missing() -> None:
    xml = sample_bytes().replace(b"<ImportoTotaleDocumento>128.52</ImportoTotaleDocumento>", b"")
    assert parse_invoices(xml)[0].total_cents is None


@pytest.mark.parametrize(
    ("xml", "problem"),
    [
        (b"not xml at all", "not well-formed"),
        (b"<Ordine/>", "root element"),
        (b'<!DOCTYPE x [<!ENTITY a "b">]><x/>', "DOCTYPE"),
    ],
)
def test_files_that_are_not_invoices(xml: bytes, problem: str) -> None:
    with pytest.raises(InvoiceFormatError, match=problem):
        parse_invoices(xml)


def test_a_missing_required_field_is_named() -> None:
    xml = sample_bytes().replace(b"<Numero>2026/123</Numero>", b"")
    with pytest.raises(InvoiceFormatError, match="Numero"):
        parse_invoices(xml)


def test_a_company_or_a_person_is_required() -> None:
    xml = sample_bytes().replace(b"<Nome>Giulia</Nome>", b"")
    with pytest.raises(InvoiceFormatError, match="Nome"):
        parse_invoices(xml)


def test_a_bad_amount_is_reported() -> None:
    xml = sample_bytes().replace(b"<PrezzoTotale>90.00", b"<PrezzoTotale>novanta")
    with pytest.raises(InvoiceFormatError, match="not a number"):
        parse_invoices(xml)


def test_withholding_taxes_are_added_up() -> None:
    block = (
        b"<DatiRitenuta><TipoRitenuta>RT01</TipoRitenuta><ImportoRitenuta>%s</ImportoRitenuta>"
        b"<AliquotaRitenuta>20.00</AliquotaRitenuta><CausalePagamento>A</CausalePagamento>"
        b"</DatiRitenuta>"
    )
    xml = SAMPLE.read_bytes().replace(
        b"<ImportoTotaleDocumento>",
        block % b"20.00" + block % b"1.60" + b"<ImportoTotaleDocumento>",
    )
    assert parse_invoices(xml)[0].withholding_cents == 2160
    assert parse_invoices(SAMPLE.read_bytes())[0].withholding_cents == 0


def with_document_data(block: bytes) -> bytes:
    """The sample with block written before ImportoTotaleDocumento."""
    tag = b"<ImportoTotaleDocumento>"
    return sample_bytes().replace(tag, block + tag)


def test_stamp_duty_amount_may_be_left_out() -> None:
    virtual = b"<DatiBollo><BolloVirtuale>SI</BolloVirtuale>%s</DatiBollo>"
    assert parse_invoices(sample_bytes())[0].stamp_duty_cents == 0
    assert parse_invoices(with_document_data(virtual % b""))[0].stamp_duty_cents == 200
    amount = virtual % b"<ImportoBollo>16.00</ImportoBollo>"
    assert parse_invoices(with_document_data(amount))[0].stamp_duty_cents == 1600


def test_reads_pension_contributions() -> None:
    block = (
        b"<DatiCassaPrevidenziale><TipoCassa>TC01</TipoCassa><AlCassa>4.00</AlCassa>"
        b"<ImportoContributoCassa>3.60</ImportoContributoCassa><AliquotaIVA>0.00</AliquotaIVA>"
        b"<Natura>N2.2</Natura></DatiCassaPrevidenziale>"
    )
    [invoice] = parse_invoices(with_document_data(block))
    assert invoice.pension_contributions == (
        PensionContribution(
            kind="TC01",
            rate=Decimal(4),
            amount_cents=360,
            vat_rate=Decimal(0),
            exemption_code="N2.2",
        ),
    )


def test_reads_discounts_of_the_document_and_of_a_line() -> None:
    discount = (
        b"<ScontoMaggiorazione><Tipo>SC</Tipo><Percentuale>10.00</Percentuale>"
        b"</ScontoMaggiorazione>"
    )
    surcharge = (
        b"<ScontoMaggiorazione><Tipo>MG</Tipo><Importo>0.12345678</Importo></ScontoMaggiorazione>"
    )
    xml = with_document_data(surcharge).replace(
        b"<PrezzoTotale>90.00", discount + surcharge + b"<PrezzoTotale>90.00"
    )
    [invoice] = parse_invoices(xml)
    ten_percent = Adjustment(kind="SC", percentage=Decimal(10))
    extra = Adjustment(kind="MG", amount=Decimal("0.12345678"))
    assert invoice.adjustments == (extra,)  # the discounts of the lines are not mixed in
    assert invoice.lines[0].adjustments == (ten_percent, extra)
    assert invoice.lines[1].adjustments == ()


def test_reads_both_kinds_of_rounding() -> None:
    xml = sample_bytes().replace(
        b"</ImportoTotaleDocumento>",
        b"</ImportoTotaleDocumento><Arrotondamento>-0.52</Arrotondamento>",
    )
    xml = xml.replace(
        b"<ImponibileImporto>90.00",
        b"<Arrotondamento>0.00333333</Arrotondamento><ImponibileImporto>90.00",
    )
    [invoice] = parse_invoices(xml)
    assert invoice.rounding_cents == -52
    assert invoice.vat_summary[0].rounding == Decimal("0.00333333")
    assert invoice.vat_summary[1].rounding == 0
