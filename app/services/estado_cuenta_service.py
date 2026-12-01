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
from datetime import date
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


def parsear_filas(
    texto: str,
    *,
    fuente: str,
    decimal_separator: str = ",",
    thousands_separator: str = ".",
) -> list[FilaPropuesta]:
    """Convierte lineas del estado en propuestas. Sin escribir en la base."""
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
