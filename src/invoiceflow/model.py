from dataclasses import dataclass
from datetime import date
from decimal import Decimal

# Convenzione: *_cents = int (centesimi, importi a 2 decimali della fattura).
#              Decimal = quantità, prezzo unitario, aliquote (mai float).

@dataclass(frozen=True, kw_only=True)
class Party:
    """Cedente/prestatore o cessionario/committente."""
    denominazione: str = ""        # ragione sociale (azienda)...
    nome: str = ""                 # ...oppure persona fisica
    cognome: str = ""
    id_paese: str = ""             # IdFiscaleIVA/IdPaese, es. "IT"
    partita_iva: str = ""          # IdFiscaleIVA/IdCodice; "" se privato senza P.IVA
    codice_fiscale: str = ""
    indirizzo: str = ""            # Sede
    cap: str = ""
    comune: str = ""
    provincia: str = ""            # due lettere, solo IT
    nazione: str = "IT"

@dataclass(frozen=True, kw_only=True)
class Adjustment:
    """ScontoMaggiorazione (ripetuto): su una riga o su tutto il documento."""
    tipo: str                          # SC = sconto, MG = maggiorazione
    percentuale: Decimal | None = None
    importo: Decimal | None = None     # fino a 8 decimali; se presente vale più di percentuale

@dataclass(frozen=True, kw_only=True)
class PensionContribution:
    """DatiCassaPrevidenziale (ripetuto): es. il 4% della cassa avvocati, soggetto a IVA."""
    tipo: str                          # TC01..TC22
    aliquota: Decimal                  # AlCassa, percentuale
    importo_cents: int                 # ImportoContributoCassa
    aliquota_iva: Decimal
    natura: str = ""                   # obbligatorio se aliquota_iva == 0

@dataclass(frozen=True, kw_only=True)
class Line:
    """DettaglioLinee (ripetuta)."""
    numero_linea: int
    descrizione: str
    quantita: Decimal | None = None    # opzionale nello schema
    unita_misura: str = ""
    prezzo_unitario: Decimal           # fino a 8 decimali
    prezzo_totale: Decimal             # PrezzoTotale, da 2 a 8 decimali: si arrotonda
                                       # al centesimo solo la somma (ImponibileImporto)
    aliquota_iva: Decimal              # percentuale, es. Decimal("22.00")
    natura: str = ""                   # N1..N7, obbligatorio se aliquota == 0
    sconti: tuple[Adjustment, ...] = ()    # applicati in ordine al prezzo unitario

@dataclass(frozen=True, kw_only=True)
class VatSummary:
    """DatiRiepilogo: UNO per aliquota (lista, non singolo)."""
    aliquota_iva: Decimal
    imponibile_cents: int              # ImponibileImporto
    imposta_cents: int                 # Imposta
    esigibilita_iva: str = ""          # I / D / S
    natura: str = ""
    arrotondamento: Decimal = Decimal(0)   # fino a 8 decimali, anche negativo

@dataclass(frozen=True, kw_only=True)
class Payment:
    """DettaglioPagamento (ripetuto)."""
    modalita: str = ""                 # MP01..MP23
    data_scadenza: date | None = None
    importo_cents: int | None = None
    iban: str = ""

@dataclass(frozen=True, kw_only=True)
class Invoice:
    # DatiGeneraliDocumento
    tipo_documento: str                # TD01..
    divisa: str                        # "EUR"
    data: date                         # Data emissione
    numero: str                        # es. "2026/042"
    importo_totale_cents: int | None = None   # ImportoTotaleDocumento è OPZIONALE
    ritenuta_cents: int = 0            # somma di DatiRitenuta/ImportoRitenuta
    bollo_cents: int = 0               # DatiBollo/ImportoBollo; 0 = nessun bollo
    casse: tuple[PensionContribution, ...] = ()
    sconti: tuple[Adjustment, ...] = ()    # sull'intero documento
    arrotondamento_cents: int = 0      # Arrotondamento sul totale, anche negativo

    cedente: Party
    cessionario: Party
    lines: list[Line]
    vat_summary: list[VatSummary]
    payments: list[Payment]

    # Provenienza — serve a duplicati/dedup e a tracciare da dove viene
    source_path: str = ""
    source_sha256: str = ""            # hash dei byte grezzi del file