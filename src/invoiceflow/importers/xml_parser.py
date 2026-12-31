"""Reads FatturaPA XML files (format FPR12 or FPA12) into the shared Invoice model.

The objects built here are those of invoiceflow.model, the data contract shared with the
generator and the checks: field names follow the FatturaPA element names.

The file is parsed from bytes, never decoded by us: the XML declaration says which
encoding it uses (usually UTF-8, sometimes windows-1252), and the parser follows it on
every operating system.

One file can hold several invoices (a "lotto"): one header with the supplier and the
customer, then one FatturaElettronicaBody per invoice. parse_invoices() returns all of them.
"""

import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal, InvalidOperation

from invoiceflow.model import (
    Adjustment,
    Invoice,
    Line,
    Party,
    Payment,
    PensionContribution,
    VatSummary,
)
from invoiceflow.money import to_cents

# ImportoBollo may be left out, because the stamp duty on an invoice is a fixed amount.
STAMP_DUTY_CENTS = 200


class InvoiceFormatError(ValueError):
    """The file is not a FatturaPA invoice we can read; the message says why."""


def parse_invoices(xml: bytes, *, source_path: str = "", source_sha256: str = "") -> list[Invoice]:
    """The invoices in a FatturaPA file. source_path and source_sha256 (the hash of the raw
    file, before any .p7m extraction) are copied into every invoice, to trace where it came
    from and to recognise a file loaded twice."""
    if b"<!DOCTYPE" in xml[:4096]:
        # Invoices never need a DOCTYPE; refusing it blocks entity tricks in untrusted files.
        raise InvoiceFormatError("the file declares a DOCTYPE, which invoices never use")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as error:
        raise InvoiceFormatError(f"not well-formed XML: {error}") from error
    _drop_namespaces(root)
    if root.tag != "FatturaElettronica":
        raise InvoiceFormatError(f"the root element is <{root.tag}>, not <FatturaElettronica>")

    header = _child(root, "FatturaElettronicaHeader")
    supplier = _party(_child(header, "CedentePrestatore"))
    customer = _party(_child(header, "CessionarioCommittente"))
    bodies = root.findall("FatturaElettronicaBody")
    if not bodies:
        raise InvoiceFormatError("missing <FatturaElettronicaBody>")
    return [_invoice(body, supplier, customer, source_path, source_sha256) for body in bodies]


def _drop_namespaces(root: ET.Element) -> None:
    """'{http://...}FatturaElettronica' -> 'FatturaElettronica'. The root is qualified
    (prefix p: or similar), its children usually are not; this way both read the same."""
    for element in root.iter():
        element.tag = element.tag.rpartition("}")[2]


def _invoice(
    body: ET.Element, supplier: Party, customer: Party, source_path: str, source_sha256: str
) -> Invoice:
    general = _child(body, "DatiGenerali/DatiGeneraliDocumento")
    total = _optional(general, "ImportoTotaleDocumento")
    goods = _child(body, "DatiBeniServizi")
    return Invoice(
        document_type=_required(general, "TipoDocumento"),
        currency=_required(general, "Divisa"),
        issue_date=_date(_required(general, "Data")),
        number=_required(general, "Numero"),
        total_cents=None if total is None else to_cents(_decimal(total)),
        withholding_cents=sum(
            to_cents(_decimal(_required(element, "ImportoRitenuta")))
            for element in general.findall("DatiRitenuta")
        ),
        stamp_duty_cents=_stamp_duty(general),
        pension_contributions=tuple(
            _pension(element) for element in general.findall("DatiCassaPrevidenziale")
        ),
        adjustments=_adjustments(general),
        rounding_cents=to_cents(_decimal(_text(general, "Arrotondamento") or "0")),
        supplier=supplier,
        customer=customer,
        lines=[_line(element) for element in goods.findall("DettaglioLinee")],
        vat_summary=[_summary(element) for element in goods.findall("DatiRiepilogo")],
        payments=[
            _payment(element) for element in body.findall("DatiPagamento/DettaglioPagamento")
        ],
        source_path=source_path,
        source_sha256=source_sha256,
    )


def _party(element: ET.Element) -> Party:
    identity = _child(element, "DatiAnagrafici")
    office = _child(element, "Sede")
    address = _required(office, "Indirizzo")
    street_number = _optional(office, "NumeroCivico")
    company_name = _text(identity, "Anagrafica/Denominazione")
    if not company_name:
        # a person: Nome and Cognome take the place of Denominazione
        _required(identity, "Anagrafica/Nome")
        _required(identity, "Anagrafica/Cognome")
    return Party(
        company_name=company_name,
        first_name=_text(identity, "Anagrafica/Nome"),
        last_name=_text(identity, "Anagrafica/Cognome"),
        country_code=_text(identity, "IdFiscaleIVA/IdPaese"),
        vat_number=_text(identity, "IdFiscaleIVA/IdCodice"),
        tax_code=_text(identity, "CodiceFiscale"),
        address=address if street_number is None else f"{address} {street_number}",
        postal_code=_required(office, "CAP"),
        city=_required(office, "Comune"),
        province=_text(office, "Provincia"),
        country=_required(office, "Nazione"),
    )


def _stamp_duty(general: ET.Element) -> int:
    if general.find("DatiBollo") is None:
        return 0
    amount = _optional(general, "DatiBollo/ImportoBollo")
    return STAMP_DUTY_CENTS if amount is None else to_cents(_decimal(amount))


def _pension(element: ET.Element) -> PensionContribution:
    return PensionContribution(
        kind=_required(element, "TipoCassa"),
        rate=_decimal(_required(element, "AlCassa")),
        amount_cents=to_cents(_decimal(_required(element, "ImportoContributoCassa"))),
        vat_rate=_decimal(_required(element, "AliquotaIVA")),
        exemption_code=_text(element, "Natura"),
    )


def _adjustments(element: ET.Element) -> tuple[Adjustment, ...]:
    """The discounts and surcharges of a line, or of the document, in the order written."""
    found = []
    for child in element.findall("ScontoMaggiorazione"):
        percentage, amount = _optional(child, "Percentuale"), _optional(child, "Importo")
        found.append(
            Adjustment(
                kind=_required(child, "Tipo"),
                percentage=None if percentage is None else _decimal(percentage),
                amount=None if amount is None else _decimal(amount),
            )
        )
    return tuple(found)


def _line(element: ET.Element) -> Line:
    quantity = _optional(element, "Quantita")
    return Line(
        line_number=_line_number(_required(element, "NumeroLinea")),
        description=_required(element, "Descrizione"),
        quantity=None if quantity is None else _decimal(quantity),
        unit=_text(element, "UnitaMisura"),
        unit_price=_decimal(_required(element, "PrezzoUnitario")),
        total_price=_decimal(_required(element, "PrezzoTotale")),
        vat_rate=_decimal(_required(element, "AliquotaIVA")),
        exemption_code=_text(element, "Natura"),
        adjustments=_adjustments(element),
    )


def _summary(element: ET.Element) -> VatSummary:
    return VatSummary(
        vat_rate=_decimal(_required(element, "AliquotaIVA")),
        taxable_cents=to_cents(_decimal(_required(element, "ImponibileImporto"))),
        vat_cents=to_cents(_decimal(_required(element, "Imposta"))),
        vat_payability=_text(element, "EsigibilitaIVA"),
        exemption_code=_text(element, "Natura"),
        rounding=_decimal(_text(element, "Arrotondamento") or "0"),
    )


def _payment(element: ET.Element) -> Payment:
    due = _optional(element, "DataScadenzaPagamento")
    return Payment(
        method=_required(element, "ModalitaPagamento"),
        due_date=None if due is None else _date(due),
        amount_cents=to_cents(_decimal(_required(element, "ImportoPagamento"))),
        iban=_text(element, "IBAN"),
    )


def _child(element: ET.Element, path: str) -> ET.Element:
    found = element.find(path)
    if found is None:
        raise InvoiceFormatError(f"missing <{path}> inside <{element.tag}>")
    return found


def _optional(element: ET.Element, path: str) -> str | None:
    found = element.find(path)
    if found is None or found.text is None or not found.text.strip():
        return None
    return found.text.strip()


def _text(element: ET.Element, path: str) -> str:
    """An optional text field; "" when absent, as in the shared model."""
    return _optional(element, path) or ""


def _required(element: ET.Element, path: str) -> str:
    text = _optional(element, path)
    if text is None:
        raise InvoiceFormatError(f"missing or empty <{path}> inside <{element.tag}>")
    return text


def _decimal(text: str) -> Decimal:
    try:
        number = Decimal(text)
    except InvalidOperation as error:
        raise InvoiceFormatError(f"{text!r} is not a number") from error
    if not number.is_finite():
        raise InvoiceFormatError(f"{text!r} is not a number")
    return number


def _line_number(text: str) -> int:
    if not text.isascii() or not text.isdigit():
        raise InvoiceFormatError(f"{text!r} is not a line number")
    return int(text)


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise InvoiceFormatError(f"{text!r} is not a date (YYYY-MM-DD)") from error
