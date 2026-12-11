"""Schemas de API para fuentes de pago (origen del dinero).

No exponen numeros de cuenta/CLABE completos: solo referencia enmascarada.
`company_id` no se acepta en create/update; sale de la empresa activa.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.enums import TipoFuentePago


class PaymentSourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo: TipoFuentePago
    nombre: str = Field(..., min_length=1, max_length=120)
    moneda: str = Field(default="MXN", min_length=3, max_length=3)
    bank_account_id: UUID | None = None
    caja_chica_id: UUID | None = None
    referencia_masked: str | None = Field(default=None, max_length=40)

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre no puede estar vacio")
        return value

    @field_validator("moneda")
    @classmethod
    def _moneda(cls, value: str) -> str:
        value = value.strip().upper()
        if len(value) != 3:
            raise ValueError("La moneda debe ser de 3 letras")
        return value

    @field_validator("referencia_masked")
    @classmethod
    def _ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def _coherencia_tipo(self) -> "PaymentSourceCreate":
        if self.tipo is TipoFuentePago.CUENTA_BANCARIA:
            if self.bank_account_id is None or self.caja_chica_id is not None:
                raise ValueError("Una fuente de cuenta bancaria requiere bank_account_id y no caja_chica_id")
        elif self.tipo is TipoFuentePago.CAJA_CHICA:
            if self.caja_chica_id is None or self.bank_account_id is not None:
                raise ValueError("Una fuente de caja chica requiere caja_chica_id y no bank_account_id")
        else:
            if self.bank_account_id is not None or self.caja_chica_id is not None:
                raise ValueError("Este tipo de fuente no debe llevar cuenta bancaria ni caja chica")
        return self


class PaymentSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str | None = Field(default=None, min_length=1, max_length=120)
    moneda: str | None = Field(default=None, min_length=3, max_length=3)
    referencia_masked: str | None = Field(default=None, max_length=40)
    activa: bool | None = None

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("El nombre no puede estar vacio")
        return value

    @field_validator("moneda")
    @classmethod
    def _moneda(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().upper()
        if len(value) != 3:
            raise ValueError("La moneda debe ser de 3 letras")
        return value

    @field_validator("referencia_masked")
    @classmethod
    def _ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class PaymentSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    tipo: TipoFuentePago
    nombre: str
    moneda: str
    activo: bool
    bank_account_id: UUID | None = None
    caja_chica_id: UUID | None = None
    referencia_masked: str | None = None
    cuenta_bancaria_masked: str | None = None
    cuenta_bancaria_ultimos4: str | None = None
    caja_chica_nombre: str | None = None
    created_by: UUID | None = None
    created_at: datetime
    updated_at: datetime
