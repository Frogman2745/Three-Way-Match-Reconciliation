-- =====================================================================
-- Three-Way Match Reconciliation & Exception Analytics
-- Schema v0.2 (APPROVED; v0.2 adds po_lines.fixed_price and invoice_lines.bol_number_ref)
--
-- Fictional agency, suppliers, bases, aircraft and people. No real records.
-- Target engine: SQLite 3.39+ (written to stay close to ANSI SQL).
-- See docs/02_data_model.md for the data dictionary and dialect notes.
--
-- Design rule used throughout:
--   Records the AGENCY creates (POs, receipts, adjustments) link with real
--   foreign keys. Documents a VENDOR or an outside system sends us
--   (manifests, invoice PO references, aircraft tail numbers on load logs)
--   carry TEXT references that must be matched - exactly as in real AP work.
--   That is where most of the mess lives.
-- =====================================================================

PRAGMA foreign_keys = ON;   -- SQLite only; FKs are OFF by default per connection.

-- ---------------------------------------------------------------------
-- REFERENCE / MASTER DATA
-- ---------------------------------------------------------------------

CREATE TABLE bases (
    base_id             INTEGER      PRIMARY KEY,
    base_code           VARCHAR(10)  NOT NULL UNIQUE,
    base_name           VARCHAR(100) NOT NULL,
    region              VARCHAR(20)  NOT NULL,
    conc_capacity_gal   NUMERIC(12,2) NOT NULL,   -- concentrate storage capacity
    is_active           INTEGER      NOT NULL DEFAULT 1   -- 0/1 boolean
);

CREATE TABLE products (
    product_id              INTEGER      PRIMARY KEY,
    product_code            VARCHAR(20)  NOT NULL UNIQUE,
    product_name            VARCHAR(100) NOT NULL,
    lb_per_gal              NUMERIC(8,4) NOT NULL,  -- concentrate density (FICTIONAL)
    water_gal_per_conc_gal  NUMERIC(8,4) NOT NULL,  -- mix ratio (FICTIONAL)
    -- mixed gallons = concentrate gallons * (1 + water_gal_per_conc_gal)
    is_active               INTEGER      NOT NULL DEFAULT 1
);

CREATE TABLE suppliers (
    supplier_id         INTEGER      PRIMARY KEY,
    supplier_code       VARCHAR(10)  NOT NULL UNIQUE,
    supplier_name       VARCHAR(100) NOT NULL,
    payment_terms_days  INTEGER      NOT NULL,      -- e.g. 30 = net 30
    is_active           INTEGER      NOT NULL DEFAULT 1
);

-- Effective-dated contract prices. A price CHANGE mid-period is legitimate
-- and is one of the false-positive traps.
CREATE TABLE contract_prices (
    contract_price_id   INTEGER      PRIMARY KEY,
    supplier_id         INTEGER      NOT NULL REFERENCES suppliers(supplier_id),
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    contract_number     VARCHAR(20)  NOT NULL,
    price_uom           VARCHAR(5)   NOT NULL,      -- 'GAL' or 'LB' (concentrate)
    unit_price          NUMERIC(12,4) NOT NULL,
    effective_from      DATE         NOT NULL,      -- inclusive
    effective_to        DATE,                       -- inclusive; NULL = open-ended
    UNIQUE (supplier_id, product_id, effective_from)
);

CREATE TABLE personnel (
    person_id       INTEGER      PRIMARY KEY,
    employee_code   VARCHAR(10)  NOT NULL UNIQUE,
    full_name       VARCHAR(100) NOT NULL,          -- generated fictional names
    role_code       VARCHAR(20)  NOT NULL,          -- BASE_MGR, RECEIVER, LOADER, BUYER, AP_CLERK, AP_APPROVER
    home_base_id    INTEGER      REFERENCES bases(base_id),  -- NULL = headquarters staff
    active_from     DATE         NOT NULL,
    active_to       DATE                            -- NULL = still active
);

CREATE TABLE aircraft (
    aircraft_id         INTEGER      PRIMARY KEY,
    tail_number         VARCHAR(10)  NOT NULL UNIQUE,   -- fictional format, e.g. 'XT-104'
    aircraft_type       VARCHAR(30)  NOT NULL,          -- e.g. 'SEAT', 'LAT', 'VLAT'
    max_load_mixed_gal  NUMERIC(10,2) NOT NULL,
    status_code         VARCHAR(20)  NOT NULL,          -- see status_codes ('AIRCRAFT')
    status_updated_at   TIMESTAMP    NOT NULL
);

-- Valid status codes per entity. Status columns elsewhere deliberately have
-- NO CHECK constraint: imported data contains 'Paid', 'PD', etc. The audit
-- finds them with an anti-join against this table.
CREATE TABLE status_codes (
    entity_name     VARCHAR(20)  NOT NULL,   -- 'PO','SHIPMENT','RECEIPT','LOAD','INVOICE','AIRCRAFT','EXCEPTION'
    status_code     VARCHAR(20)  NOT NULL,
    description     VARCHAR(200) NOT NULL,
    is_terminal     INTEGER      NOT NULL,   -- 1 = no further change expected
    PRIMARY KEY (entity_name, status_code)
);

-- ---------------------------------------------------------------------
-- PROCURE: purchase orders
-- ---------------------------------------------------------------------

CREATE TABLE purchase_orders (
    po_id           INTEGER      PRIMARY KEY,
    po_number       VARCHAR(20)  NOT NULL UNIQUE,   -- 'PO-2025-00417'
    supplier_id     INTEGER      NOT NULL REFERENCES suppliers(supplier_id),
    ship_to_base_id INTEGER      NOT NULL REFERENCES bases(base_id),
    order_date      DATE         NOT NULL,
    status_code     VARCHAR(20)  NOT NULL,          -- OPEN / CLOSED / CANCELLED
    created_by      INTEGER      NOT NULL REFERENCES personnel(person_id)
);

CREATE TABLE po_lines (
    po_line_id          INTEGER      PRIMARY KEY,
    po_id               INTEGER      NOT NULL REFERENCES purchase_orders(po_id),
    line_no             INTEGER      NOT NULL,
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    qty_ordered         NUMERIC(12,2) NOT NULL,
    uom                 VARCHAR(5)   NOT NULL,      -- 'GAL' or 'LB' (concentrate)
    unit_price          NUMERIC(12,4) NOT NULL,
    receipt_complete    INTEGER      NOT NULL DEFAULT 0,  -- 1 = receiving closed (the Q1 decisive field)
    fixed_price         INTEGER      NOT NULL DEFAULT 0,  -- 1 = negotiated fixed price; overrides the contract schedule
    UNIQUE (po_id, line_no)
);

-- ---------------------------------------------------------------------
-- DELIVER: shipments, manifests, receipts
-- One bulk tanker truck carries ONE product, so a shipment is single-product.
-- ---------------------------------------------------------------------

-- Advance ship notice / dispatch record: "a truck is coming".
CREATE TABLE shipments (
    shipment_id         INTEGER      PRIMARY KEY,
    supplier_id         INTEGER      NOT NULL REFERENCES suppliers(supplier_id),
    dest_base_id        INTEGER      NOT NULL REFERENCES bases(base_id),
    bol_number          VARCHAR(30)  NOT NULL,      -- bill of lading number
    carrier_name        VARCHAR(100) NOT NULL,
    ship_date           DATE         NOT NULL,
    expected_arrival    DATE         NOT NULL,
    status_code         VARCHAR(20)  NOT NULL       -- IN_TRANSIT / DELIVERED / CANCELLED
);

-- The vendor's paper manifest for a shipment. Can be MISSING (no row) or
-- TRUNCATED (NULL fields, cut-off po_number_ref). po_number_ref is TEXT on
-- purpose: it is whatever the vendor typed.
CREATE TABLE manifests (
    manifest_id         INTEGER      PRIMARY KEY,
    shipment_id         INTEGER      NOT NULL UNIQUE REFERENCES shipments(shipment_id),
    manifest_number     VARCHAR(30)  NOT NULL,
    po_number_ref       VARCHAR(30),                -- vendor-typed PO reference
    product_code_ref    VARCHAR(20),                -- vendor-typed product code
    declared_qty        NUMERIC(12,2),
    declared_uom        VARCHAR(5),
    seal_number         VARCHAR(20),
    issued_date         DATE
);

-- What the base physically accepted. Agency-created, so it has real FKs -
-- but po_line_id is NULLABLE because "received without a PO" happens.
CREATE TABLE receipts (
    receipt_id          INTEGER      PRIMARY KEY,
    receipt_number      VARCHAR(20)  NOT NULL UNIQUE,
    base_id             INTEGER      NOT NULL REFERENCES bases(base_id),
    shipment_id         INTEGER      REFERENCES shipments(shipment_id),   -- NULL = no ASN
    po_line_id          INTEGER      REFERENCES po_lines(po_line_id),     -- NULL = no PO
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    received_at         TIMESTAMP    NOT NULL,      -- when the truck was unloaded
    posted_at           TIMESTAMP    NOT NULL,      -- when it was keyed into the system
    qty_received        NUMERIC(12,2) NOT NULL,
    uom                 VARCHAR(5)   NOT NULL,      -- 'GAL' or 'LB'
    received_by         INTEGER      NOT NULL REFERENCES personnel(person_id),
    status_code         VARCHAR(20)  NOT NULL       -- POSTED / REVERSED
);

-- ---------------------------------------------------------------------
-- CONSUME: loading, adjustments, physical counts
-- Inventory is POOLED per base + product. Loads do not point at a specific
-- receipt; the date-order test is a running balance, not a row match.
-- ---------------------------------------------------------------------

-- Imported from the base loading log. aircraft_tail is TEXT (no FK) because
-- the log is typed by hand at the pit; unmatched tails are orphan candidates.
CREATE TABLE loading_records (
    load_id             INTEGER      PRIMARY KEY,
    load_ticket_number  VARCHAR(20)  NOT NULL,      -- not UNIQUE: duplicates are possible in the raw log
    base_id             INTEGER      NOT NULL REFERENCES bases(base_id),
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    aircraft_tail       VARCHAR(10)  NOT NULL,
    incident_ref        VARCHAR(20),                -- fictional incident number
    loaded_at           TIMESTAMP    NOT NULL,
    mixed_gal_loaded    NUMERIC(10,2) NOT NULL,     -- MIXED gallons, not concentrate
    loaded_by           INTEGER      REFERENCES personnel(person_id),
    status_code         VARCHAR(20)  NOT NULL       -- COMPLETED / CANCELLED
);

-- Documented losses and corrections, in CONCENTRATE gallons (signed:
-- negative = removed from stock). The "documented losses" term of the
-- roll-forward.
CREATE TABLE inventory_adjustments (
    adjustment_id       INTEGER      PRIMARY KEY,
    base_id             INTEGER      NOT NULL REFERENCES bases(base_id),
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    adjusted_at         TIMESTAMP    NOT NULL,
    qty_conc_gal        NUMERIC(12,2) NOT NULL,
    reason_code         VARCHAR(20)  NOT NULL,      -- SPILL, TANK_CLEANOUT, CALIBRATION, TRANSFER_OUT, TRANSFER_IN
    approved_by         INTEGER      REFERENCES personnel(person_id),
    note                VARCHAR(200)
);

-- Physical tank readings (month-end). The "actual" side of the roll-forward.
CREATE TABLE inventory_counts (
    count_id            INTEGER      PRIMARY KEY,
    base_id             INTEGER      NOT NULL REFERENCES bases(base_id),
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    counted_at          TIMESTAMP    NOT NULL,
    qty_conc_gal        NUMERIC(12,2) NOT NULL,
    counted_by          INTEGER      NOT NULL REFERENCES personnel(person_id),
    UNIQUE (base_id, product_id, counted_at)
);

-- ---------------------------------------------------------------------
-- PAY: invoices, invoice lines, payments
-- ---------------------------------------------------------------------

CREATE TABLE invoices (
    invoice_id              INTEGER      PRIMARY KEY,
    supplier_id             INTEGER      NOT NULL REFERENCES suppliers(supplier_id),
    vendor_invoice_number   VARCHAR(30)  NOT NULL,  -- NOT unique: duplicates are an injected error
    invoice_type            VARCHAR(12)  NOT NULL,  -- 'INVOICE' or 'CREDIT_MEMO' (credit memo = trap)
    po_number_ref           VARCHAR(30),            -- vendor-typed, TEXT, may not resolve
    invoice_date            DATE         NOT NULL,
    ap_received_date        DATE         NOT NULL,
    header_total            NUMERIC(12,2) NOT NULL, -- vendor's stated total
    status_code             VARCHAR(20)  NOT NULL,  -- RECEIVED / APPROVED / ON_HOLD / PAID / VOID
    entered_by              INTEGER      NOT NULL REFERENCES personnel(person_id),
    approved_by             INTEGER      REFERENCES personnel(person_id)
);

CREATE TABLE invoice_lines (
    invoice_line_id     INTEGER      PRIMARY KEY,
    invoice_id          INTEGER      NOT NULL REFERENCES invoices(invoice_id),
    line_no             INTEGER      NOT NULL,
    product_id          INTEGER      NOT NULL REFERENCES products(product_id),
    qty_billed          NUMERIC(12,2) NOT NULL,     -- negative on credit memos
    uom                 VARCHAR(5)   NOT NULL,
    unit_price          NUMERIC(12,4) NOT NULL,
    line_amount         NUMERIC(12,2) NOT NULL,
    bol_number_ref      VARCHAR(30),                -- vendor-quoted bill of lading (TXT-REF to shipments.bol_number)
    UNIQUE (invoice_id, line_no)
);

CREATE TABLE payments (
    payment_id          INTEGER      PRIMARY KEY,
    invoice_id          INTEGER      NOT NULL REFERENCES invoices(invoice_id),
    payment_date        DATE         NOT NULL,
    amount_paid         NUMERIC(12,2) NOT NULL,
    payment_method      VARCHAR(10)  NOT NULL,      -- EFT / CHECK / CREDIT (credit memo applied; amount negative)
    payment_reference   VARCHAR(30)  NOT NULL
);

-- ---------------------------------------------------------------------
-- AUDIT OUTPUT: populated by YOUR audit queries, never by the generator.
-- ---------------------------------------------------------------------

CREATE TABLE exception_rules (
    rule_code           VARCHAR(30)  PRIMARY KEY,   -- e.g. 'INV_QTY_GT_RECEIVED'
    rule_name           VARCHAR(100) NOT NULL,
    default_severity    INTEGER      NOT NULL,      -- 1 = critical ... 4 = informational
    description         VARCHAR(500) NOT NULL
);

-- Polymorphic reference (entity_type + entity_id) cannot carry a FK.
-- Accepted trade-off: one exceptions table for every rule beats 12 tables.
CREATE TABLE exceptions (
    exception_id        INTEGER      PRIMARY KEY,
    rule_code           VARCHAR(30)  NOT NULL REFERENCES exception_rules(rule_code),
    entity_type         VARCHAR(20)  NOT NULL,      -- 'INVOICE','RECEIPT','LOAD','SHIPMENT','PO_LINE',...
    entity_id           INTEGER      NOT NULL,      -- PK value in that entity's table
    base_id             INTEGER      REFERENCES bases(base_id),
    supplier_id         INTEGER      REFERENCES suppliers(supplier_id),
    detected_at         TIMESTAMP    NOT NULL,
    severity            INTEGER      NOT NULL,
    dollar_exposure     NUMERIC(12,2),              -- NULL when not monetary
    detail              VARCHAR(500),
    status_code         VARCHAR(20)  NOT NULL,      -- OPEN / IN_REVIEW / RESOLVED / FALSE_POSITIVE
    assigned_to         INTEGER      REFERENCES personnel(person_id),
    resolved_at         TIMESTAMP,
    resolution_note     VARCHAR(500),
    UNIQUE (rule_code, entity_type, entity_id)
);

-- ---------------------------------------------------------------------
-- INDEXES on the join paths the audit will use
-- ---------------------------------------------------------------------
CREATE INDEX ix_po_lines_po            ON po_lines (po_id);
CREATE INDEX ix_receipts_po_line       ON receipts (po_line_id);
CREATE INDEX ix_receipts_base_prod     ON receipts (base_id, product_id, received_at);
CREATE INDEX ix_loads_base_prod        ON loading_records (base_id, product_id, loaded_at);
CREATE INDEX ix_invoices_supplier_num  ON invoices (supplier_id, vendor_invoice_number);
CREATE INDEX ix_invoices_po_ref        ON invoices (po_number_ref);
CREATE INDEX ix_invoice_lines_invoice  ON invoice_lines (invoice_id);
CREATE INDEX ix_payments_invoice       ON payments (invoice_id);
CREATE INDEX ix_adjustments_base_prod  ON inventory_adjustments (base_id, product_id, adjusted_at);
