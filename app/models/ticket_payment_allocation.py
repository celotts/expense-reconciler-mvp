"""Asignacion de pago (liquidacion) de un ticket contra una fuente de pago.

Puente N:1:N que soporta pagos parciales/multiples. El monto aplicado es
Decimal(14,2) y la idempotencia se protege por (company_id, idempotency_key) y
por huella de negocio (company_id, source_hash) para asignaciones aplicadas.
"""

import uuid

from sqlalchemy import CheckConstraint, Column, Date, ForeignKey, Index, Numeric, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.enums import EstadoAsignacionPago
from app.core.time import utcnow


class TicketPaymentAllocationModel(Base):
    __tablename__ = "ticket_payment_allocations"
    __table_args__ = (
        CheckConstraint("allocated_amount > 0", name="ck_ticket_payment_allocations_amount_positive"),
        CheckConstraint("status IN ('aplicado', 'revertido')", name="ck_ticket_payment_allocations_status"),
        CheckConstraint("length(currency) = 3", name="ck_ticket_payment_allocations_currency"),
        CheckConstraint(
            "NOT (bank_transaction_id IS NOT NULL AND movimiento_caja_id IS NOT NULL)",
            name="ck_ticket_payment_allocations_origen_exclusivo",
        ),
        CheckConstraint(
            "(status = 'aplicado' AND reverted_at IS NULL AND reverted_by IS NULL) "
            "OR (status = 'revertido' AND reverted_at IS NOT NULL)",
            name="ck_ticket_payment_allocations_reversion_coherente",
        ),
        Index("ix_ticket_payment_allocations_company_ticket_status", "company_id", "ticket_id", "status"),
        Index("ix_ticket_payment_allocations_company_source_status", "company_id", "payment_source_id", "status"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    payment_source_id = Column(UUID(as_uuid=True), ForeignKey("payment_sources.id", ondelete="RESTRICT"), nullable=False)
    bank_transaction_id = Column(UUID(as_uuid=True), ForeignKey("bank_transactions.id", ondelete="RESTRICT"), nullable=True)
    movimiento_caja_id = Column(UUID(as_uuid=True), ForeignKey("movimientos_caja.id", ondelete="RESTRICT"), nullable=True)
    allocated_amount = Column(Numeric(14, 2), nullable=False)
    currency = Column(String(3), nullable=False, default="MXN")
    allocation_date = Column(Date, nullable=False)
    status = Column(String(20), nullable=False, default=EstadoAsignacionPago.APLICADO.value)
    notes = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=utcnow)
    reverted_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reverted_at = Column(TIMESTAMP(timezone=True), nullable=True)
    idempotency_key = Column(String(120), nullable=True)
    source_hash = Column(String(64), nullable=True)

    company = relationship("CompanyModel")
    ticket = relationship("TicketModel", back_populates="payment_allocations")
    payment_source = relationship("PaymentSourceModel", back_populates="allocations")
    bank_transaction = relationship("BankTransactionModel")
    movimiento_caja = relationship("MovimientoCajaModel")
    creador = relationship("UserModel", foreign_keys=[created_by])
    reversor = relationship("UserModel", foreign_keys=[reverted_by])
