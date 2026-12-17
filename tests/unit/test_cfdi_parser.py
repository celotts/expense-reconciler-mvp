from datetime import date
from decimal import Decimal

import pytest

from app.services.cfdi_parser import CFDIParseError, parse_cfdi_xml

CFDI_VALIDO = b"""<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"
                  xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
                  Version="4.0"
                  Folio="A1024"
                  Fecha="2026-11-15T14:30:00"
                  FormaPago="03"
                  SubTotal="1000.00"
                  Moneda="MXN"
                  Total="1160.00"
                  MetodoPago="PUE">
  <cfdi:Emisor Rfc="AAA010101AAA" Nombre="PROVEEDOR DEMO SA DE CV" RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="BBB020202BBB" Nombre="MI EMPRESA SA" UsoCFDI="G03"/>
  <cfdi:Conceptos>
    <cfdi:Concepto ClaveProdServ="43231500"
                   Cantidad="2"
                   Descripcion="Licencia de software"
                   ValorUnitario="500.00"
                   Importe="1000.00"/>
  </cfdi:Conceptos>
  <cfdi:Impuestos TotalImpuestosTrasladados="160.00">
    <cfdi:Traslados>
      <cfdi:Traslado Base="1000.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="160.00"/>
    </cfdi:Traslados>
  </cfdi:Impuestos>
  <cfdi:Complemento>
    <tfd:TimbreFiscalDigital Version="1.1"
                             UUID="550e8400-e29b-41d4-a716-446655440000"
                             FechaTimbrado="2026-11-15T14:31:00"/>
  </cfdi:Complemento>
</cfdi:Comprobante>
"""


def test_parse_cfdi_valido():
    data = parse_cfdi_xml(CFDI_VALIDO)
    assert data.uuid == "550E8400-E29B-41D4-A716-446655440000"
    assert data.rfc_emisor == "AAA010101AAA"
    assert data.nombre_emisor == "PROVEEDOR DEMO SA DE CV"
    assert data.regimen_fiscal == "601"
    assert data.rfc_receptor == "BBB020202BBB"
    assert data.uso_cfdi == "G03"
    assert data.metodo_pago == "PUE"
    assert data.forma_pago == "03"
    assert data.folio == "A1024"
    assert data.fecha == date(2026, 11, 15)
    assert data.subtotal == Decimal("1000.00")
    assert data.iva == Decimal("160.00")
    assert data.ieps == Decimal("0.00")
    assert data.retenciones == Decimal("0.00")
    assert data.total == Decimal("1160.00")
    assert len(data.conceptos) == 1
    assert data.conceptos[0].clave_prod_serv == "43231500"
    assert data.conceptos[0].importe == Decimal("1000.00")


def test_rechaza_xml_malformado():
    with pytest.raises(CFDIParseError, match="XML malformado"):
        parse_cfdi_xml(b"<cfdi:Comprobante><sin_cierre>")


def test_rechaza_xxe():
    xxe_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE foo [
      <!ENTITY xxe SYSTEM "file:///etc/passwd">
    ]>
    <cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Version="4.0">
      <cfdi:Emisor Rfc="&xxe;"/>
    </cfdi:Comprobante>
    """
    with pytest.raises(CFDIParseError, match="seguridad"):
        parse_cfdi_xml(xxe_payload)


def test_rechaza_xml_vacio():
    with pytest.raises(CFDIParseError, match="vacío"):
        parse_cfdi_xml(b"   ")
