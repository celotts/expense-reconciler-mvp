"""Contrato de la lectura de estados de cuenta.

Tres reglas que definen este archivo:

1. El preview **no escribe**. Lo que devuelve son propuestas con su veredicto
   (`confianza`, `motivos`) al lado del dato, para que la persona vea qué leyó el
   sistema antes de confirmar.
2. La cuenta **la propone el servidor** comparando la identidad impresa en el
   documento contra el catálogo de la empresa. El cliente no elige `cuenta_id`:
   solo confirma entre los candidatos que el servidor encontró.
3. La confirmación no puede inventar procedencia. El cliente devuelve un
   `preview_token` firmado por el servidor; `fuente`, `confianza` y `cuenta_id`
   se toman de ahí, nunca del cuerpo.
"""

from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FilaPropuesta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indice: int
    transaction_date: date
    amount: Decimal
    description: str
    reference: str | None = None
    saldo: Decimal | None = None
    confianza: Decimal
    motivos: list[str] = Field(default_factory=list)
    requiere_revision: bool = False


class CandidatoCuenta(BaseModel):
    """Cuenta del catálogo que el documento dice ser.

    `numero` y `clabe` NUNCA salen del servidor: van enmascarados. La evidencia
    dice que imprimio el papel y por que esa cuenta es candidata, para que quien
    confirme pueda cotejar con el estado fisico.
    """

    model_config = ConfigDict(extra="forbid")

    cuenta_id: UUID
    banco_id: UUID
    banco_nombre: str
    cuenta_numero_masked: str | None
    clabe_masked: str | None
    ultimos4: str
    coincidencia: str
    motivos: list[str]


class EstadoCuentaPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preview_token: str
    candidatos: list[CandidatoCuenta]
    cuenta_id: UUID
    banco_id: UUID
    banco_nombre: str
    cuenta_numero_masked: str | None
    clabe_masked: str | None
    ultimos4: str
    coincidencia: str
    requiere_confirmacion_cuenta: bool
    seleccion_requerida: bool
    banco_detectado: str | None
    cuenta_detectada: str | None
    documento_sha256: str
    fuente: str
    filas: list[FilaPropuesta]


class FilaConfirmada(BaseModel):
    """Fila que la persona acepta o corrige antes de guardarla."""

    model_config = ConfigDict(extra="forbid")

    indice: int
    transaction_date: date
    amount: Decimal
    description: str
    reference: str | None = None


class ConfirmarEstadoCuentaRequest(BaseModel):
    """Cuerpo de la confirmación.

    `cuenta_id` NO existe aquí. Viene en el token que el servidor firmó. Si el
    cliente pudiera mandarla, una cuenta ajena podría sustituir a la leída con
    solo reenviar el token. La firma humana es confirmar la cuenta propuesta,
    no nombrar otra. Las filas se pueden corregir, pero el `indice` tiene que
    venir del preview: no se puede inventar un movimiento al confirmar.
    """

    model_config = ConfigDict(extra="forbid")

    preview_token: str
    cuenta_confirmada: bool = False
    filas: list[FilaConfirmada] | None = None


class EstadoCuentaConfirmado(BaseModel):
    model_config = ConfigDict(extra="forbid")

    creadas: int
    omitidas_duplicadas: int
    cuenta_id: UUID
    banco_nombre: str
    documento_sha256: str
    revisada_por: str
