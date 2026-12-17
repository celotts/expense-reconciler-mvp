"""Parser seguro y determinista para comprobantes fiscales CFDI 4.0 (XML).

Usa `defusedxml.ElementTree` para bloquear ataques XXE (XML External Entity) y
Billion Laughs, y `Decimal` para todos los importes monetarios.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import Element

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as DefusedET

CFDI_NS = "http://www.sat.gob.mx/cfd/4"
TFD_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"

_IMPUESTO_IVA = "002"
_IMPUESTO_IEPS = "003"


class CFDIParseError(ValueError):
    """El XML no es un CFDI 4.0 válido o fue rechazado por seguridad."""


@dataclass(frozen=True)
class ConceptoCFDI:
    """Línea de concepto dentro de un CFDI 4.0."""

    clave_prod_serv: str | None
    descripcion: str
    cantidad: Decimal
    valor_unitario: Decimal
    importe: Decimal


@dataclass(frozen=True)
class CFDIData:
    """Datos fiscales y monetarios extraídos de un CFDI 4.0."""

    uuid: str | None
    rfc_emisor: str
    nombre_emisor: str | None
    regimen_fiscal: str | None
    rfc_receptor: str
    uso_cfdi: str | None
    metodo_pago: str | None
    forma_pago: str | None
    fecha: date
    subtotal: Decimal
    iva: Decimal
    ieps: Decimal
    retenciones: Decimal
    total: Decimal
    folio: str | None = None
    moneda: str = "MXN"
    conceptos: list[ConceptoCFDI] = field(default_factory=list)


def _a_decimal(valor: str | None, default: Decimal = Decimal("0.00")) -> Decimal:
    if valor is None or not valor.strip():
        return default
    try:
        return Decimal(valor.strip())
    except InvalidOperation as exc:
        raise CFDIParseError(f"Importe decimal inválido en CFDI: {valor!r}") from exc


def _a_fecha(valor: str | None) -> date:
    if not valor or not valor.strip():
        raise CFDIParseError("El CFDI no contiene el atributo Fecha.")
    texto = valor.strip()
    try:
        return datetime.fromisoformat(texto).date()
    except ValueError:
        try:
            return date.fromisoformat(texto[:10])
        except ValueError as exc:
            raise CFDIParseError(f"Fecha inválida en CFDI: {valor!r}") from exc


def _extraer_impuestos(root: Element, ns: dict[str, str]) -> tuple[Decimal, Decimal, Decimal]:
    """Devuelve `(iva, ieps, retenciones)` del nodo global `cfdi:Impuestos`."""
    iva = Decimal("0.00")
    ieps = Decimal("0.00")
    retenciones = Decimal("0.00")

    impuestos = root.find("cfdi:Impuestos", ns)
    if impuestos is None:
        return iva, ieps, retenciones

    traslados = impuestos.find("cfdi:Traslados", ns)
    if traslados is not None:
        for traslado in traslados.findall("cfdi:Traslado", ns):
            impuesto = (traslado.attrib.get("Impuesto") or "").strip()
            importe = _a_decimal(traslado.attrib.get("Importe"))
            if impuesto == _IMPUESTO_IVA:
                iva += importe
            elif impuesto == _IMPUESTO_IEPS:
                ieps += importe

    rets = impuestos.find("cfdi:Retenciones", ns)
    if rets is not None:
        for ret in rets.findall("cfdi:Retencion", ns):
            retenciones += _a_decimal(ret.attrib.get("Importe"))

    return iva, ieps, retenciones


def _extraer_uuid(root: Element, ns: dict[str, str]) -> str | None:
    complemento = root.find("cfdi:Complemento", ns)
    if complemento is None:
        return None
    tfd = complemento.find("tfd:TimbreFiscalDigital", ns)
    if tfd is None:
        return None
    uuid_val = (tfd.attrib.get("UUID") or "").strip().upper()
    return uuid_val or None


def _extraer_conceptos(root: Element, ns: dict[str, str]) -> list[ConceptoCFDI]:
    conceptos_node = root.find("cfdi:Conceptos", ns)
    if conceptos_node is None:
        return []
    resultado: list[ConceptoCFDI] = []
    for item in conceptos_node.findall("cfdi:Concepto", ns):
        resultado.append(
            ConceptoCFDI(
                clave_prod_serv=(item.attrib.get("ClaveProdServ") or "").strip() or None,
                descripcion=(item.attrib.get("Descripcion") or "").strip(),
                cantidad=_a_decimal(item.attrib.get("Cantidad"), Decimal("1")),
                valor_unitario=_a_decimal(item.attrib.get("ValorUnitario")),
                importe=_a_decimal(item.attrib.get("Importe")),
            )
        )
    return resultado


def parse_cfdi_xml(xml_bytes: bytes) -> CFDIData:
    """Parsea los bytes de un XML CFDI 4.0 de forma segura.

    Lanza `CFDIParseError` ante XML malformado, intentos de XXE/entidades
    externas, versión distinta de 4.0 o ausencia de nodos obligatorios.
    """
    if not xml_bytes or not xml_bytes.strip():
        raise CFDIParseError("El archivo XML está vacío.")

    try:
        root = DefusedET.fromstring(xml_bytes)
    except DefusedXmlException as exc:
        raise CFDIParseError(f"XML rechazado por seguridad (XXE/entidades): {exc}") from exc
    except Exception as exc:
        raise CFDIParseError(f"XML malformado: {exc}") from exc

    version = (root.attrib.get("Version") or "").strip()
    if version != "4.0":
        raise CFDIParseError(f"Versión de CFDI no soportada: {version!r}. Se requiere 4.0.")

    ns = {"cfdi": CFDI_NS, "tfd": TFD_NS}

    emisor = root.find("cfdi:Emisor", ns)
    receptor = root.find("cfdi:Receptor", ns)
    if emisor is None or receptor is None:
        raise CFDIParseError("El CFDI no contiene nodos Emisor o Receptor.")

    rfc_emisor = (emisor.attrib.get("Rfc") or "").strip().upper()
    rfc_receptor = (receptor.attrib.get("Rfc") or "").strip().upper()
    if not rfc_emisor or not rfc_receptor:
        raise CFDIParseError("El CFDI no contiene RFC de Emisor o Receptor.")

    iva, ieps, retenciones = _extraer_impuestos(root, ns)

    return CFDIData(
        uuid=_extraer_uuid(root, ns),
        rfc_emisor=rfc_emisor,
        nombre_emisor=(emisor.attrib.get("Nombre") or "").strip() or None,
        regimen_fiscal=(emisor.attrib.get("RegimenFiscal") or "").strip() or None,
        rfc_receptor=rfc_receptor,
        uso_cfdi=(receptor.attrib.get("UsoCFDI") or "").strip() or None,
        metodo_pago=(root.attrib.get("MetodoPago") or "").strip().upper() or None,
        forma_pago=(root.attrib.get("FormaPago") or "").strip() or None,
        fecha=_a_fecha(root.attrib.get("Fecha")),
        subtotal=_a_decimal(root.attrib.get("SubTotal")),
        iva=iva,
        ieps=ieps,
        retenciones=retenciones,
        total=_a_decimal(root.attrib.get("Total")),
        folio=(root.attrib.get("Folio") or "").strip() or None,
        moneda=(root.attrib.get("Moneda") or "MXN").strip().upper(),
        conceptos=_extraer_conceptos(root, ns),
    )
