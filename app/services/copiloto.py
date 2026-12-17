"""Copiloto contable: pregunta en espanol, consulta predefinida, redaccion.

LA REGLA QUE HACE ESTO SEGURO
=============================

El modelo **no elige la consulta y no escribe SQL**. La pregunta se clasifica
con palabras clave en una de las consultas definidas en este archivo; cada una
es una funcion con parametros (empresa, rango de fechas) que arma su propio
`SELECT`. Si la pregunta no coincide con ninguna, se dice que no se entendio y
se listan las que si. No hay un camino en el que el texto del usuario llegue a
la base de datos.

El modelo solo redacta sobre los numeros que ya devolvio la base, y despues se
comprueba que no haya citado ninguno que no estuviera. Es el mismo criterio del
explicador de tickets: una redaccion que inventa un importe es peor que no
tener redaccion.

LA EMPRESA ES UN PARAMETRO OBLIGATORIO, NO UN FILTRO OPCIONAL
=============================================================

Todas las consultas reciben `company_id` y todas lo llevan al `WHERE`. No hay
una version "sin empresa" porque una respuesta que sume dos contribuyentes no
se le puede dar a ninguno. El adaptador lo resuelve desde `X-Company-ID`; aqui
no se busca en el cuerpo ni en la query.

SIN MODELO SIGUE SIRVIENDO
==========================

Si la IA asistida esta apagada o el modelo no responde, la respuesta lleva
`estado="no_disponible"` y **los datos calculados igual**. El copiloto es
primero una consulta determinista; la redaccion es una comodidad encima.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.enums import EstadoDeducibilidad, ExtractionStatus
from app.models.ticket import TicketModel
from app.schemas.copiloto import ConsultaContableResponse
from app.services.ia_asistida import _numeros_de
from app.services.reporte_cierre import PeriodoInvalido, validar_periodo

logger = logging.getLogger(__name__)

# El periodo se declara opcional, pero cuando llega se valida con la MISMA
# funcion que el informe de cierre. Dos definiciones de "que dias son enero"
# acaban discrepando, y el dia que discrepinen nadie sabra cual creer.
_RANGO_POR_DEFECTO = ("este mes", "del mes", "mensual", "mes actual")

# Lo que el copiloto sabe contestar. Es una lista cerrada y se publica en cada
# respuesta: la pantalla no copia la lista, la lee.
CONSULTAS_DISPONIBLES = [
    "resumen de gastos",
    "gastos por proveedor",
    "estado de conciliacion bancaria",
    "tickets pendientes de factura",
    "tickets no deducibles",
]


def _sin_acentos(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )


def _normalizar(texto: str) -> str:
    return _sin_acentos((texto or "").lower()).strip()


def _importe(valor: Any) -> str:
    """Los importes viajan como texto, igual que en el resto de la API.

    Un `float` en JSON no puede representar `0.10` y aqui la aritmetica decide
    si un gasto cuadra. El navegador formatea; no suma.
    """
    if valor is None:
        return "0.00"
    numero = Decimal(str(valor)).quantize(Decimal("0.01"))
    return format(numero, "f")


def _rango(periodo: str | None) -> tuple[date, date] | None:
    """Inicio y fin exclusivo del periodo, o `None` para el historico."""
    if periodo is None:
        return None
    anio, mes = validar_periodo(periodo)
    inicio = date(anio, mes, 1)
    fin = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
    return inicio, fin


def _periodo_de_la_pregunta(pregunta: str, periodo: str | None) -> str | None:
    """El periodo explicito, o el mes en curso si la pregunta lo pide.

    Se resuelve con palabras clave y no con el modelo: un rango de fechas
    elegido por una IA es un rango que no se puede auditar cuando las cifras no
    cuadran. Si la pregunta no dice "este mes", se responde sobre el historico y
    se dice en la respuesta.
    """
    if periodo:
        validar_periodo(periodo)
        return periodo
    normalizada = _normalizar(pregunta)
    if any(marca in normalizada for marca in _RANGO_POR_DEFECTO):
        hoy = date.today()
        return f"{hoy.year:04d}-{hoy.month:02d}"
    return None


def _condiciones_base(
    company_id: UUID, rango: tuple[date, date] | None
) -> list[Any]:
    """Las condiciones que NINGUNA consulta puede omitir.

    La empresa va aqui y no en cada funcion para que una consulta nueva no
    pueda nacer sin filtro: se arma con esta lista o no se arma.
    """
    condiciones: list[Any] = [
        TicketModel.company_id == company_id,
        # Un ticket rechazado no es un gasto: contarlo inflaria el resumen con
        # papel que una persona descarto.
        TicketModel.extraction_status != ExtractionStatus.RECHAZADO.value,
    ]
    if rango is not None:
        inicio, fin = rango
        condiciones.append(TicketModel.expense_date >= inicio)
        condiciones.append(TicketModel.expense_date < fin)
    return condiciones


async def _resumen_gastos(
    db: AsyncSession, company_id: UUID, rango: tuple[date, date] | None
) -> dict[str, str]:
    fila = (
        await db.execute(
            select(
                func.count(TicketModel.id),
                func.coalesce(func.sum(TicketModel.total_amount), 0),
                func.coalesce(func.sum(TicketModel.tax_amount), 0),
            ).where(*_condiciones_base(company_id, rango))
        )
    ).one()
    return {
        "tickets": str(int(fila[0] or 0)),
        "monto total de gastos": _importe(fila[1]),
        "iva de esos gastos": _importe(fila[2]),
    }


async def _por_proveedor(
    db: AsyncSession, company_id: UUID, rango: tuple[date, date] | None
) -> dict[str, str]:
    filas = (
        await db.execute(
            select(
                TicketModel.provider_name,
                func.count(TicketModel.id),
                func.coalesce(func.sum(TicketModel.total_amount), 0),
            )
            .where(*_condiciones_base(company_id, rango))
            .group_by(TicketModel.provider_name)
            .order_by(func.sum(TicketModel.total_amount).desc())
            .limit(5)
        )
    ).all()
    datos: dict[str, str] = {}
    for indice, (proveedor, cantidad, monto) in enumerate(filas, start=1):
        datos[f"proveedor {indice}"] = (
            f"{proveedor or 'sin nombre'} ({int(cantidad or 0)} tickets, "
            f"{_importe(monto)})"
        )
    if not datos:
        datos["proveedores"] = "no hay gastos en el periodo"
    return datos


async def _conciliacion(
    db: AsyncSession, company_id: UUID, rango: tuple[date, date] | None
) -> dict[str, str]:
    filas = (
        await db.execute(
            select(
                TicketModel.estado_conciliacion,
                func.count(TicketModel.id),
                func.coalesce(func.sum(TicketModel.total_amount), 0),
            )
            .where(*_condiciones_base(company_id, rango))
            .group_by(TicketModel.estado_conciliacion)
        )
    ).all()
    datos: dict[str, str] = {}
    for estado, cantidad, monto in filas:
        datos[str(estado or "PENDIENTE")] = (
            f"{int(cantidad or 0)} tickets, {_importe(monto)}"
        )
    if not datos:
        datos["conciliacion"] = "no hay tickets en el periodo"
    return datos


async def _pendientes_factura(
    db: AsyncSession, company_id: UUID, rango: tuple[date, date] | None
) -> dict[str, str]:
    condiciones = _condiciones_base(company_id, rango) + [
        TicketModel.estado_deducibilidad == EstadoDeducibilidad.PENDIENTE_FACTURA.value
    ]
    fila = (
        await db.execute(
            select(
                func.count(TicketModel.id),
                func.coalesce(func.sum(TicketModel.total_amount), 0),
                func.coalesce(func.sum(TicketModel.tax_amount), 0),
            ).where(*condiciones)
        )
    ).one()
    return {
        "tickets sin factura": str(int(fila[0] or 0)),
        "monto sin factura": _importe(fila[1]),
        "iva que se pierde sin factura": _importe(fila[2]),
    }


async def _no_deducibles(
    db: AsyncSession, company_id: UUID, rango: tuple[date, date] | None
) -> dict[str, str]:
    fila = (
        await db.execute(
            select(
                func.count(TicketModel.id),
                func.coalesce(func.sum(TicketModel.total_amount), 0),
            ).where(
                *_condiciones_base(company_id, rango),
                TicketModel.estado_deducibilidad
                == EstadoDeducibilidad.NO_DEDUCIBLE.value,
            )
        )
    ).one()
    return {
        "tickets no deducibles": str(int(fila[0] or 0)),
        "monto no deducible": _importe(fila[1]),
    }


@dataclass(frozen=True)
class ConsultaDefinida:
    clave: str
    palabras: tuple[str, ...]
    ejecutar: Callable[[AsyncSession, UUID, tuple[date, date] | None], Awaitable[dict[str, str]]]


# EL ORDEN ES LA REGLA. "no deducible" contiene "deducible", y "pendiente de
# factura" tambien; si `pendientes_factura` fuera antes, la pregunta por los no
# deducibles caeria en la consulta equivocada. Primero la mas especifica.
CONSULTAS: tuple[ConsultaDefinida, ...] = (
    ConsultaDefinida(
        clave="no_deducibles",
        palabras=("no deducible", "no deducibles", "no deducible por", "efectivo"),
        ejecutar=_no_deducibles,
    ),
    ConsultaDefinida(
        clave="pendientes_factura",
        palabras=("factura", "facturar", "facturas", "cfdi", "pendiente de factura"),
        ejecutar=_pendientes_factura,
    ),
    ConsultaDefinida(
        clave="conciliacion",
        palabras=("conciliad", "conciliacion", "banco", "bancaria"),
        ejecutar=_conciliacion,
    ),
    ConsultaDefinida(
        clave="por_proveedor",
        palabras=("proveedor", "proveedores", "comercio", "comercios"),
        ejecutar=_por_proveedor,
    ),
    ConsultaDefinida(
        clave="resumen_gastos",
        palabras=("cuanto", "gaste", "gastado", "gasto", "gastos", "total", "resumen", "iva"),
        ejecutar=_resumen_gastos,
    ),
)


def elegir_consulta(pregunta: str) -> ConsultaDefinida | None:
    """La consulta definida que corresponde a la pregunta, o `None`.

    Coincidencia por palabra clave, no por model. Que el clasificador sea
    aburrido es la garantia: se puede leer entero y saber que va a responder.
    """
    normalizada = _normalizar(pregunta)
    for consulta in CONSULTAS:
        if any(palabra in normalizada for palabra in consulta.palabras):
            return consulta
    return None


class CopilotoContable:
    """Pregunta -> consulta definida -> datos -> redaccion verificada."""

    def __init__(self, cliente: Any = None, habilitado: bool | None = None):
        self.cliente = cliente
        self.habilitado = (
            settings.IA_ASISTIDA_HABILITADA if habilitado is None else habilitado
        )

    async def consultar(
        self,
        db: AsyncSession,
        company_id: UUID,
        pregunta: str,
        periodo: str | None = None,
    ) -> ConsultaContableResponse:
        consulta = elegir_consulta(pregunta)
        base = {
            "company_id": str(company_id),
            "consultas_disponibles": list(CONSULTAS_DISPONIBLES),
        }

        if consulta is None:
            return ConsultaContableResponse(
                **base,
                estado="no_entendida",
                motivo=(
                    "No se encontro una consulta para esa pregunta. Se puede "
                    "preguntar por: " + ", ".join(CONSULTAS_DISPONIBLES) + "."
                ),
            )

        periodo_efectivo = _periodo_de_la_pregunta(pregunta, periodo)
        rango = _rango(periodo_efectivo)
        datos = await consulta.ejecutar(db, company_id, rango)

        contexto = {
            "consulta": consulta.clave,
            "periodo": periodo_efectivo,
            "company_id": str(company_id),
            "datos": datos,
        }

        if not self.habilitado:
            return ConsultaContableResponse(
                **base,
                estado="no_disponible",
                consulta=consulta.clave,
                periodo=periodo_efectivo,
                datos=datos,
                motivo=(
                    "La IA asistida no esta habilitada en este servidor. Los "
                    "datos de la consulta se devuelven igual."
                ),
            )

        cliente = self.cliente
        if cliente is None:
            from app.services.ai_client import ai_client

            cliente = ai_client

        lineas = [f"{clave}: {valor}" for clave, valor in datos.items()]
        mensajes = [
            {
                "role": "system",
                "content": (
                    "Copiloto contable en espanol, de solo lectura. Redacta en 2 "
                    "a 4 frases la respuesta a la pregunta usando SOLO los datos "
                    "que se te dan. Puedes citar SOLO numeros que aparezcan "
                    "literalmente en los datos. No inventes cifras, no des "
                    "consejos fiscales y no afirmes nada que los datos no digan. "
                    "Si los datos estan vacios, dilo."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Pregunta: {pregunta}\n"
                    f"Consulta: {consulta.clave}\n"
                    f"Periodo: {periodo_efectivo or 'historico'}\n"
                    "Datos:\n" + "\n".join(lineas)
                ),
            },
        ]

        try:
            respuesta = await cliente.chat_completion(
                mensajes, temperature=0.0, max_tokens=220
            )
            texto = " ".join(str(respuesta.content or "").split())
            modelo = str(getattr(respuesta, "model", "") or "") or None
        except Exception as exc:
            # El cuerpo del proveedor puede traer rutas internas: no se
            # devuelve. Los datos calculados si, porque son del sistema.
            logger.warning(
                "el copiloto no pudo redactar (%s); los datos no se tocan",
                type(exc).__name__,
                exc_info=True,
            )
            return ConsultaContableResponse(
                **base,
                estado="no_disponible",
                consulta=consulta.clave,
                periodo=periodo_efectivo,
                datos=datos,
                motivo=(
                    "El modelo no respondio. Los datos de la consulta se "
                    "devuelven igual."
                ),
            )

        if not texto:
            return ConsultaContableResponse(
                **base,
                estado="descartada",
                consulta=consulta.clave,
                periodo=periodo_efectivo,
                datos=datos,
                motivo="El modelo devolvio una respuesta vacia.",
                modelo=modelo,
            )

        # La misma comprobacion del explicador: si cita un numero que no estaba
        # en los datos, la redaccion se descarta. Los datos se devuelven igual.
        permitidos = _numeros_de("\n".join(lineas))
        inventados = sorted(_numeros_de(texto) - permitidos)
        if inventados:
            return ConsultaContableResponse(
                **base,
                estado="descartada",
                consulta=consulta.clave,
                periodo=periodo_efectivo,
                datos=datos,
                motivo=(
                    "La respuesta cito numeros que no aparecen en los datos: "
                    + ", ".join(inventados)
                    + "."
                ),
                modelo=modelo,
            )

        return ConsultaContableResponse(
            **base,
            estado="disponible",
            consulta=consulta.clave,
            periodo=periodo_efectivo,
            datos=datos,
            respuesta=texto,
            modelo=modelo,
        )
