"""Schemas internos para liquidacion/asignacion de pagos (3B)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PaymentAllocationApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: UUID
    ticket_id: UUID
    payment_source_id: UUID
    bank_transaction_id: UUID | None = None
    movimiento_caja_id: UUID | None = None
    allocated_amount: Decimal = Field(..., gt=Decimal("0"), max_digits=14, decimal_places=2)
    currency: str = Field(default="MXN", min_length=3, max_length=3)
    allocation_date: date
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=120)


class PaymentAllocationRevertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: UUID
    allocation_id: UUID
    reason: str | None = Field(default=None, max_length=1000)


class PaymentAllocationResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    allocation_id: UUID
    ticket_id: UUID
    payment_source_id: UUID
    status: str
    allocated_amount: Decimal
    ticket_paid_amount: Decimal
    ticket_payment_status: str
    idempotent: bool = False
