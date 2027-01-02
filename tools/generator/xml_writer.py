"""Serialize an Invoice as FatturaPA 1.2 XML (FPR12, invoices between private parties).

Element order follows the official XSD (Schema_del_file_xml_FatturaPA_v1.2.x).
"""

import xml.etree.ElementTree as ET
from collections.abc import Iterable
from decimal import Decimal

from invoiceflow.model import Adjustment, Invoice, Party
from invoiceflow.money import from_cents

NAMESPACE = "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2"
ET.register_namespace("p", NAMESPACE)


def _sub(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    element = ET.SubElement(parent, tag)
    if text is not None:
        element.text = text
    return element


def format_amount(cents: int) -> str:
    """Amount with exactly 2 decimals, e.g. 12345 -> '123.45'."""
    return f"{from_cents(cents):.2f}"


def format_decimal(value: Decimal) -> str:
    """Quantity / unit price / rate: at least 2 decimals, no trailing zeros beyond that."""
    exponent = value.normalize().as_tuple().exponent
    places = max(2, -exponent) if isinstance(exponent, int) else 2
    return f"{value:.{places}f}"


def _party(parent: ET.Element, tag: str, party: Party, tax_regime: str | None) -> None:
    node = _sub(parent, tag)
    identity = _sub(node, "DatiAnagrafici")
    if party.vat_number:
        vat_id = _sub(identity, "IdFiscaleIVA")
        _sub(vat_id, "IdPaese", party.country_code)
        _sub(vat_id, "IdCodice", party.vat_number)
    if party.tax_code:
        _sub(identity, "CodiceFiscale", party.tax_code)
    name_node = _sub(identity, "Anagrafica")
    if party.company_name:
        _sub(name_node, "Denominazione", party.company_name)
    else:
        _sub(name_node, "Nome", party.first_name)
        _sub(name_node, "Cognome", party.last_name)
    if tax_regime is not None:
        _sub(identity, "RegimeFiscale", tax_regime)
    office = _sub(node, "Sede")
    _sub(office, "Indirizzo", party.address)
    _sub(office, "CAP", party.postal_code)
    _sub(office, "Comune", party.city)
    if party.province:
        _sub(office, "Provincia", party.province)
    _sub(office, "Nazione", party.country)


def _adjustments(parent: ET.Element, adjustments: Iterable[Adjustment]) -> None:
    for adjustment in adjustments:
        node = _sub(parent, "ScontoMaggiorazione")
        _sub(node, "Tipo", adjustment.kind)
        if adjustment.percentage is not None:
            _sub(node, "Percentuale", format_decimal(adjustment.percentage))
        if adjustment.amount is not None:
            _sub(node, "Importo", format_decimal(adjustment.amount))


def invoice_to_xml(invoice: Invoice, file_number: str) -> bytes:
    """UTF-8 encoded FatturaPA XML document for `invoice`."""
    root = ET.Element(f"{{{NAMESPACE}}}FatturaElettronica", versione="FPR12")

    header = _sub(root, "FatturaElettronicaHeader")
    transmission = _sub(header, "DatiTrasmissione")
    sender = _sub(transmission, "IdTrasmittente")
    _sub(sender, "IdPaese", invoice.supplier.country_code)
    _sub(sender, "IdCodice", invoice.supplier.vat_number)
    _sub(transmission, "ProgressivoInvio", file_number)
    _sub(transmission, "FormatoTrasmissione", "FPR12")
    _sub(transmission, "CodiceDestinatario", "0000000")
    # RF19 = regime forfettario: such suppliers charge no VAT (Natura N2.2).
    flat_rate = all(line.exemption_code == "N2.2" for line in invoice.lines)
    _party(header, "CedentePrestatore", invoice.supplier, "RF19" if flat_rate else "RF01")
    _party(header, "CessionarioCommittente", invoice.customer, None)

    body = _sub(root, "FatturaElettronicaBody")
    document = _sub(_sub(body, "DatiGenerali"), "DatiGeneraliDocumento")
    _sub(document, "TipoDocumento", invoice.document_type)
    _sub(document, "Divisa", invoice.currency)
    _sub(document, "Data", invoice.issue_date.isoformat())
    _sub(document, "Numero", invoice.number)
    if invoice.stamp_duty_cents:
        stamp_duty = _sub(document, "DatiBollo")
        _sub(stamp_duty, "BolloVirtuale", "SI")
        _sub(stamp_duty, "ImportoBollo", format_amount(invoice.stamp_duty_cents))
    for contribution in invoice.pension_contributions:
        fund = _sub(document, "DatiCassaPrevidenziale")
        _sub(fund, "TipoCassa", contribution.kind)
        _sub(fund, "AlCassa", format_decimal(contribution.rate))
        _sub(fund, "ImportoContributoCassa", format_amount(contribution.amount_cents))
        _sub(fund, "AliquotaIVA", format_decimal(contribution.vat_rate))
        if contribution.exemption_code:
            _sub(fund, "Natura", contribution.exemption_code)
    _adjustments(document, invoice.adjustments)
    if invoice.total_cents is not None:
        _sub(document, "ImportoTotaleDocumento", format_amount(invoice.total_cents))
    if invoice.rounding_cents:
        _sub(document, "Arrotondamento", format_amount(invoice.rounding_cents))

    goods = _sub(body, "DatiBeniServizi")
    for line in invoice.lines:
        detail = _sub(goods, "DettaglioLinee")
        _sub(detail, "NumeroLinea", str(line.line_number))
        _sub(detail, "Descrizione", line.description)
        if line.quantity is not None:
            _sub(detail, "Quantita", format_decimal(line.quantity))
        if line.unit:
            _sub(detail, "UnitaMisura", line.unit)
        _sub(detail, "PrezzoUnitario", format_decimal(line.unit_price))
        _adjustments(detail, line.adjustments)
        _sub(detail, "PrezzoTotale", format_decimal(line.total_price))
        _sub(detail, "AliquotaIVA", format_decimal(line.vat_rate))
        if line.exemption_code:
            _sub(detail, "Natura", line.exemption_code)
    for summary in invoice.vat_summary:
        summary_node = _sub(goods, "DatiRiepilogo")
        _sub(summary_node, "AliquotaIVA", format_decimal(summary.vat_rate))
        if summary.exemption_code:
            _sub(summary_node, "Natura", summary.exemption_code)
        if summary.rounding:
            _sub(summary_node, "Arrotondamento", format_decimal(summary.rounding))
        _sub(summary_node, "ImponibileImporto", format_amount(summary.taxable_cents))
        _sub(summary_node, "Imposta", format_amount(summary.vat_cents))
        if summary.vat_payability:
            _sub(summary_node, "EsigibilitaIVA", summary.vat_payability)

    if invoice.payments:
        payment_node = _sub(body, "DatiPagamento")
        _sub(payment_node, "CondizioniPagamento", "TP02")  # payment in full
        for payment in invoice.payments:
            detail = _sub(payment_node, "DettaglioPagamento")
            _sub(detail, "ModalitaPagamento", payment.method)
            if payment.due_date is not None:
                _sub(detail, "DataScadenzaPagamento", payment.due_date.isoformat())
            if payment.amount_cents is not None:
                _sub(detail, "ImportoPagamento", format_amount(payment.amount_cents))
            if payment.iban:
                _sub(detail, "IBAN", payment.iban)

    ET.indent(root)
    xml: bytes = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    return xml
