"""An invoice, as every part of the program sees it.

Names are in English; the comment next to each field gives the FatturaPA element it comes from.
Amounts in *_cents are integers. Quantities, unit prices, rates and amounts with more than two
decimals are Decimal. Never float.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, kw_only=True)
class Party:
    """The supplier (CedentePrestatore) or the customer (CessionarioCommittente)."""

    company_name: str = ""  # Denominazione, for a company...
    first_name: str = ""  # Nome, ...or for a person
    last_name: str = ""  # Cognome
    country_code: str = ""  # IdFiscaleIVA/IdPaese, e.g. "IT"
    vat_number: str = ""  # IdFiscaleIVA/IdCodice (partita IVA); "" for a private customer
    tax_code: str = ""  # CodiceFiscale
    address: str = ""  # Sede/Indirizzo and NumeroCivico
    postal_code: str = ""  # Sede/CAP
    city: str = ""  # Sede/Comune
    province: str = ""  # Sede/Provincia, two letters, only in Italy
    country: str = "IT"  # Sede/Nazione


@dataclass(frozen=True, kw_only=True)
class Adjustment:
    """ScontoMaggiorazione: a discount or surcharge, on a line or on the whole document."""

    kind: str  # Tipo: SC = discount, MG = surcharge
    percentage: Decimal | None = None  # Percentuale
    amount: Decimal | None = None  # Importo, up to 8 decimals; wins over the percentage


@dataclass(frozen=True, kw_only=True)
class PensionContribution:
    """DatiCassaPrevidenziale: e.g. the 4% of the lawyers' pension fund. VAT applies to it."""

    kind: str  # TipoCassa: TC01..TC22
    rate: Decimal  # AlCassa, a percentage
    amount_cents: int  # ImportoContributoCassa
    vat_rate: Decimal  # AliquotaIVA
    exemption_code: str = ""  # Natura, required when vat_rate is 0


@dataclass(frozen=True, kw_only=True)
class Line:
    """DettaglioLinee."""

    line_number: int  # NumeroLinea
    description: str  # Descrizione
    quantity: Decimal | None = None  # Quantita, optional
    unit: str = ""  # UnitaMisura
    unit_price: Decimal  # PrezzoUnitario, up to 8 decimals
    # PrezzoTotale, 2 to 8 decimals: only the sum of the lines is rounded to the cent
    total_price: Decimal
    vat_rate: Decimal  # AliquotaIVA, a percentage, e.g. Decimal("22.00")
    exemption_code: str = ""  # Natura: N1..N7, why there is no VAT; required when vat_rate is 0
    adjustments: tuple[Adjustment, ...] = ()  # applied to the unit price, in order


@dataclass(frozen=True, kw_only=True)
class VatSummary:
    """DatiRiepilogo: one for each VAT rate."""

    vat_rate: Decimal  # AliquotaIVA
    taxable_cents: int  # ImponibileImporto
    vat_cents: int  # Imposta
    vat_payability: str = ""  # EsigibilitaIVA: I = immediate, D = deferred, S = split payment
    exemption_code: str = ""  # Natura
    rounding: Decimal = Decimal(0)  # Arrotondamento, up to 8 decimals, also negative


@dataclass(frozen=True, kw_only=True)
class Payment:
    """DettaglioPagamento: one instalment."""

    method: str = ""  # ModalitaPagamento: MP01..MP23
    due_date: date | None = None  # DataScadenzaPagamento
    amount_cents: int | None = None  # ImportoPagamento
    iban: str = ""  # IBAN


@dataclass(frozen=True, kw_only=True)
class Invoice:
    # from DatiGeneraliDocumento
    document_type: str  # TipoDocumento: TD01 = invoice, TD04 = credit note...
    currency: str  # Divisa, e.g. "EUR"
    issue_date: date  # Data
    number: str  # Numero, e.g. "2026/042"
    total_cents: int | None = None  # ImportoTotaleDocumento, optional
    withholding_cents: int = 0  # the sum of DatiRitenuta/ImportoRitenuta
    stamp_duty_cents: int = 0  # DatiBollo/ImportoBollo; 0 = no stamp duty
    pension_contributions: tuple[PensionContribution, ...] = ()  # DatiCassaPrevidenziale
    adjustments: tuple[Adjustment, ...] = ()  # ScontoMaggiorazione on the whole document
    rounding_cents: int = 0  # Arrotondamento of the total, also negative

    supplier: Party
    customer: Party
    lines: list[Line]
    vat_summary: list[VatSummary]
    payments: list[Payment]

    # where it was read from, to trace it and to recognise a file loaded twice
    source_path: str = ""
    source_sha256: str = ""  # hash of the raw bytes of the file
