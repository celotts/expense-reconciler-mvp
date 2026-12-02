-- Datos fiscales del CFDI 4.0 y estado de deducibilidad (paso 4).
--
-- El XML de una factura no es una lectura probabilistica: sus montos y su
-- folio fiscal estan declarados en atributos con nombre. Guardarlos permite
-- tres cosas que antes no se podian responder:
--
--   1. Pedir las facturas que faltan antes de que cierre el ejercicio.
--   2. Decidir la deducibilidad con datos del documento, no con una inferencia.
--   3. Cruzar el emisor contra la lista 69-B del SAT.
--
-- `estado_deducibilidad` nace en `PENDIENTE_FACTURA` para las filas existentes
-- a proposito: no tienen CFDI, y "pendiente" es la respuesta honesta. Marcarlas
-- `NO_DEDUCIBLE` cerraria una puerta que sigue abierta (la factura puede
-- llegar), y el reporte de pendientes es justamente para pedirla.

ALTER TABLE tickets ADD COLUMN IF NOT EXISTS uuid_fiscal VARCHAR(64);
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS uso_cfdi VARCHAR(10);
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS metodo_pago_sat VARCHAR(10);
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS forma_pago_sat VARCHAR(10);

ALTER TABLE tickets
    ADD COLUMN IF NOT EXISTS estado_deducibilidad VARCHAR(30) NOT NULL
    DEFAULT 'PENDIENTE_FACTURA';

-- El CHECK va en la base y no solo en el enum: un UPDATE a mano con una cadena
-- inventada dejaria la fila fuera del reporte de pendientes sin levantar un
-- error, que es la forma de fallo que este proyecto evita.
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_estado_deducibilidad;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_estado_deducibilidad
    CHECK (estado_deducibilidad IN
           ('DEDUCIBLE', 'NO_DEDUCIBLE', 'PENDIENTE_FACTURA'));

-- Indice para el reporte de pendientes de facturar: filtra por empresa, estado
-- y un rango de fechas. Parcial porque el reporte solo mira las pendientes.
CREATE INDEX IF NOT EXISTS ix_tickets_pendientes_factura
    ON tickets (company_id, expense_date)
    WHERE estado_deducibilidad = 'PENDIENTE_FACTURA';

-- El folio fiscal no es unico por empresa: un mismo CFDI puede corregirse con
-- una nota de credito y el XML original seguir en la base. El indice es para
-- buscar el comprobante por su UUID, que es como lo pide el SAT.
CREATE INDEX IF NOT EXISTS ix_tickets_uuid_fiscal
    ON tickets (uuid_fiscal)
    WHERE uuid_fiscal IS NOT NULL;

INSERT INTO schema_migrations (nombre) VALUES
    ('0032_cfdi_y_deducibilidad.sql')
ON CONFLICT (nombre) DO NOTHING;
