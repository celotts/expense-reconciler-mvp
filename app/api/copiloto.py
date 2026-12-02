"""El copiloto contable: una pregunta, una consulta definida, una redaccion.

Es de SOLO LECTURA: el modelo no escribe SQL, no elige la consulta y no toca la
base. La pregunta se clasifica en el servidor contra una lista cerrada y cada
consulta es una funcion parametrizada que lleva la empresa al `WHERE`. Lo unico
que hace el modelo es redactar sobre los numeros que ya devolvio la base.

Por eso el `POST` va declarado como lectura en `_RUTAS_DE_SOLO_LECTURA`: un
`viewer` puede preguntar y el verbo no lo convierte en una escritura.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import EmpresaActiva
from app.schemas.copiloto import ConsultaContableRequest, ConsultaContableResponse
from app.services.copiloto import CopilotoContable
from app.services.reporte_cierre import PeriodoInvalido

router = APIRouter()


def get_copiloto() -> CopilotoContable:
    """Dependencia separada para probar el endpoint sin un modelo real."""
    return CopilotoContable()


@router.post(
    "/consultar",
    response_model=ConsultaContableResponse,
    summary="Pregunta contable sobre la empresa activa (solo lectura)",
)
async def consultar(
    cuerpo: ConsultaContableRequest,
    empresa: EmpresaActiva,
    db: Annotated[AsyncSession, Depends(get_db)],
    copiloto: CopilotoContable = Depends(get_copiloto),
) -> ConsultaContableResponse:
    """Responde una pregunta en espanol sobre los datos de UNA empresa.

    La empresa sale de `X-Company-ID` (`EmpresaActiva`): sin cabecera con varias
    empresas la guardia responde 409 y con una sola la resuelve. Nunca se lee del
    cuerpo (`extra="forbid"` en el schema), porque una segunda fuente de la
    empresa es una segunda verdad que un dia gana la equivocada.

    Una pregunta que no coincide con ninguna consulta NO es un error: responde
    200 con `estado="no_entendida"` y la lista de lo que si se puede preguntar.
    Un 422 dejaria la pantalla sin nada que mostrar y sin decir que preguntar.
    """
    try:
        return await copiloto.consultar(
            db,
            company_id=empresa,
            pregunta=cuerpo.pregunta,
            periodo=cuerpo.periodo,
        )
    except PeriodoInvalido as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
