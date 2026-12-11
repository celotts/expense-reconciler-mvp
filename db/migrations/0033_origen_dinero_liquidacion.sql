-- 0033_origen_dinero_liquidacion.sql
-- Origen del dinero, liquidacion y prevencion de doble conteo (Micro-paso 3A).
--
-- Aditivo y compatible: no elimina ni renombra tablas/columnas existentes.
-- Introduce fuentes de pago y asignaciones ticket<->fuente para soportar pagos
-- parciales/multiples, con idempotencia y aislamiento por company_id.
--
-- Montos monetarios: NUMERIC(14,2). La cuantizacion ROUND_HALF_UP se aplica en
-- servicio (3B); aqui se fija la precision de almacenamiento.

-- ---------------------------------------------------------------------------
-- 1) CATALOGO DE FUENTES DE PAGO (por empresa)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS payment_sources (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    tipo VARCHAR(30) NOT NULL,
    nombre VARCHAR(120) NOT NULL,
    moneda CHAR(3) NOT NULL DEFAULT 'MXN',
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    bank_account_id UUID REFERENCES cuentas_bancarias(id) ON DELETE RESTRICT,
    caja_chica_id UUID REFERENCES cajas_chicas(id) ON DELETE RESTRICT,
    referencia_masked VARCHAR(40),
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT ck_payment_sources_tipo
        CHECK (tipo IN ('cuenta_bancaria', 'caja_chica', 'tarjeta_credito', 'tarjeta_debito', 'efectivo', 'otro')),
    CONSTRAINT ck_payment_sources_nombre_no_vacio
        CHECK (length(trim(nombre)) > 0),
    CONSTRAINT ck_payment_sources_moneda
        CHECK (length(moneda) = 3),
    CONSTRAINT ck_payment_sources_coherencia_tipo
        CHECK (
            (tipo = 'cuenta_bancaria' AND bank_account_id IS NOT NULL AND caja_chica_id IS NULL)
            OR (tipo = 'caja_chica' AND caja_chica_id IS NOT NULL AND bank_account_id IS NULL)
            OR (tipo IN ('tarjeta_credito', 'tarjeta_debito', 'efectivo', 'otro')
                AND bank_account_id IS NULL AND caja_chica_id IS NULL)
        )
);

CREATE INDEX IF NOT EXISTS ix_payment_sources_company_activo_tipo
    ON payment_sources (company_id, activo, tipo);
CREATE INDEX IF NOT EXISTS ix_payment_sources_company
    ON payment_sources (company_id);

-- Unicidad por referencia concreta cuando existe (evita duplicar la misma cuenta/caja como fuente).
CREATE UNIQUE INDEX IF NOT EXISTS ux_payment_sources_company_tipo_bank_account
    ON payment_sources (company_id, tipo, bank_account_id)
    WHERE bank_account_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_payment_sources_company_tipo_caja
    ON payment_sources (company_id, tipo, caja_chica_id)
    WHERE caja_chica_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 2) ASIGNACIONES / LIQUIDACIONES (puente ticket <-> fuente de pago)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ticket_payment_allocations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    ticket_id UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    payment_source_id UUID NOT NULL REFERENCES payment_sources(id) ON DELETE RESTRICT,
    bank_transaction_id UUID REFERENCES bank_transactions(id) ON DELETE RESTRICT,
    movimiento_caja_id UUID REFERENCES movimientos_caja(id) ON DELETE RESTRICT,
    allocated_amount NUMERIC(14, 2) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'MXN',
    allocation_date DATE NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'aplicado',
    notes TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reverted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    reverted_at TIMESTAMP WITH TIME ZONE,
    idempotency_key VARCHAR(120),
    source_hash VARCHAR(64),

    CONSTRAINT ck_ticket_payment_allocations_amount_positive
        CHECK (allocated_amount > 0),
    CONSTRAINT ck_ticket_payment_allocations_status
        CHECK (status IN ('aplicado', 'revertido')),
    CONSTRAINT ck_ticket_payment_allocations_currency
        CHECK (length(currency) = 3),
    CONSTRAINT ck_ticket_payment_allocations_origen_exclusivo
        CHECK (NOT (bank_transaction_id IS NOT NULL AND movimiento_caja_id IS NOT NULL)),
    CONSTRAINT ck_ticket_payment_allocations_reversion_coherente
        CHECK (
            (status = 'aplicado' AND reverted_at IS NULL AND reverted_by IS NULL)
            OR (status = 'revertido' AND reverted_at IS NOT NULL)
        )
);

CREATE INDEX IF NOT EXISTS ix_ticket_payment_allocations_company_ticket_status
    ON ticket_payment_allocations (company_id, ticket_id, status);
CREATE INDEX IF NOT EXISTS ix_ticket_payment_allocations_company_source_status
    ON ticket_payment_allocations (company_id, payment_source_id, status);
CREATE INDEX IF NOT EXISTS ix_ticket_payment_allocations_company_bank_tx
    ON ticket_payment_allocations (company_id, bank_transaction_id)
    WHERE bank_transaction_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_ticket_payment_allocations_company_mov_caja
    ON ticket_payment_allocations (company_id, movimiento_caja_id)
    WHERE movimiento_caja_id IS NOT NULL;

-- Idempotencia por clave explicita de request (misma empresa).
CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_payment_allocations_company_idempotency
    ON ticket_payment_allocations (company_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

-- Idempotencia por huella de negocio (solo asignaciones aplicadas).
CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_payment_allocations_company_source_hash
    ON ticket_payment_allocations (company_id, source_hash)
    WHERE source_hash IS NOT NULL AND status = 'aplicado';

-- Anti-duplicado exacto para asignaciones bancarias aplicadas.
CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_payment_allocations_bank_exact
    ON ticket_payment_allocations (company_id, ticket_id, bank_transaction_id, allocated_amount, allocation_date)
    WHERE bank_transaction_id IS NOT NULL AND status = 'aplicado';

-- ---------------------------------------------------------------------------
-- 3) TICKETS: estado de pago/liquidacion (aditivo, compatible)
-- ---------------------------------------------------------------------------
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS payment_status VARCHAR(20) NOT NULL DEFAULT 'pendiente_pago';
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS paid_amount NUMERIC(14, 2) NOT NULL DEFAULT 0.00;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS payment_currency CHAR(3) NOT NULL DEFAULT 'MXN';
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS last_payment_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_payment_status;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_payment_status
    CHECK (payment_status IN ('pendiente_pago', 'parcialmente_pagado', 'pagado'));

ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_paid_amount_no_negativo;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_paid_amount_no_negativo
    CHECK (paid_amount >= 0);

ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_paid_amount_consistente;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_paid_amount_consistente
    CHECK (
        (payment_status = 'pendiente_pago' AND paid_amount = 0)
        OR (payment_status = 'parcialmente_pagado' AND paid_amount > 0 AND paid_amount < total_amount)
        OR (payment_status = 'pagado' AND paid_amount >= total_amount AND total_amount >= 0)
    );

CREATE INDEX IF NOT EXISTS ix_tickets_company_payment_status
    ON tickets (company_id, payment_status);

-- Backfill compatible: tickets ya conciliados pasan a pagado. No toca extraction_status
-- ni estado_conciliacion. Solo filas que siguen en default pendiente_pago/0.00.
UPDATE tickets t
SET
    payment_status = 'pagado',
    paid_amount = COALESCE(t.total_amount, 0),
    last_payment_at = COALESCE(
        (
            SELECT MAX(r.matched_at)
            FROM reconciliations r
            WHERE r.ticket_id = t.id
              AND r.match_status IN ('PERFECT', 'MANUAL')
        ),
        t.reviewed_at,
        t.created_at
    )
WHERE (
        t.estado_conciliacion = 'CONCILIADO'
        OR EXISTS (
            SELECT 1
            FROM reconciliations r
            WHERE r.ticket_id = t.id
              AND r.match_status IN ('PERFECT', 'MANUAL')
        )
    )
  AND COALESCE(t.paid_amount, 0) = 0
  AND t.payment_status = 'pendiente_pago';

-- ---------------------------------------------------------------------------
-- 4) MOVIMIENTOS BANCARIOS: clasificacion para prevenir doble conteo (aditivo)
-- ---------------------------------------------------------------------------
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS movement_kind VARCHAR(30) NOT NULL DEFAULT 'pendiente_clasificar';
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS movement_kind_source VARCHAR(20) NOT NULL DEFAULT 'manual';
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS movement_kind_confidence NUMERIC(4, 3);
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS counterparty_bank_transaction_id UUID REFERENCES bank_transactions(id) ON DELETE SET NULL;
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS related_caja_chica_id UUID REFERENCES cajas_chicas(id) ON DELETE SET NULL;
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS related_payment_source_id UUID REFERENCES payment_sources(id) ON DELETE SET NULL;
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS exclude_from_reconciliation BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS classification_notes TEXT;
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS classified_by VARCHAR(255);
ALTER TABLE bank_transactions ADD COLUMN IF NOT EXISTS classified_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE bank_transactions DROP CONSTRAINT IF EXISTS ck_bank_transactions_movement_kind;
ALTER TABLE bank_transactions ADD CONSTRAINT ck_bank_transactions_movement_kind
    CHECK (movement_kind IN (
        'cargo_operativo',
        'abono_operativo',
        'transferencia_interna',
        'pago_tarjeta',
        'fondeo_caja_chica',
        'retiro_caja_chica',
        'comision_bancaria',
        'interes_bancario',
        'impuesto_bancario',
        'ajuste_bancario',
        'pendiente_clasificar'
    ));

ALTER TABLE bank_transactions DROP CONSTRAINT IF EXISTS ck_bank_transactions_movement_kind_source;
ALTER TABLE bank_transactions ADD CONSTRAINT ck_bank_transactions_movement_kind_source
    CHECK (movement_kind_source IN ('manual', 'regla', 'importacion', 'sistema'));

ALTER TABLE bank_transactions DROP CONSTRAINT IF EXISTS ck_bank_transactions_movement_kind_confidence;
ALTER TABLE bank_transactions ADD CONSTRAINT ck_bank_transactions_movement_kind_confidence
    CHECK (movement_kind_confidence IS NULL OR (movement_kind_confidence >= 0 AND movement_kind_confidence <= 1));

CREATE INDEX IF NOT EXISTS ix_bank_transactions_company_movement_kind
    ON bank_transactions (company_id, movement_kind);
CREATE INDEX IF NOT EXISTS ix_bank_transactions_company_exclude_reconciliation
    ON bank_transactions (company_id, exclude_from_reconciliation)
    WHERE exclude_from_reconciliation = TRUE;
CREATE INDEX IF NOT EXISTS ix_bank_transactions_counterparty
    ON bank_transactions (counterparty_bank_transaction_id)
    WHERE counterparty_bank_transaction_id IS NOT NULL;

INSERT INTO schema_migrations (nombre) VALUES
    ('0033_origen_dinero_liquidacion.sql')
ON CONFLICT (nombre) DO NOTHING;
