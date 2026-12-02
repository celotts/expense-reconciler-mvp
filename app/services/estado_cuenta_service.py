"""Lector de estados de cuenta: identifica la cuenta, propone filas, nunca guarda.

El documento se lee en dos etapas separadas por una persona:

    preview  -> cuenta candidata + filas propuestas con veredicto (no escribe)
    confirmar -> solo aqui se insertan movimientos, previa firma humana

La cuenta NO la elige el cliente: el servidor compara la identidad impresa en
el documento con el catalogo de la empresa y propone un candidato. El token que
une las dos etapas esta firmado con `SECRET_KEY` y ata empresa, cuenta, hash de
los bytes y filas. Sin el, un cliente podria presentar como lectura de un PDF lo
que quiera, y `fuente`, `confianza` o la cuenta serian datos escritos por quien
llama.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import unicodedata
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from app.core.config import settings
from app.schemas.estado_cuenta import CandidatoCuenta, FilaPropuesta
from app.services.bancos_service import (
    contiene_numero,
    digitos_de_documento,
    digitos_de,
    enmascarar,
)
from app.services.ocr import leer_imagen
from app.services.parser_service import (
    FECHA_SIN_ETIQUETA_RE,
    _a_decimal,
    _a_fecha,
    extract_pdf_text,
    render_pdf_pages,
)

PREVIEW_VIDA_SEGUNDOS = 30 * 60

FECHA_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
IMPORTE_RE = re.compile(
    r"(?<![\w/])([+-]?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d{1,2})?)(?![\w/])"
)
# La cuenta se identifica con los primers 30 renglones: el numero impreso y la
# CLABE van arriba. El banco necesita una ventana mas ancha porque en estados
# reales el nombre va en la letra pequena despues del resumen (medido en un
# estado de Banamex: `MiCuenta` en la linea 5 y `Banamex` en la 36).
CABECERA_LINEAS = 30
BANCO_CABECERA_LINEAS = 50
MAX_FILAS = 500
CENTAVO = Decimal("0.01")


class TokenPreviewInvalido(ValueError):
    """El token no fue emitido por este servidor o ya caduco."""


def sha256_de(contenido: bytes) -> str:
    """Hash de los bytes leidos. Ata las filas propuestas al documento exacto."""
    return hashlib.sha256(contenido).hexdigest()


def cabecera_para_banco(texto: str) -> str:
    """Renglones donde se identifica el emisor, no donde se lee la cuenta.

    Dos ventanas distintas, porque responden preguntas distintas. Un concepto
    que diga `PAGO BBVA` en la fila 200 no identifica al banco; un estado de
    Banamex que imprime `Banamex` en la fila 36 de letra pequena si lo identifica.
    La cuenta sigue usando `CABECERA_LINEAS` (30) para que un precio suelto de
    la letra pequena no se tome como ultimos 4.
    """
    return "\n".join(texto.splitlines()[:BANCO_CABECERA_LINEAS])


def texto_del_documento(
    contenido: bytes, formato: str, motor_ocr: str = "tesseract"
) -> tuple[str, str]:
    """Devuelve `(texto, fuente)`. `fuente` es pdf_texto u ocr.

    El PDF con capa de texto se lee primero y no toca el OCR: es determinista y
    gratis. Solo si no hay texto util se renderiza y se manda a Tesseract. La
    decision la toman los bytes del documento, no la extension ni lo que diga
    el cliente.
    """
    if formato == "pdf":
        texto = extract_pdf_text(contenido)
        if len(texto.strip()) >= 40:
            return texto, "pdf_texto"
        partes = [
            leer_imagen(pagina, motor=motor_ocr).texto
            for pagina in render_pdf_pages(contenido, max_pages=5)
        ]
        return "\n".join(partes), "ocr"
    if formato in ("image", "desconocido"):
        return leer_imagen(contenido, motor=motor_ocr).texto, "ocr"
    raise ValueError(
        "Formato de estado de cuenta no soportado. Suba un PDF o una imagen."
    )


def candidatos_de_documento(
    *, banco, cuentas: list, texto: str
) -> tuple[list[CandidatoCuenta], str | None]:
    """Cuentas del catalogo que el documento podria estar describiendo.

    Coincidencia fuerte: imprime el numero completo o la CLABE guardados.
    Debil: solo imprime los ultimos 4. Sin digitos no hay candidato, aunque el
    banco coincida: un estado de otra cuenta no puede importarse por el logo.
    """
    cabecera = "\n".join(texto.splitlines()[:CABECERA_LINEAS])
    digitos = digitos_de_documento(cabecera)
    candidatos: list[CandidatoCuenta] = []
    detectada: str | None = None
    for cuenta in cuentas:
        numero = digitos_de(cuenta.numero_cuenta or "")
        clabe = digitos_de(cuenta.clabe or "")
        motivos: list[str] = []
        coincide: str | None = None
        if contiene_numero(digitos, numero):
            coincide = "numero_completo"
            motivos.append("El documento imprime el numero completo de la cuenta")
        elif contiene_numero(digitos, clabe):
            coincide = "clabe"
            motivos.append("El documento imprime la CLABE de la cuenta")
        elif contiene_numero(digitos, cuenta.ultimos4 or ""):
            coincide = "ultimos4"
            motivos.append("El documento imprime solo los ultimos 4 digitos")
        if coincide is None:
            continue
        if detectada is None:
            detectada = (
                numero[-4:]
                if coincide == "numero_completo"
                else clabe[-4:]
                if coincide == "clabe"
                else cuenta.ultimos4
            )
        candidatos.append(
            CandidatoCuenta(
                cuenta_id=cuenta.id,
                banco_id=banco.id,
                banco_nombre=banco.nombre,
                cuenta_numero_masked=enmascarar(cuenta.numero_cuenta),
                clabe_masked=enmascarar(cuenta.clabe),
                ultimos4=cuenta.ultimos4,
                coincidencia=coincide,
                motivos=motivos,
            )
        )
    return candidatos, detectada


def _fecha_y_resto(linea: str) -> tuple[date | None, str, list[str]]:
    """Fecha de la fila, texto que queda y motivos. No inventa fecha."""
    motivos: list[str] = []
    iso = FECHA_ISO_RE.search(linea)
    if iso:
        fecha = _a_fecha(iso.group(3), iso.group(2), iso.group(1))
        inicio, fin = iso.span()
    else:
        encontrada = FECHA_SIN_ETIQUETA_RE.search(linea)
        if encontrada is None:
            return None, linea, motivos
        fecha = _a_fecha(*encontrada.groups())
        inicio, fin = encontrada.span()
        if fecha and len(encontrada.group(3)) <= 2:
            motivos.append("fecha_ambigua")
    if fecha is None:
        motivos.append("fecha_no_valida")
    return fecha, linea[:inicio] + linea[fin:], motivos


# ---------------------------------------------------------------------------
# Estados con la fecha en letra ("26 SEP") y el importe al final del bloque
#
# MEDIDO sobre un estado de Banamex: la fila NO es una linea. Empieza con
# "28 SEP CONCEPTO..." y el importe y el saldo aparecen varias lineas despues,
# a veces detras del corte de pagina (que mete encabezado y pie en medio del
# movimiento). Un lector de una linea por movimiento devuelve 0 filas y el
# endpoint responde 422 "No se leyeron movimientos del estado de cuenta".
#
# El signo NO se adivina por la columna: el texto plano pierde la posicion de
# RETIROS y DEPOSITOS. Se deduce del saldo que corre: si el saldo anterior mas
# el importe da el saldo impreso, es deposito; si el saldo anterior menos el
# importe da el saldo impreso, es retiro. Un renglon cuyo saldo no se movio no
# es un movimiento (el estado imprime avisos como "IMPORTE A EXENTAR").
# ---------------------------------------------------------------------------

MESES_ABREVIADOS = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "sept": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}
MESES_COMPLETOS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
FECHA_MES_RE = re.compile(r"^\s*(\d{1,2})\s+([A-Za-zÁÉÍÓÚÜáéíóúü]{3,12})\.?\s*(.*)$")
PERIODO_RE = re.compile(
    r"del\s+\d{1,2}\s+de\s+([a-záéíóú]+)\s+al\s+\d{1,2}\s+de\s+([a-záéíóú]+)\s+de[l]?\s+(\d{4})",
    re.IGNORECASE,
)
ANIO_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
PAGINA_RE = re.compile(r"\bp[aá]gina\s+\d+\s+de\s+\d+", re.IGNORECASE)
CABECERA_ESTADO_LINEAS = 80

_DATO_NO_VERIFICADO_RE = re.compile(
    r"(?:\bDATO NO VERIFICADO\b|\bINSTITUCION\)|\bCTA\.|\bCLAVE\b|\bBENEFICIARIO\b|\bORDENANTE\b)",
    re.IGNORECASE,
)
_REF_CON_NUMERO_RE = re.compile(r"\bREF\.?\s*\d+", re.IGNORECASE)
_RASTREO_RE = re.compile(r"\bRASTREO\b.*$", re.IGNORECASE)
_FOLIO_RE = re.compile(r"\b\d{3,}/\d{3,}\b")
_REFERENCIA_INICIAL_RE = re.compile(r"^\s*(?:\d{6,}|MBAN\w*|ahorro\b)", re.IGNORECASE)
_DIGITOS_LARGOS_RE = re.compile(r"\d{12,}")
_DEPOSITO_RE = re.compile(
    r"\b(?:DEPOSITO|ABONO|RECIBIDO|RECIBIDA|NOMINA|SPEI)\b", re.IGNORECASE
)


def _sin_acentos(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")


def _mes_abreviado(nombre: str) -> int | None:
    return MESES_ABREVIADOS.get(_sin_acentos(nombre).strip(".").lower())


def _periodo_del_estado(texto: str) -> tuple[int, int, bool]:
    """Año y mes final del periodo, y si el año lo dijo el documento.

    El estado imprime el año una sola vez, en el periodo ("del 26 de septiembre
    al 25 de octubre del 2026"); las filas solo traen "28 SEP". Sin ese año la
    fecha no se puede construir, y poner `date.today().year` es una suposicion:
    se marca `fecha_ambigua` para que la fila vaya a revision.

    El `mes > mes_fin` resuelve el corte que cruza el año: un periodo "del 26 de
    diciembre al 25 de enero del 2027" tiene las filas de diciembre en 2026.
    """
    cabecera = "\n".join(texto.splitlines()[:CABECERA_ESTADO_LINEAS])
    periodo = PERIODO_RE.search(cabecera)
    if periodo is not None:
        mes_fin = MESES_COMPLETOS.get(_sin_acentos(periodo.group(2)).lower())
        if mes_fin is not None:
            return int(periodo.group(3)), mes_fin, True
    anio = ANIO_RE.search(cabecera)
    if anio is not None:
        return int(anio.group(1)), 12, True
    return date.today().year, 12, False


def _fecha_de_abreviatura(
    linea: str, anio: int, mes_fin: int
) -> tuple[date | None, str, list[str]]:
    """Fecha de una linea "28 SEP CONCEPTO". No inventa dia ni mes."""
    encontrada = FECHA_MES_RE.match(linea)
    if encontrada is None:
        return None, linea, []
    mes = _mes_abreviado(encontrada.group(2))
    if mes is None:
        return None, linea, []
    anio_de_la_fila = anio - 1 if mes > mes_fin else anio
    try:
        fecha = date(anio_de_la_fila, mes, int(encontrada.group(1)))
    except ValueError:
        return None, linea, ["fecha_no_valida"]
    return fecha, encontrada.group(3), []


def _titular_del_estado(texto: str) -> str | None:
    """Nombre impreso bajo "MiCuenta", para no meterlo en cada concepto.

    Es una linea del encabezado de cada pagina; sin quitarla acaba dentro de la
    descripcion de los movimientos que cruzan un corte de pagina.
    """
    lineas = texto.splitlines()
    for posicion, linea in enumerate(lineas[:20]):
        if _sin_acentos(linea).strip().lower() == "micuenta":
            for siguiente in lineas[posicion + 1 : posicion + 4]:
                if siguiente.strip():
                    return siguiente.strip()
    return None


def _es_furniture_de_pagina(linea: str, titular: str | None) -> bool:
    """Encabezado, pie y numeracion de pagina, que no son movimientos.

    La linea `Página 5 de 12` importa de verdad: tiene dos numeros y, si no se
    descarta, puede tomarse como la linea de importe de un bloque.
    """
    limpia = linea.strip()
    if not limpia:
        return True
    if PAGINA_RE.search(limpia):
        return True
    if titular and limpia == titular:
        return True
    arriba = _sin_acentos(limpia).upper()
    return (
        re.match(r"^\d{6,}\s+\d{6}\.", limpia) is not None
        or arriba.startswith("SUC. ")
        or arriba.startswith("CENTRO DE ATENCION")
        or arriba.startswith("CIUDAD DE MEXICO:")
        or arriba.startswith("RESTO DEL PAIS:")
        or arriba.startswith("DETALLE DE OPERACIONES")
        or arriba.startswith("FECHA CONCEPTO")
        or "REPRESENTACION IMPRESA SIN VALIDEZ FISCAL" in arriba
    )


def _importes_de(
    linea: str, decimal_separator: str, thousands_separator: str
) -> list[Decimal]:
    valores: list[Decimal] = []
    for encontrado in IMPORTE_RE.finditer(linea):
        crudo = encontrado.group(1)
        if not _es_importe(crudo):
            continue
        try:
            valores.append(_a_decimal(crudo, decimal_separator, thousands_separator))
        except ValueError:
            continue
    return valores


def _concepto_de_linea(linea: str) -> str:
    """Linea sin folios, referencias ni importes. Lo que queda es el concepto."""
    if _DIGITOS_LARGOS_RE.search(linea):
        return ""
    texto = _DATO_NO_VERIFICADO_RE.sub(" ", linea)
    texto = _REF_CON_NUMERO_RE.sub(" ", texto)
    texto = _RASTREO_RE.sub(" ", texto)
    texto = _FOLIO_RE.sub(" ", texto)
    texto = _REFERENCIA_INICIAL_RE.sub(" ", texto)
    texto = IMPORTE_RE.sub(" ", texto)
    texto = re.sub(r"\s+", " ", texto).strip(" \t|;:-.,()/")
    return texto


def _parece_deposito(concepto: str) -> bool:
    return _DEPOSITO_RE.search(_sin_acentos(concepto).upper()) is not None


def _parece_estado_por_bloques(texto: str) -> bool:
    """El formato de fecha en letra, con saldo que corre por cada movimiento."""
    lineas = texto.splitlines()
    con_mes = sum(
        1
        for linea in lineas
        if (encontrada := FECHA_MES_RE.match(linea)) is not None
        and _mes_abreviado(encontrada.group(2)) is not None
    )
    cabecera = lineas[:CABECERA_ESTADO_LINEAS]
    hay_saldo_anterior = any(
        "SALDO ANTERIOR" in _sin_acentos(linea).upper() for linea in cabecera
    )
    hay_columnas = any(
        "RETIRO" in arriba and "DEPOSITO" in arriba and "SALDO" in arriba
        for arriba in (_sin_acentos(linea).upper() for linea in cabecera)
    )
    return con_mes >= 2 and (hay_saldo_anterior or hay_columnas)


def _bloques_del_estado(
    texto: str, anio: int, mes_fin: int, titular: str | None
) -> list[dict]:
    """Agrupa cada movimiento con todas sus lineas, aunque cruce una pagina."""
    bloques: list[dict] = []
    actual: dict | None = None
    for indice, linea in enumerate(texto.splitlines()):
        if _es_furniture_de_pagina(linea, titular):
            continue
        fecha, resto, motivos = _fecha_de_abreviatura(linea, anio, mes_fin)
        if fecha is None:
            if actual is not None:
                actual["lineas"].append(linea)
            continue
        if actual is not None:
            bloques.append(actual)
        actual = {
            "indice": indice,
            "fecha": fecha,
            "resto": resto,
            "motivos": motivos,
            "lineas": [],
        }
    if actual is not None:
        bloques.append(actual)
    return bloques


def _parsear_por_bloques(
    texto: str,
    *,
    fuente: str,
    decimal_separator: str,
    thousands_separator: str,
) -> list[FilaPropuesta]:
    base = Decimal("1.0000") if fuente == "pdf_texto" else Decimal("0.6500")
    anio, mes_fin, anio_confiable = _periodo_del_estado(texto)
    titular = _titular_del_estado(texto)
    filas: list[FilaPropuesta] = []
    saldo_anterior: Decimal | None = None

    for bloque in _bloques_del_estado(texto, anio, mes_fin, titular):
        if len(filas) >= MAX_FILAS:
            break
        motivos = list(bloque["motivos"])
        if not anio_confiable:
            motivos.append("fecha_ambigua")
        lineas = bloque["lineas"]

        completo = " ".join([bloque["resto"], *lineas])
        if "SALDO ANTERIOR" in _sin_acentos(completo).upper():
            importes = _importes_de(
                bloque["resto"], decimal_separator, thousands_separator
            )
            if importes:
                saldo_anterior = importes[-1].quantize(
                    CENTAVO, rounding=ROUND_HALF_UP
                )
            continue

        posicion_importe: int | None = None
        for posicion in range(len(lineas) - 1, -1, -1):
            if len(_importes_de(lineas[posicion], decimal_separator, thousands_separator)) >= 2:
                posicion_importe = posicion
                break

        limite_concepto = (
            posicion_importe if posicion_importe is not None else len(lineas) - 1
        )
        partes: list[str] = []
        for linea in [bloque["resto"], *lineas[: limite_concepto + 1]]:
            limpia = _concepto_de_linea(linea)
            if not limpia:
                continue
            partes.append(limpia)
            if len(partes) >= 8:
                break
        descripcion = re.sub(r"\s+", " ", " ".join(partes)).strip()[:500]
        if not descripcion:
            descripcion = "MOVIMIENTO SIN CONCEPTO"
            motivos.append("concepto_no_leido")

        if posicion_importe is None:
            importes = (
                _importes_de(lineas[-1], decimal_separator, thousands_separator)
                if lineas
                else []
            )
            if not importes:
                motivos.append("importe_no_leido")
                continue
            leido = importes[-1].quantize(CENTAVO, rounding=ROUND_HALF_UP)
            if saldo_anterior is not None and leido == saldo_anterior:
                # Renglon informativo: el estado lo imprime pero el saldo no se
                # movio (por ejemplo "CA CA" de un cargo que no se aplico).
                continue
            sentido = 1 if _parece_deposito(descripcion) else -1
            amount = (Decimal(sentido) * importes[-1]).quantize(
                CENTAVO, rounding=ROUND_HALF_UP
            )
            saldo = None
            motivos.append("saldo_no_leido")
        else:
            valores = _importes_de(
                lineas[posicion_importe], decimal_separator, thousands_separator
            )
            saldo = valores[-1].quantize(CENTAVO, rounding=ROUND_HALF_UP)
            candidatos = [valor for valor in valores[:-1] if valor > 0]
            if not candidatos:
                motivos.append("importe_no_leido")
                continue

            elegido: Decimal | None = None
            sentido = 0
            if saldo_anterior is not None:
                for candidato in candidatos:
                    if (
                        saldo_anterior + candidato
                    ).quantize(CENTAVO, rounding=ROUND_HALF_UP) == saldo:
                        elegido, sentido = candidato, 1
                        break
                    if (
                        saldo_anterior - candidato
                    ).quantize(CENTAVO, rounding=ROUND_HALF_UP) == saldo:
                        elegido, sentido = candidato, -1
                        break
                if elegido is None:
                    if saldo == saldo_anterior:
                        # El saldo no se movio: no hay movimiento que importar.
                        continue
                    diferencia = abs(saldo - saldo_anterior)
                    elegido = min(candidatos, key=lambda valor: abs(valor - diferencia))
                    sentido = -1 if saldo < saldo_anterior else 1
                    motivos.append("saldo_no_cuadra")
            else:
                elegido = candidatos[0]
                sentido = 1 if _parece_deposito(descripcion) else -1
                motivos.append("saldo_anterior_no_leido")
            amount = (Decimal(sentido) * elegido).quantize(
                CENTAVO, rounding=ROUND_HALF_UP
            )

        confianza = base
        for motivo, castigo in (
            ("fecha_ambigua", Decimal("0.1500")),
            ("concepto_no_leido", Decimal("0.2000")),
            ("saldo_no_leido", Decimal("0.2000")),
            ("saldo_anterior_no_leido", Decimal("0.3000")),
            ("saldo_no_cuadra", Decimal("0.3000")),
        ):
            if motivo in motivos:
                confianza -= castigo
        confianza = max(confianza, Decimal("0.0000"))

        filas.append(
            FilaPropuesta(
                indice=bloque["indice"],
                transaction_date=bloque["fecha"],
                amount=amount,
                description=descripcion,
                reference=None,
                saldo=saldo,
                confianza=confianza,
                motivos=motivos,
                requiere_revision=bool(motivos) or confianza < Decimal("0.9000"),
            )
        )
        if saldo is not None:
            saldo_anterior = saldo

    return filas


def parsear_filas(
    texto: str,
    *,
    fuente: str,
    decimal_separator: str = ",",
    thousands_separator: str = ".",
) -> list[FilaPropuesta]:
    """Convierte lineas del estado en propuestas. Sin escribir en la base."""
    if _parece_estado_por_bloques(texto):
        return _parsear_por_bloques(
            texto,
            fuente=fuente,
            decimal_separator=decimal_separator,
            thousands_separator=thousands_separator,
        )

    base = Decimal("1.0000") if fuente == "pdf_texto" else Decimal("0.6500")
    filas: list[FilaPropuesta] = []
    saldo_anterior: Decimal | None = None

    for indice, linea_cruda in enumerate(texto.splitlines()):
        if len(filas) >= MAX_FILAS:
            break
        fecha, resto, motivos = _fecha_y_resto(linea_cruda)
        if fecha is None:
            continue

        importes = [
            m.group(1)
            for m in IMPORTE_RE.finditer(resto)
            if _es_importe(m.group(1))
        ]
        if not importes:
            motivos.append("importe_no_leido")
            continue

        try:
            amount = _a_decimal(importes[0], decimal_separator, thousands_separator)
            saldo = None
            if len(importes) > 1:
                saldo = _a_decimal(
                    importes[1], decimal_separator, thousands_separator
                ).quantize(CENTAVO, rounding=ROUND_HALF_UP)
        except ValueError:
            motivos.append("importe_no_leido")
            continue

        descripcion = IMPORTE_RE.sub(" ", resto).strip(" \t|;:-")
        descripcion = re.sub(r"\s+", " ", descripcion).strip()
        if not descripcion:
            descripcion = "MOVIMIENTO SIN CONCEPTO"
            motivos.append("concepto_no_leido")

        if saldo is not None and saldo_anterior is not None:
            if (saldo_anterior + amount).quantize(CENTAVO) != saldo:
                motivos.append("saldo_no_cuadra")

        confianza = base
        if "fecha_ambigua" in motivos:
            confianza -= Decimal("0.1500")
        if "concepto_no_leido" in motivos:
            confianza -= Decimal("0.2000")
        if "saldo_no_cuadra" in motivos:
            confianza -= Decimal("0.3000")
        confianza = max(confianza, Decimal("0.0000"))

        filas.append(
            FilaPropuesta(
                indice=indice,
                transaction_date=fecha,
                amount=amount.quantize(CENTAVO, rounding=ROUND_HALF_UP),
                description=descripcion[:500],
                reference=None,
                saldo=saldo,
                confianza=confianza,
                motivos=motivos,
                requiere_revision=bool(motivos) or confianza < Decimal("0.9000"),
            )
        )
        if saldo is not None:
            saldo_anterior = saldo

    return filas


def _es_importe(texto: str) -> bool:
    """Un importe lleva centavos o es un entero de hasta 6 cifras."""
    limpio = re.sub(r"[^0-9]", "", texto.lstrip("+-"))
    if "." in texto or "," in texto:
        return True
    return 0 < len(limpio) <= 6


def huella_de(company_id: UUID, fila) -> str:
    """Huella del movimiento, no de los bytes del documento."""
    concepto = re.sub(r"\W+", "", (fila.description or "").upper())
    crudo = f"{company_id}|{fila.transaction_date.isoformat()}|{fila.amount}|{concepto}"
    return hashlib.sha256(crudo.encode("utf-8")).hexdigest()


def _firmar(cuerpo: dict) -> str:
    crudo = json.dumps(cuerpo, sort_keys=True, default=str).encode("utf-8")
    datos = base64.urlsafe_b64encode(crudo).decode("ascii").rstrip("=")
    firma = hmac.new(
        settings.SECRET_KEY.encode("utf-8"), datos.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{datos}.{firma}"


def _verificar(token: str) -> dict:
    try:
        datos, firma = token.rsplit(".", 1)
        esperada = hmac.new(
            settings.SECRET_KEY.encode("utf-8"), datos.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(firma, esperada):
            raise TokenPreviewInvalido("El preview no es valido")
        relleno = "=" * (-len(datos) % 4)
        cuerpo = json.loads(base64.urlsafe_b64decode(datos + relleno))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TokenPreviewInvalido("El preview no es valido") from exc
    if float(cuerpo.get("emitido_en", 0)) + PREVIEW_VIDA_SEGUNDOS < time.time():
        raise TokenPreviewInvalido("El preview caduco; vuelva a leer el documento")
    return cuerpo


def emitir_token(
    *,
    company_id: UUID,
    cuenta_id: UUID,
    coincidencia_cuenta: str,
    documento_sha256: str,
    fuente: str,
    filas: list[FilaPropuesta],
) -> str:
    """Firma lo que la persona no puede cambiar: procedencia y destino."""
    return _firmar(
        {
            "emitido_en": time.time(),
            "company_id": str(company_id),
            "cuenta_id": str(cuenta_id),
            "coincidencia_cuenta": coincidencia_cuenta,
            "documento_sha256": documento_sha256,
            "fuente": fuente,
            "filas": [
                {
                    "indice": f.indice,
                    "transaction_date": f.transaction_date.isoformat(),
                    "amount": str(f.amount),
                    "description": f.description,
                    "reference": f.reference,
                    "confianza": str(f.confianza),
                }
                for f in filas
            ],
        }
    )


def filas_del_token(
    token: str, company_id: UUID
) -> tuple[UUID, str, str, str, dict[int, dict]]:
    """`(cuenta, coincidencia, hash, fuente, filas)` tras comprobar firma y empresa.

    La cuenta NO se recibe del cliente: sale del token. La empresa del token
    tiene que coincidir con la peticion, o un preview de la empresa A se podria
    confirmar en la B con el mismo token.
    """
    cuerpo = _verificar(token)
    if cuerpo.get("company_id") != str(company_id):
        raise TokenPreviewInvalido("El preview no corresponde a esta empresa")
    try:
        cuenta_id = UUID(str(cuerpo.get("cuenta_id", "")))
    except ValueError as exc:
        raise TokenPreviewInvalido("El preview no nombra una cuenta valida") from exc
    filas = {
        int(f["indice"]): {
            "transaction_date": date.fromisoformat(f["transaction_date"]),
            "amount": Decimal(f["amount"]),
            "description": f["description"],
            "reference": f.get("reference"),
            "confianza": Decimal(f["confianza"]),
        }
        for f in cuerpo.get("filas", [])
    }
    return (
        cuenta_id,
        str(cuerpo.get("coincidencia_cuenta", "")),
        str(cuerpo.get("documento_sha256", "")),
        str(cuerpo.get("fuente", "")),
        filas,
    )
