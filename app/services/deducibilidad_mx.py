"""Deducibilidad fiscal mexicana, decidida por reglas y no por el modelo.

Un gasto puede estar perfectamente leido y ser fiscalmente inservible. Las dos
preguntas son distintas y por eso viven en capas distintas: `confidence_gate`
juzga si el papel se leyo bien, y este modulo juzga si el SAT acepta el gasto
con ese papel. Mezclarlas haria que un ticket impecable saliera de la cola de
revision como si estuviera listo, cuando lo que le falta es una factura.

## Las reglas, y por que son estas

1. **Sin CFDI no se puede afirmar nada: `PENDIENTE_FACTURA`.** Un ticket de
   caja es una prueba de que se pago, no de que el gasto sea deducible. La
   factura puede llegar despues, asi que el estado honesto es "pendiente", no
   "no deducible". El reporte de pendientes de facturar es lo que permite
   pedirla antes de que cierre el ejercicio.

2. **Efectivo por mas de $2,000.00 no es deducible** (Art. 27, fraccion III de
   la LISR: los pagos superiores a esa cantidad deben hacerse con cheque,
   transferencia, tarjeta o monedero electronico). **El umbral es estricto:**
   $2,000.00 exactos si se pueden deducir, $2,000.01 no. La diferencia de un
   centavo es la regla, no un detalle de redondeo.

3. **Combustible pagado en efectivo no es deducible a ningun monto.** No hay
   umbral que lo salve: la regla de gasolina y diesel exige medio de pago
   bancarizado incluso para $100. Por eso se comprueba ANTES que el umbral;
   si dependiera de `total > 2000`, una carga de $500 en efectivo pasaria.

## Que NO decide este modulo

No valida que el CFDI sea autentico, que el emisor no este en la lista 69-B ni
que el comprobante siga vigente: eso es el escudo del SAT y va en otra capa
(paso 5). Aqui solo se responde la pregunta que se puede responder con los
datos del propio comprobante.

## Por que no lo decide el modelo

El modelo puede leer "Gasolina Premium" y el importe, pero la regla del umbral
y la del combustible son del derecho fiscal, no del documento. Preguntarselas
al modelo haria que la misma factura saliera deducible un dia y no deducible al
siguiente, y no hay forma de auditar una respuesta que cambia. Una regla
determinista se puede citar en una revision; una inferencia no. Y con 60% de
exactitud en los totales, una decision fiscal sobre un numero leido por OCR
seria peor que no decidirla.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.enums import EstadoDeducibilidad

# Art. 27, fraccion III LISR. El limite es de la ley, no una preferencia.
UMBRAL_EFECTIVO = Decimal("2000.00")

# Catalogo SAT de forma de pago: "01" es Efectivo. Solo esa cadena activa las
# reglas de efectivo; "99" (por definir) no se puede tratar como efectivo sin
# inventar, y las tarjetas y transferencias no tienen restriccion de monto.
FORMA_PAGO_EFECTIVO = "01"

# `15101500` es "Combustibles y aditivos" y sus hijas (`15101501` Gasolina,
# `15101504` Diesel, ...) comparten el prefijo. Se comparan por prefijo y no
# por una lista de claves que se quedaria corta cuando el SAT agregue una
# variante: el catalogo ya tiene mas de una docena de claves de combustible.
PREFIJO_CLAVE_COMBUSTIBLE = "151015"

# El respaldo para un comprobante que no trae `ClaveProdServ` utilizable (un
# ticket de caja, o un XML de un emisor que la dejo vacia). Se normaliza sin
# acentos y en minusculas antes de buscar. No se incluyen "magna" ni "premium"
# sueltas: son grados de gasolina pero tambien adjetivos de alimentos y
# servicios, y una regla fiscal no puede dispararse por una palabra ambigua.
PALABRAS_COMBUSTIBLE = (
    "gasolina",
    "diesel",
    "combustible",
    "combustoleo",
    "gas lp",
    "gaslp",
)


@dataclass(frozen=True)
class ResultadoDeducibilidad:
    """El veredicto y los motivos que lo sostienen, en codigos buscables.

    `motivos` va vacio cuando el gasto es deducible sin restriccion. Cuando no
    lo es, cada cadena explica una condicion concreta; si un dia la regla crece,
    el motivo nuevo se agrega y el estado no cambia de forma.
    """

    estado: EstadoDeducibilidad
    motivos: tuple[str, ...] = ()

    @property
    def deducible(self) -> bool:
        return self.estado is EstadoDeducibilidad.DEDUCIBLE


def _normalizar(texto: object) -> str:
    """Minusculas y sin acentos. `Diesel` y `Diésel` son el mismo combustible."""
    if texto is None:
        return ""
    plano = unicodedata.normalize("NFKD", str(texto))
    sin_diacriticos = "".join(c for c in plano if not unicodedata.combining(c))
    return sin_diacriticos.strip().lower()


def _valor(concepto: Any, llave: str) -> object:
    """Lee un concepto venga como dict (ticket.items) o como objeto (CFDI).

    Las dos formas existen en el proyecto a proposito: `ticket.items` es JSON
    crudo y `ConceptoCFDI` es el dataclass del parser fiscal. Obligar a una
    sola forma haria que el llamador tuviera que convertir antes de preguntar,
    y esa conversion es justo donde se pierde la clave.
    """
    if isinstance(concepto, Mapping):
        return concepto.get(llave)
    return getattr(concepto, llave, None)


def es_combustible(concepto: Any) -> bool:
    """¿Este concepto es gasolina o diesel?

    Se pregunta primero por la `ClaveProdServ` porque es un dato del catalogo
    del SAT y no una opinion sobre el texto. La descripcion es el respaldo,
    porque hay tickets de caja que llegan sin XML y sin clave, y ahi lo unico
    que queda es lo que el papel imprime.
    """
    clave = _normalizar(_valor(concepto, "clave_prod_serv"))
    if clave.startswith(PREFIJO_CLAVE_COMBUSTIBLE):
        return True

    descripcion = _normalizar(
        _valor(concepto, "description") or _valor(concepto, "descripcion")
    )
    return any(palabra in descripcion for palabra in PALABRAS_COMBUSTIBLE)


def evaluar_deducibilidad(
    *,
    total: Decimal,
    forma_pago: str | None,
    tiene_cfdi: bool,
    conceptos: Iterable[Any] = (),
) -> ResultadoDeducibilidad:
    """Decide si el gasto es deducible con los datos del comprobante.

    Args:
        total: importe total del comprobante, en `Decimal`. No se redondea:
            el umbral se compara con el numero que el documento declara.
        forma_pago: clave del catalogo SAT (`"01"` = efectivo) o `None` si el
            comprobante no la trae. Una forma desconocida no se trata como
            efectivo: seria inventar una restriccion.
        tiene_cfdi: si hay un CFDI que respalde el gasto. Un ticket leido por
            OCR o una foto no lo son, aunque el papel diga "factura".
        conceptos: lineas del comprobante, como `dict` o como objetos con
            `clave_prod_serv` y `description`.

    Returns:
        `ResultadoDeducibilidad` con el estado y los motivos.
    """
    if not isinstance(total, Decimal):
        total = Decimal(str(total))
    conceptos = list(conceptos)
    efectivo = _normalizar(forma_pago) == FORMA_PAGO_EFECTIVO
    combustible = any(es_combustible(c) for c in conceptos)

    motivos: list[str] = []
    if combustible and efectivo:
        motivos.append("combustible_en_efectivo")
    if efectivo and total > UMBRAL_EFECTIVO:
        motivos.append("efectivo_mayor_a_2000")

    if not tiene_cfdi:
        # Se devuelven tambien las condiciones que ya se ven, aunque el estado
        # sea "pendiente": cuando llegue la factura, el motivo ya esta dicho y
        # no hay que volver a descubrirlo. Y si la factura nunca llega, el
        # reporte de pendientes puede decir por que ademas no seria deducible.
        return ResultadoDeducibilidad(
            EstadoDeducibilidad.PENDIENTE_FACTURA, ("sin_cfdi", *motivos)
        )

    if motivos:
        return ResultadoDeducibilidad(
            EstadoDeducibilidad.NO_DEDUCIBLE, tuple(motivos)
        )

    return ResultadoDeducibilidad(EstadoDeducibilidad.DEDUCIBLE)
