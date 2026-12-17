from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import TipoMovimientoBancario


class BankTransactionBase(BaseModel):
    transaction_date: date
    amount: Decimal = Field(..., max_digits=12, decimal_places=2)
    description: str = Field(..., min_length=1)
    reference: str | None = Field(None, max_length=100)


class BankTransactionCreate(BankTransactionBase):
    company_id: UUID


class BankTransactionUpdate(BaseModel):
    transaction_date: date | None = None
    amount: Decimal | None = Field(None, max_digits=12, decimal_places=2)
    description: str | None = Field(None, min_length=1)
    reference: str | None = Field(None, max_length=100)
    is_reconciled: bool | None = None


class BankTransactionClassificationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    movement_kind: TipoMovimientoBancario
    exclude_from_reconciliation: bool | None = None
    related_caja_chica_id: UUID | None = None
    related_payment_source_id: UUID | None = None
    classification_notes: str | None = Field(default=None, max_length=1000)


class BankTransferLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counterparty_transaction_id: UUID
    notes: str | None = Field(default=None, max_length=1000)


class BankTransactionResponse(BankTransactionBase):
    id: UUID
    company_id: UUID
    is_reconciled: bool
    created_at: datetime
    movement_kind: str = "pendiente_clasificar"
    movement_kind_source: str = "manual"
    movement_kind_confidence: Decimal | None = None
    counterparty_bank_transaction_id: UUID | None = None
    related_caja_chica_id: UUID | None = None
    related_payment_source_id: UUID | None = None
    exclude_from_reconciliation: bool = False
    classification_notes: str | None = None
    classified_by: str | None = None
    classified_at: datetime | None = None
    cuenta_id: UUID | None = None
    cuenta_masked: str | None = None
    cuenta_ultimos4: str | None = None

    model_config = ConfigDict(from_attributes=True)