"""Fuente de pago por empresa (origen del dinero).

Catalogo reusable para liquidar tickets. No reemplaza cuentas bancarias ni caja
chica: las referencia cuando aplica. El aislamiento es por company_id.
"""

import uuid

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, String, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.enums import TipoFuentePago
from app.core.time import utcnow


class PaymentSourceModel(Base):
    __tablename__ = "payment_sources"
    __table_args__ = (
        CheckConstraint(
            "tipo IN ('cuenta_bancaria','caja_chica','tarjeta_credito','tarjeta_debito','efectivo','otro')",
            name="ck_payment_sources_tipo",
        ),
        CheckConstraint("length(trim(nombre)) > 0", name="ck_payment_sources_nombre_no_vacio"),
        CheckConstraint("length(moneda) = 3", name="ck_payment_sources_moneda"),
        CheckConstraint(
            "(tipo = 'cuenta_bancaria' AND bank_account_id IS NOT NULL AND caja_chica_id IS NULL) "
            "OR (tipo = 'caja_chica' AND caja_chica_id IS NOT NULL AND bank_account_id IS NULL) "
            "OR (tipo IN ('tarjeta_credito','tarjeta_debito','efectivo','otro') "
            "AND bank_account_id IS NULL AND caja_chica_id IS NULL)",
            name="ck_payment_sources_coherencia_tipo",
        ),
        Index("ix_payment_sources_company_activo_tipo", "company_id", "activo", "tipo"),
        Index("ix_payment_sources_company", "company_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    tipo = Column(String(30), nullable=False, default=TipoFuentePago.OTRO.value)
    nombre = Column(String(120), nullable=False)
    moneda = Column(String(3), nullable=False, default="MXN")
    activo = Column(Boolean, nullable=False, default=True)
    bank_account_id = Column(UUID(as_uuid=True), ForeignKey("cuentas_bancarias.id", ondelete="RESTRICT"), nullable=True)
    caja_chica_id = Column(UUID(as_uuid=True), ForeignKey("cajas_chicas.id", ondelete="RESTRICT"), nullable=True)
    referencia_masked = Column(String(40), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False, default=utcnow)

    company = relationship("CompanyModel")
    bank_account = relationship("CuentaBancariaModel")
    caja_chica = relationship("CajaChicaModel")
    creador = relationship("UserModel", foreign_keys=[created_by])
    allocations = relationship("TicketPaymentAllocationModel", back_populates="payment_source")
