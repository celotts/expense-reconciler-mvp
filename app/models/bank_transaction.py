import uuid

from sqlalchemy import (
    TIMESTAMP,
    Boolean,
    Column,
    Date,
    ForeignKey,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.time import utcnow


class BankTransactionModel(Base):
    __tablename__ = "bank_transactions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    transaction_date = Column(Date, nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    description = Column(Text, nullable=False)
    reference = Column(String(100), nullable=True)
    is_reconciled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at = Column(TIMESTAMP(timezone=True), default=utcnow)

    # Procedencia del movimiento. `csv` es la puerta antigua, que no guardaba
    # fuente; `pdf_texto` y `ocr` salen del lector de estados de cuenta.
    fuente = Column(String(20), nullable=False, default="manual")
    cuenta_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cuentas_bancarias.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Confianza del lector. Null cuando nadie leyó el dato (manual/CSV) o cuando
    # una persona lo corrigio: un numero corregido no tiene confianza de maquina.
    confianza = Column(Numeric(5, 4), nullable=True)
    # Huella (empresa, fecha, importe, concepto). Evita guardar dos veces el
    # mismo estado; el indice parcial vive en init.sql y en la migracion 0031.
    huella = Column(String(64), nullable=True, index=True)
    revisada_por = Column(String(255), nullable=True)
    # Hash de los bytes del estado que produjo el movimiento. Sin el, una fila
    # podria decir "pdf_texto" sin que hubiera documento que la sostenga.
    documento_sha256 = Column(String(64), nullable=True)

    # --- Clasificacion para conciliacion y prevencion de doble conteo (0033) ---
    # `pendiente_clasificar` mantiene compatibilidad: el motor actual puede seguir
    # considerando cargos no reconciliados mientras 3B introduce reglas estrictas.
    movement_kind = Column(String(30), nullable=False, default="pendiente_clasificar")
    movement_kind_source = Column(String(20), nullable=False, default="manual")
    movement_kind_confidence = Column(Numeric(4, 3), nullable=True)
    counterparty_bank_transaction_id = Column(
        UUID(as_uuid=True),
        ForeignKey("bank_transactions.id", ondelete="SET NULL"),
        nullable=True,
    )
    related_caja_chica_id = Column(
        UUID(as_uuid=True),
        ForeignKey("cajas_chicas.id", ondelete="SET NULL"),
        nullable=True,
    )
    related_payment_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("payment_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    exclude_from_reconciliation = Column(Boolean, nullable=False, default=False)
    classification_notes = Column(Text, nullable=True)
    classified_by = Column(String(255), nullable=True)
    classified_at = Column(TIMESTAMP(timezone=True), nullable=True)

    cuenta = relationship("CuentaBancariaModel", backref="movimientos")

    # `passive_deletes=True`: la FK es `ON DELETE CASCADE` en la base, y sin
    # este `True` el ORM manda `UPDATE bank_transactions SET company_id=NULL`
    # antes del DELETE. Ver el mismo argumento en `app/models/ticket.py`.
    company = relationship(
        "CompanyModel", backref="bank_transactions", passive_deletes=True
    )
    reconciliations = relationship("ReconciliationModel", back_populates="bank_transaction")