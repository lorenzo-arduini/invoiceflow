-- An archive as InvoiceFlow made it until December 2026, with Italian names: two copies of the
-- sample invoice, the second with a wrong total, and a supplier category.
BEGIN TRANSACTION;
CREATE TABLE cedenti (
    id INTEGER PRIMARY KEY,
    id_paese TEXT NOT NULL,
    partita_iva TEXT NOT NULL,
    nome TEXT NOT NULL,
    codice_fiscale TEXT NOT NULL,
    UNIQUE (id_paese, partita_iva)
);
INSERT INTO "cedenti" VALUES(1,'IT','01234567897','Alfa Forniture S.r.l.','01234567897');
CREATE TABLE findings (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    rule TEXT NOT NULL,
    field TEXT NOT NULL,
    message TEXT NOT NULL
);
INSERT INTO "findings" VALUES(2,'document_total','DatiGeneraliDocumento/ImportoTotaleDocumento','taxable amounts plus VAT add up to 128.52, but ImportoTotaleDocumento is 130.00');
INSERT INTO "findings" VALUES(2,'payment_amount','DatiPagamento/DettaglioPagamento/ImportoPagamento','the payments add up to 128.52, but ImportoTotaleDocumento is 130.00');
CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    cedente_id INTEGER NOT NULL REFERENCES cedenti (id),
    tipo_documento TEXT NOT NULL,
    numero TEXT NOT NULL,
    data TEXT NOT NULL,
    divisa TEXT NOT NULL,
    importo_totale_cents INTEGER,
    cessionario_nome TEXT NOT NULL,
    cessionario_partita_iva TEXT NOT NULL,
    cessionario_codice_fiscale TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    position_in_file INTEGER NOT NULL,
    UNIQUE (source_sha256, position_in_file)
);
INSERT INTO "invoices" VALUES(1,1,'TD01','2026/123','2026-10-15','EUR',12852,'Giulia Bianchi','','BNCGLI85M41L219Q','in/IT01234567897_00001.xml','7aa719c2bd10fcbd758e4e850ed440a54223ec0a9ef07b32bde7188a84daa9e8',0);
INSERT INTO "invoices" VALUES(2,1,'TD01','2026/124','2026-10-15','EUR',13000,'Giulia Bianchi','','BNCGLI85M41L219Q','in/IT01234567897_00002.xml','a74215011a65961d9fca1afe0366c05f2c8ac76a8999024ba6e533acf8509159',0);
CREATE TABLE lines (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    numero_linea INTEGER NOT NULL,
    descrizione TEXT NOT NULL,
    quantita TEXT,
    unita_misura TEXT NOT NULL,
    prezzo_unitario TEXT NOT NULL,
    prezzo_totale TEXT NOT NULL,
    aliquota_iva TEXT NOT NULL,
    natura TEXT NOT NULL
);
INSERT INTO "lines" VALUES(1,1,'Carta per stampante, risma A4','20.00','','4.50','90.00','22.00','');
INSERT INTO "lines" VALUES(1,2,'Manuale di contabilità','1.00','','18.00','18.00','4.00','');
INSERT INTO "lines" VALUES(2,1,'Carta per stampante, risma A4','20.00','','4.50','90.00','22.00','');
INSERT INTO "lines" VALUES(2,2,'Manuale di contabilità','1.00','','18.00','18.00','4.00','');
CREATE TABLE payments (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    modalita TEXT NOT NULL,
    data_scadenza TEXT,
    importo_cents INTEGER,
    iban TEXT NOT NULL
);
INSERT INTO "payments" VALUES(1,'MP05','2026-11-15',6426,'IT60X0542811101000000123456');
INSERT INTO "payments" VALUES(1,'MP05','2026-12-15',6426,'IT60X0542811101000000123456');
INSERT INTO "payments" VALUES(2,'MP05','2026-11-15',6426,'IT60X0542811101000000123456');
INSERT INTO "payments" VALUES(2,'MP05','2026-12-15',6426,'IT60X0542811101000000123456');
CREATE TABLE supplier_categories (
    cedente_id INTEGER PRIMARY KEY REFERENCES cedenti (id),
    category TEXT NOT NULL
);
INSERT INTO "supplier_categories" VALUES(1,'office');
CREATE TABLE vat_summary (
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    aliquota_iva TEXT NOT NULL,
    imponibile_cents INTEGER NOT NULL,
    imposta_cents INTEGER NOT NULL,
    esigibilita_iva TEXT NOT NULL,
    natura TEXT NOT NULL
);
INSERT INTO "vat_summary" VALUES(1,'22.00',9000,1980,'I','');
INSERT INTO "vat_summary" VALUES(1,'4.00',1800,72,'I','');
INSERT INTO "vat_summary" VALUES(2,'22.00',9000,1980,'I','');
INSERT INTO "vat_summary" VALUES(2,'4.00',1800,72,'I','');
CREATE INDEX findings_by_invoice ON findings (invoice_id);
CREATE INDEX invoices_by_cedente ON invoices (cedente_id, importo_totale_cents);
COMMIT;
