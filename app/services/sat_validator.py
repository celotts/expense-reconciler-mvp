"""El escudo del SAT: lista 69-B (EFOS) y estado del CFDI.

Son dos preguntas DISTINTAS y por eso son dos funciones, no una:

1. **¿El emisor esta en la lista 69-B?** Es una lista local, publicada por el
   SAT. No necesita red y su respuesta es determinista: un RFC esta o no esta.
   Se puede consultar en cada captura sin coste.
2. **¿El CFDI sigue vigente?** Es un servicio del SAT, necesita red y puede
   tardar. Y puede FALLAR.

## Por que el estado desconocido no es "vigente"

Un comprobante que no se pudo verificar **no es** un comprobante vigente. Si el
sistema tratara el timeout como un "no hay problema", la defensa existiria solo
cuando el SAT responde, que es justo cuando no hace falta. Y una factura
cancelada que se auto-aprueba es dinero que se deduce dos veces: una en la
declaracion del emisor y otra en la del receptor.

El modo de fallo se resuelve hacia el lado seguro: `DESCONOCIDO` **no** impide
guardar el ticket ni conciliarlo, pero impide que el automatismo responda por el
(`AUTO_APROBADO`). Va a la cola de revision con el motivo escrito al lado.

## Lo que este modulo NO hace

No decide. Devuelve hechos (`ResultadoSAT`) y `confidence_gate` decide con
ellos. Mezclar la consulta de red con la regla de decision haria que el gate
dependiera de que el SAT este arriba, que es exactamente lo que se quiere
evitar: la regla tiene que poder probarse sin red.

## La lista 69-B es un archivo, no una constante

El SAT la actualiza. Una lista incrustada en el codigo envejece en silencio y,
peor, no se puede actualizar sin un despliegue. `SAT_EFOS_PATH` apunta a un JSON
(o texto plano, un RFC por linea) que se puede reemplazar sin tocar el codigo.
Sin ruta configurada la lista esta vacia: no se inventan EFOS, porque un falso
positivo bloquea la carga de un proveedor legitimo.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable
from uuid import UUID
from xml.etree import ElementTree

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class EstadoCfdi(str, Enum):
    """Lo que el SAT dice del folio fiscal, o que no se pudo preguntar."""

    VIGENTE = "VIGENTE"
    CANCELADO = "CANCELADO"
    DESCONOCIDO = "DESCONOCIDO"


@dataclass(frozen=True)
class ResultadoSAT:
    """Los hechos, sin interpretacion.

    `consultado` distingue "pregunte y me dijo que esta vigente" de "no habia
    nada que preguntar" (un ticket sin CFDI). Los dos casos dan
    `estado_cfdi=DESCONOCIDO` en la practica, y son cosas distintas: el primero
    es una respuesta que falta, el segundo es una pregunta que no aplica.
    """

    efos: bool = False
    estado_cfdi: EstadoCfdi = EstadoCfdi.DESCONOCIDO
    consultado: bool = False
    rfc_consultado: str | None = None
    uuid_consultado: str | None = None
    error: str | None = None

    @property
    def hay_riesgo(self) -> bool:
        return self.efos or self.estado_cfdi == EstadoCfdi.CANCELADO


def normalizar_rfc(rfc: str | None) -> str:
    """Mayusculas y sin espacios. El RFC del SAT no lleva guiones ni puntos."""
    return (rfc or "").strip().upper()


def cargar_lista_efos(ruta: str | Path | None = None) -> frozenset[str]:
    """Los RFC de la lista 69-B, o vacio si no hay lista configurada.

    Acepta tres formas porque la lista se descarga de sitios distintos y
    obligar a convertirla a mano es la forma de que nadie la actualice:

    - JSON: `["AAA010101AAA", ...]` o `{"rfc": ["AAA010101AAA", ...]}`.
    - texto plano: un RFC por linea, o separados por comas.
    """
    destino = Path(ruta) if ruta is not None else Path(settings.SAT_EFOS_PATH or "")
    if not str(destino) or str(destino) == ".":
        return frozenset()
    if not destino.exists():
        logger.warning(
            "SAT_EFOS_PATH apunta a %s y no existe: la lista 69-B no se aplica",
            destino,
        )
        return frozenset()

    try:
        texto = destino.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("no se pudo leer la lista 69-B en %s: %s", destino, exc)
        return frozenset()

    try:
        cargado = json.loads(texto)
    except json.JSONDecodeError:
        return frozenset(
            normalizar_rfc(parte)
            for parte in texto.replace(",", "\n").splitlines()
            if normalizar_rfc(parte)
        )

    if isinstance(cargado, dict):
        cargado = cargado.get("rfc") or cargado.get("rfcs") or []
    if not isinstance(cargado, list):
        logger.warning(
            "la lista 69-B en %s no es una lista de RFC: se ignora", destino
        )
        return frozenset()
    return frozenset(normalizar_rfc(rfc) for rfc in cargado if normalizar_rfc(rfc))


def es_efos(rfc: str | None, lista: Iterable[str] | None = None) -> bool:
    """Si el RFC aparece en la lista 69-B.

    `lista` permite inyectar la lista en tests y en una actualizacion en
    caliente. Sin ella se lee `SAT_EFOS_PATH`, y sin ruta no hay EFOS: el
    silencio se resuelve hacia "no lo se", no hacia "todos son EFOS".
    """
    normalizado = normalizar_rfc(rfc)
    if not normalizado:
        return False
    if lista is None:
        lista = cargar_lista_efos()
    return normalizado in {normalizar_rfc(item) for item in lista}


def _url_del_servicio() -> str:
    return (settings.SAT_CFDI_STATUS_URL or "").strip()


def _cuerpo_de_consulta(
    uuid_fiscal: str, rfc_emisor: str, rfc_receptor: str, total: str
) -> str:
    """El sobre SOAP que espera `ConsultaCFDIService`.

    La expresion lleva los cuatro datos en el orden que exige el SAT. Se arma
    aqui y no se interpola en la URL porque los montos con decimales y los
    RFC con `&` romperian una URL sin que el error lo diga.
    """
    expresion = (
        f"?re={rfc_emisor}&rr={rfc_receptor}&tt={total}&id={uuid_fiscal}"
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
        "<s:Body>"
        '<Consulta xmlns="http://tempuri.org/">'
        f"<expresionImpresa>{expresion}</expresionImpresa>"
        "</Consulta>"
        "</s:Body>"
        "</s:Envelope>"
    )


def _estado_de_la_respuesta(texto: str) -> EstadoCfdi:
    """`Vigente` / `Cancelado` del XML de respuesta, o `DESCONOCIDO`.

    Se parsea con `ElementTree` sobre texto que ya se acoto, y se busca por
    nombre local ignorando el namespace: el SAT lo cambia de vez en cuando y
    una busqueda con la URL exacta dejaria de encontrar el estado sin error.
    """
    try:
        raiz = ElementTree.fromstring(texto)
    except ElementTree.ParseError:
        return EstadoCfdi.DESCONOCIDO

    for elemento in raiz.iter():
        etiqueta = elemento.tag.rsplit("}", 1)[-1].lower()
        if etiqueta == "estado" and elemento.text:
            valor = elemento.text.strip().lower()
            if valor == "vigente":
                return EstadoCfdi.VIGENTE
            if valor == "cancelado":
                return EstadoCfdi.CANCELADO
    return EstadoCfdi.DESCONOCIDO


async def consultar_estado_cfdi(
    uuid_fiscal: str | None,
    *,
    rfc_emisor: str | None,
    rfc_receptor: str | None = None,
    total: str | None = None,
    cliente: Any | None = None,
) -> EstadoCfdi:
    """Pregunta al SAT por el folio fiscal. Nunca lanza.

    Un timeout, un 500 o una respuesta que no se entiende devuelven
    `DESCONOCIDO`, no `VIGENTE`. El llamador decide que hacer con eso; lo que
    no puede pasar es que un fallo de red se lea como una factura buena.
    """
    if not uuid_fiscal:
        return EstadoCfdi.DESCONOCIDO
    url = _url_del_servicio()
    if not url:
        # Sin servicio configurado no se inventa una respuesta. El gate tratara
        # el folio como no verificado, que es la verdad.
        return EstadoCfdi.DESCONOCIDO

    cuerpo = _cuerpo_de_consulta(
        uuid_fiscal=uuid_fiscal,
        rfc_emisor=normalizar_rfc(rfc_emisor),
        rfc_receptor=normalizar_rfc(rfc_receptor),
        total=total or "0.00",
    )
    cabeceras = {
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": "http://tempuri.org/IConsultaCFDIService/Consulta",
    }

    try:
        if cliente is not None:
            respuesta = await cliente.post(url, content=cuerpo, headers=cabeceras)
        else:
            async with httpx.AsyncClient(
                timeout=settings.SAT_CFDI_STATUS_TIMEOUT
            ) as propio:
                respuesta = await propio.post(
                    url, content=cuerpo, headers=cabeceras
                )
        if getattr(respuesta, "status_code", 0) >= 400:
            logger.warning(
                "el SAT respondio %s al consultar el CFDI %s",
                respuesta.status_code,
                uuid_fiscal,
            )
            return EstadoCfdi.DESCONOCIDO
        return _estado_de_la_respuesta(getattr(respuesta, "text", ""))
    except Exception as exc:  # red, timeout, TLS, respuesta rota
        # El detalle queda en el log y NO viaja al cliente: el cuerpo de un
        # error de red puede traer la URL interna. Lo que si viaja es el hecho
        # de que no se pudo verificar.
        logger.warning("no se pudo consultar el CFDI %s: %s", uuid_fiscal, exc)
        return EstadoCfdi.DESCONOCIDO


async def evaluar_riesgo_sat(
    *,
    rfc_emisor: str | None,
    uuid_fiscal: str | None = None,
    rfc_receptor: str | None = None,
    total: str | None = None,
    lista_efos: Iterable[str] | None = None,
    cliente: Any | None = None,
) -> ResultadoSAT:
    """Los dos hechos del escudo, juntos, sin lanzar nunca.

    `SAT_VALIDACION_HABILITADA=false` devuelve un resultado vacio: la funcion
    se puede apagar por configuracion, y apagada no bloquea nada. Lo que NO se
    puede es dejarla encendida y tragarse los fallos: eso convertiria la
    defensa en un adorno que solo funciona cuando no hace falta.
    """
    if not settings.SAT_VALIDACION_HABILITADA:
        return ResultadoSAT()

    en_efos = es_efos(rfc_emisor, lista_efos)

    estado = EstadoCfdi.DESCONOCIDO
    error: str | None = None
    consultado = False
    if uuid_fiscal:
        consultado = True
        try:
            estado = await consultar_estado_cfdi(
                uuid_fiscal,
                rfc_emisor=rfc_emisor,
                rfc_receptor=rfc_receptor,
                total=total,
                cliente=cliente,
            )
        except Exception as exc:  # no deberia: consultar_estado_cfdi no lanza
            error = type(exc).__name__
            logger.warning("fallo inesperado del validador SAT: %s", exc)

    return ResultadoSAT(
        efos=en_efos,
        estado_cfdi=estado,
        consultado=consultado,
        rfc_consultado=normalizar_rfc(rfc_emisor) or None,
        uuid_consultado=uuid_fiscal,
        error=error,
    )


# Los codigos que el gate escribe en `validation_errors`. Es la misma forma que
# los otros (`total_not_positive`, `date_missing`): ASCII, estable y buscable.
# Traducirlos los haria imposibles de buscar en los logs y en la base.
def errores_de_validacion(resultado: ResultadoSAT) -> list[str]:
    """Los motivos del SAT que el gate tiene que hacer constar.

    `cfdi_status_no_verificado` es el que evita el falso `AUTO_APROBADO`: un
    folio que no se pudo confirmar no se afirma. No se escribe para tickets sin
    CFDI (`consultado=False`), porque ahi no habia nada que verificar y el
    estado `PENDIENTE_FACTURA` ya lo dice.
    """
    errores: list[str] = []
    if resultado.efos:
        errores.append(f"rfc_en_lista_69b({resultado.rfc_consultado})")
    if resultado.estado_cfdi == EstadoCfdi.CANCELADO:
        errores.append(f"cfdi_cancelado({resultado.uuid_consultado})")
    elif resultado.consultado and resultado.estado_cfdi != EstadoCfdi.VIGENTE:
        errores.append(f"cfdi_status_no_verificado({resultado.uuid_consultado})")
    return errores
