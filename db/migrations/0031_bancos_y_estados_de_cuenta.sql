-- Bancos registrados y cuentas de la empresa.
--
-- La premisa de la lectura de estados: un documento solo se lee si el banco que
-- dice ser esta registrado y si la cuenta que nombra pertenece a la empresa
-- activa. Sin este catalogo no hay forma de responder "banco no registrado":
-- `bank_transactions` guarda movimientos, no instituciones.
--
-- El banco es GLOBAL (las mismas instituciones para todas las empresas) y la
-- cuenta es POR EMPRESA. Dos empresas pueden tener cuentas del mismo banco sin
-- compartir saldo ni movimientos.

CREATE TABLE IF NOT EXISTS bancos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    nombre VARCHAR(120) NOT NULL,
    -- Nombres con los que el banco puede aparecer en un estado de cuenta. Se
    -- normalizan antes de comparar (mayusculas, sin acentos ni puntuacion).
    alias VARCHAR(500) NOT NULL DEFAULT '',
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ux_bancos_nombre UNIQUE (nombre)
);

CREATE TABLE IF NOT EXISTS cuentas_bancarias (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    banco_id UUID NOT NULL REFERENCES bancos(id) ON DELETE RESTRICT,
    alias VARCHAR(80) NOT NULL,
    numero_cuenta VARCHAR(40) NOT NULL,
    clabe VARCHAR(18),
    -- Se guarda para buscar por los cuatro digitos que imprimen la mayoria de
    -- los estados. Se calcula en el servicio; la base comprueba la forma.
    ultimos4 VARCHAR(4) NOT NULL,
    activa BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_cuentas_ultimos4 CHECK (ultimos4 ~ '^[0-9]{4}$'),
    CONSTRAINT ux_cuentas_empresa_banco_numero UNIQUE (company_id, banco_id, numero_cuenta)
);

CREATE INDEX IF NOT EXISTS ix_cuentas_empresa_activa
    ON cuentas_bancarias(company_id, activa);

-- Trazabilidad de lo que leyó el estado de cuenta. `fuente` responde quien leyó
-- (no es lo mismo que el formato del archivo); `confianza` solo existe para una
-- lectura por OCR y `huella` impide que el mismo estado se guarde dos veces.
ALTER TABLE bank_transactions
    ADD COLUMN IF NOT EXISTS cuenta_id UUID REFERENCES cuentas_bancarias(id) ON DELETE SET NULL;

ALTER TABLE bank_transactions
    ADD COLUMN IF NOT EXISTS fuente VARCHAR(20) NOT NULL DEFAULT 'manual';

ALTER TABLE bank_transactions
    ADD COLUMN IF NOT EXISTS confianza NUMERIC(5, 4);

ALTER TABLE bank_transactions
    ADD COLUMN IF NOT EXISTS huella VARCHAR(64);

ALTER TABLE bank_transactions
    ADD COLUMN IF NOT EXISTS revisada_por VARCHAR(255);

-- Los bytes del estado que origino la fila. No es el hash del movimiento: dos
-- filas distintas salen del mismo documento y comparten este valor.
ALTER TABLE bank_transactions
    ADD COLUMN IF NOT EXISTS documento_sha256 VARCHAR(64);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_bank_tx_fuente_valida'
    ) THEN
        ALTER TABLE bank_transactions
            ADD CONSTRAINT ck_bank_tx_fuente_valida
            CHECK (fuente IN ('manual', 'csv', 'pdf_texto', 'ocr'));
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_tx_empresa_huella
    ON bank_transactions(company_id, huella)
    WHERE huella IS NOT NULL;

INSERT INTO schema_migrations (nombre) VALUES
    ('0031_bancos_y_estados_de_cuenta.sql')
ON CONFLICT (nombre) DO NOTHING;
