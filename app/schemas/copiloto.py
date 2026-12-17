"""Contrato del copiloto contable.

La pregunta es texto libre; la respuesta NO. El servidor elige una consulta
predefinida, la ejecuta parametrizada y solo entonces pide al modelo que
redacte. El modelo nunca decide que se consulta ni escribe SQL, y los numeros
que viajan son los que devolvio la base.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Los estados posibles, y por que `no_entendida` no es un error:
#
# - `disponible`: hay consulta, hay datos y el modelo redacto sin inventar.
# - `descartada`: el modelo redacto, pero cito numeros que no estaban. Se
#   devuelven igual los datos para que la pregunta no quede sin respuesta.
# - `no_disponible`: la IA asistida esta apagada o el modelo no respondio. Los
#   datos calculados viajan igual: el copiloto sin redaccion sigue sirviendo.
# - `no_entendida`: la pregunta no coincide con ninguna consulta definida. Se
#   dice que si se puede preguntar en vez de inventar una respuesta.
EstadoConsulta = Literal[
    "disponible", "descartada", "no_disponible", "no_entendida"
]


class ConsultaContableRequest(BaseModel):
    """Lo que llega del navegador.

    `extra="forbid"` impide que un cliente mande `company_id` en el cuerpo: la
    empresa sale de `X-Company-ID` y un campo que la duplique seria una segunda
    verdad que un dia gana la equivocada.
    """

    model_config = ConfigDict(extra="forbid")

    pregunta: str = Field(..., min_length=3, max_length=500)
    periodo: str | None = Field(
        default=None,
        max_length=7,
        description="AAAA-MM. Si se omite se responde sobre el historico.",
    )


class ConsultaContableResponse(BaseModel):
    """La respuesta del copiloto, con sus numeros y su procedencia."""

    estado: EstadoConsulta
    consulta: str | None = None
    periodo: str | None = None
    company_id: str
    datos: dict[str, str] = Field(default_factory=dict)
    respuesta: str | None = None
    motivo: str | None = None
    modelo: str | None = None
    # Que preguntas entiende el copiloto. Viaja siempre para que la pantalla no
    # tenga una lista copiada que se desincronice de la del servidor.
    consultas_disponibles: list[str] = Field(default_factory=list)
