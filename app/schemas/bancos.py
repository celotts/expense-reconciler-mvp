from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class BancoBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str = Field(..., min_length=1, max_length=120)
    alias: str = Field("", max_length=500)


class BancoCreate(BancoBase):
    pass


class BancoUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str | None = Field(None, min_length=1, max_length=120)
    alias: str | None = Field(None, max_length=500)
    activo: bool | None = None


class BancoResponse(BancoBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    activo: bool
    created_at: datetime


class CuentaBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    banco_id: UUID
    alias: str = Field(..., min_length=1, max_length=80)
    numero_cuenta: str = Field(..., min_length=4, max_length=40)
    clabe: str | None = Field(None, max_length=18)


class CuentaCreate(CuentaBase):
    pass


class CuentaUpdate(BaseModel):
    """Campos corregibles de una cuenta.

    `numero_cuenta` SI se puede corregir: un typo al registrarla hacia que el
    estado de cuenta nunca coincidiera y no habia forma de arreglarlo sin crear
    otra cuenta (y dejar la vieja apuntando a los movimientos ya importados).
    Lo que NO se puede mover es `banco_id`: la cuenta se identifica por su
    banco y su numero, y cambiarla de banco es registrar otra cuenta.

    El numero se vuelve a enmascarar y a recalcular `ultimos4` en el servicio;
    el cliente nunca manda el numero completo de vuelta.
    """

    model_config = ConfigDict(extra="forbid")

    alias: str | None = Field(None, min_length=1, max_length=80)
    numero_cuenta: str | None = Field(None, min_length=4, max_length=40)
    clabe: str | None = Field(None, max_length=18)
    activa: bool | None = None


class CuentaResponse(BaseModel):
    """Cuenta enmascarada.

    El numero completo y la CLABE se usan en el servidor para comparar con el
    documento, pero NUNCA salen en una respuesta: un listado no es un secreto
    solo porque lo pida un admin con token valido.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    banco_id: UUID
    banco_nombre: str | None = None
    alias: str
    numero_cuenta_masked: str | None
    ultimos4: str
    clabe_masked: str | None
    activa: bool
    created_at: datetime
