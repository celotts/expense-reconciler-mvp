"""El XML con firma de CFDI se lee con el parser fiscal, no con OCR ni modelo.

Lo que se fija aqui es la decision de la cascada, no la del parser (que tiene su
propio archivo): un CFDI 4.0 valido se mapea completo, con `confidence=1.0` y
`confidence_source=XML`, y no se le pide nada a un lector probabilistico. Un XML
que no es CFDI se degrada a la cascada de texto sin perder el origen.

El valor de estos tests es que fallan si alguien vuelve a mandar el XML por la
ruta generica: ahi el total sale de un regex o de un modelo, no del atributo
`Total` que el emisor declaro.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.enums import ConfidenceSource
from app.services.ai_extractor import ExtractedInvoice
from app.services.capture import capture_ticket

CFDI_CON_IEPS = b"""<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"
                  xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
                  Version="4.0"
                  Folio="F-2026-001"
                  Fecha="2026-11-15T14:30:00"
                  FormaPago="03"
                  SubTotal="1000.00"
                  Moneda="MXN"
                  Total="1260.00"
                  MetodoPago="PUE">
  <cfdi:Emisor Rfc="AAA010101AAA" Nombre="ESTACION DE SERVICIO DEMO SA DE CV" RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="BBB020202BBB" Nombre="MI EMPRESA SA" UsoCFDI="G03"/>
  <cfdi:Conceptos>
    <cfdi:Concepto ClaveProdServ="15101514"
                   Cantidad="40.000"
                   Descripcion="Gasolina Premium"
                   ValorUnitario="20.00"
                   Importe="800.00"/>
    <cfdi:Concepto ClaveProdServ="43231500"
                   Cantidad="2"
                   Descripcion="Licencia de software"
                   ValorUnitario="100.00"
                   Importe="200.00"/>
  </cfdi:Conceptos>
  <cfdi:Impuestos TotalImpuestosTrasladados="260.00">
    <cfdi:Traslados>
      <cfdi:Traslado Base="1000.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="160.00"/>
      <cfdi:Traslado Base="1000.00" Impuesto="003" TipoFactor="Tasa" TasaOCuota="0.100000" Importe="100.00"/>
    </cfdi:Traslados>
  </cfdi:Impuestos>
  <cfdi:Complemento>
    <tfd:TimbreFiscalDigital Version="1.1"
                             UUID="550e8400-e29b-41d4-a716-446655440000"
                             FechaTimbrado="2026-11-15T14:31:00"/>
  </cfdi:Complemento>
</cfdi:Comprobante>
"""


class Espia:
    """Extractor que apunta si alguien le hablo. Aqui no deberia pasar nunca."""

    def __init__(self) -> None:
        self.llamadas: list[str] = []

    async def imagen(self, datos: bytes) -> ExtractedInvoice:
        self.llamadas.append("imagen")
        return ExtractedInvoice(provider_name="EL MODELO", total=Decimal("1.00"))

    async def texto(self, texto: str) -> ExtractedInvoice:
        self.llamadas.append("texto")
        return ExtractedInvoice(provider_name="EL MODELO", total=Decimal("1.00"))

    def ocr(self, datos: bytes):
        self.llamadas.append("ocr")
        raise AssertionError("un CFDI no pasa por OCR")


class TestUnCFDINoSeLeeConModelo:

    async def test_mapea_los_campos_fiscales(self):
        espia = Espia()
        resultado = await capture_ticket(
            CFDI_CON_IEPS,
            "xml",
            extract_from_text=espia.texto,
            extract_from_image=espia.imagen,
            ocr_reader=espia.ocr,
        )

        assert espia.llamadas == [], "un CFDI valido no toca OCR ni modelo"
        assert resultado.confidence_source is ConfidenceSource.XML
        assert resultado.confidence == 1.0

        assert resultado.provider_name == "ESTACION DE SERVICIO DEMO SA DE CV"
        assert resultado.provider_tax_id == "AAA010101AAA"
        assert resultado.total_amount == Decimal("1260.00")
        assert resultado.subtotal == Decimal("1000.00")
        assert resultado.tax_amount == Decimal("160.00")
        assert resultado.ieps_amount == Decimal("100.00")
        assert resultado.expense_date == date(2026, 11, 15)
        assert resultado.folio == "F-2026-001"
        assert resultado.metodo_pago == "PUE"

    async def test_las_lineas_llegan_con_la_forma_que_el_inventario_lee(self):
        resultado = await capture_ticket(CFDI_CON_IEPS, "xml")

        assert resultado.items is not None
        assert len(resultado.items) == 2
        primera = resultado.items[0]
        assert primera["description"] == "Gasolina Premium"
        assert primera["quantity"] == Decimal("40.000")
        assert primera["unit_price"] == Decimal("20.00")
        assert primera["total"] == Decimal("800.00")
        # La clave se conserva porque la deducibilidad de combustible se decide
        # por ella, no por el texto de la descripcion.
        assert primera["clave_prod_serv"] == "15101514"

    async def test_sin_nombre_de_emisor_el_rfc_identifica_al_proveedor(self):
        xml = CFDI_CON_IEPS.replace(
            b' Nombre="ESTACION DE SERVICIO DEMO SA DE CV"', b""
        )
        resultado = await capture_ticket(xml, "xml")

        assert resultado.provider_name == "AAA010101AAA"
        assert resultado.provider_tax_id == "AAA010101AAA"

    async def test_un_cfdi_sin_ieps_no_inventa_cero_en_el_campo(self):
        xml = CFDI_CON_IEPS.replace(
            b'      <cfdi:Traslado Base="1000.00" Impuesto="003" TipoFactor="Tasa" TasaOCuota="0.100000" Importe="100.00"/>\n',
            b"",
        ).replace(b'Total="1260.00"', b'Total="1160.00"')
        resultado = await capture_ticket(xml, "xml")

        assert resultado.ieps_amount is None
        assert resultado.tax_amount == Decimal("160.00")


class TestUnXMLQueNoEsCFDISeDegrada:

    async def test_xml_malformado_no_tumba_la_captura(self):
        espia = Espia()
        resultado = await capture_ticket(
            b"<cfdi:Comprobante><sin_cierre>",
            "xml",
            extract_from_text=espia.texto,
        )

        # No se pierde el archivo: cae a la cascada de texto y el modelo mira el
        # XML crudo, que es lo que pasaba antes de esta ruta. El origen es `llm`
        # porque fue el modelo quien leyo, no el parser fiscal.
        assert resultado.provider_name == "EL MODELO"
        assert resultado.confidence_source is ConfidenceSource.LLM

    async def test_un_xml_que_no_es_cfdi_pasa_a_la_cascada_de_texto(self):
        espia = Espia()
        resultado = await capture_ticket(
            b"<?xml version='1.0'?><nota><total>500.00</total></nota>",
            "xml",
            extract_from_text=espia.texto,
        )

        assert espia.llamadas == ["texto"]
        assert resultado.provider_name == "EL MODELO"

    async def test_una_version_vieja_de_cfdi_cae_a_texto(self):
        xml = CFDI_CON_IEPS.replace(b'Version="4.0"', b'Version="3.3"')
        espia = Espia()
        resultado = await capture_ticket(
            xml, "xml", extract_from_text=espia.texto
        )

        assert espia.llamadas == ["texto"]
        assert resultado.total_amount == Decimal("1.00")
