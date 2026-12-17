"""El lector de estados propone, no escribe, y no acepta banco ajeno.

Cada defensa se prueba por el motivo correcto: un token alterado tiene que
morir por la firma, no porque falte un campo; una cuenta que no aparece en el
documento tiene que morir por la cuenta, no porque el PDF no se leyó.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.models.banco import BancoModel, CuentaBancariaModel
from app.schemas.estado_cuenta import FilaPropuesta
from app.services import bancos_service, estado_cuenta_service as lector

PDF_TEXTO = """BBVA BANCOMER
ESTADO DE CUENTA - CUENTA 0123456789
FECHA       CONCEPTO                 IMPORTES        SALDO
05/10/2026  FARMACIA GUADALUPE        -89.50      2,000.00
06/10/2026  PANADERIA CENTRO         -250.00      1,750.00
"""


class TestLecturaDeFilas:
    def test_pdf_con_texto_le_float_y_comprueba_el_saldo(self):
        filas = lector.parsear_filas(
            PDF_TEXTO, fuente="pdf_texto", decimal_separator=".", thousands_separator=","
        )
        assert len(filas) == 2
        assert filas[0].transaction_date == date(2026, 10, 5)
        assert filas[0].amount == Decimal("-89.50")
        assert filas[0].description == "FARMACIA GUADALUPE"
        assert filas[0].saldo == Decimal("2000.00")
        assert filas[0].confianza == Decimal("1.0000")
        assert filas[0].motivos == []
        assert filas[1].saldo == Decimal("1750.00")
        assert all(not f.requiere_revision for f in filas)

    def test_saldo_que_no_cuadra_baja_la_confianza_pero_no_corride_el_importe(self):
        texto = PDF_TEXTO.replace("1,750.00", "1,600.00")
        filas = lector.parsear_filas(
            texto, fuente="pdf_texto", decimal_separator=".", thousands_separator=","
        )
        assert filas[1].amount == Decimal("-250.00")
        assert "saldo_no_cuadra" in filas[1].motivos
        assert filas[1].confianza < Decimal("1.0000")
        assert filas[1].requiere_revision is True

    def test_ocr_nunca_empieza_con_confianza_de_texto_digital(self):
        filas = lector.parsear_filas(
            PDF_TEXTO, fuente="ocr", decimal_separator=".", thousands_separator=","
        )
        assert all(f.confianza < Decimal("0.9000") for f in filas)
        assert all(f.requiere_revision for f in filas)

    def test_fecha_ambigua_se_marca(self):
        texto = PDF_TEXTO.replace("05/10/2026", "05/10/26")
        filas = lector.parsear_filas(
            texto, fuente="pdf_texto", decimal_separator=".", thousands_separator=","
        )
        assert filas[0].transaction_date == date(2026, 10, 5)
        assert "fecha_ambigua" in filas[0].motivos

    def test_folio_largo_no_se_toma_como_importe(self):
        texto = "BBVA\n05/10/2026 1234567890123 MOVIMIENTO  -50.00\n"
        filas = lector.parsear_filas(texto, fuente="ocr")
        assert len(filas) == 1
        assert filas[0].amount == Decimal("-50.00")


class TestIdentidadDelDocumento:
    def test_banco_registrado_se_reconoce_por_alias(self):
        banco = BancoModel(nombre="BBVA", alias="BBVA BANCOMER|BBVA")
        assert bancos_service.detectar_banco("ESTADO BBVA BANCOMER SA", [banco]) is banco

    def test_banco_no_registrado_no_se_acepta(self):
        banco = BancoModel(nombre="BBVA", alias="BBVA BANCOMER")
        assert bancos_service.detectar_banco("ESTADO BANCO FANTASMA SA", [banco]) is None

    def test_dos_bancos_en_la_cabecera_no_resuelven_la_identidad(self):
        bbva = BancoModel(nombre="BBVA", alias="BBVA")
        banorte = BancoModel(nombre="Banorte", alias="BANORTE")
        assert bancos_service.detectar_banco("BBVA BANORTE", [bbva, banorte]) is None

    def test_la_lista_completa_distingue_ninguno_de_varios(self):
        """El endpoint necesita saber cuantos nombra: 0 y 2 piden acciones opuestas."""
        bbva = BancoModel(nombre="BBVA", alias="BBVA")
        banorte = BancoModel(nombre="Banorte", alias="BANORTE")
        assert bancos_service.bancos_mencionados("BANCO FANTASMA", [bbva, banorte]) == []
        assert bancos_service.bancos_mencionados("BBVA BANORTE", [bbva, banorte]) == [
            bbva,
            banorte,
        ]

    def test_un_banco_de_baja_sigue_mencionado_para_poder_decirlo(self):
        """La deteccion con inactivos es lo que permite decir "reactívelo"."""
        banamex = BancoModel(nombre="Banamex", alias="Banamex", activo=False)
        assert bancos_service.bancos_mencionados("MiCuenta Banamex", [banamex]) == [
            banamex
        ]

    def test_el_banco_se_lee_tambien_en_la_letra_pequena(self):
        """Medido en un estado real: BBVA en la fila 36, no en la 1."""
        banco = BancoModel(nombre="BBVA", alias="BBVA")
        lineas = ["ESTADO DE CUENTA", "CUENTA 0123456789"]
        lineas += [f"NOTA {i}" for i in range(33)]
        lineas.append("Si recibes tu nomina en MiCuenta BBVA no pagas comision")
        assert len(lineas) == 36
        assert (
            bancos_service.detectar_banco(lector.cabecera_para_banco("\n".join(lineas)), [banco])
            is banco
        )

    def test_la_ventana_del_banco_no_es_la_ventana_de_la_cuenta(self):
        """Un precio suelto en la letra pequena no inventa un ultimos 4."""
        assert lector.CABECERA_LINEAS == 30
        assert lector.BANCO_CABECERA_LINEAS > lector.CABECERA_LINEAS
        banco = BancoModel(id=uuid4(), nombre="BBVA", alias="BBVA")
        cuenta = CuentaBancariaModel(
            id=uuid4(), banco_id=banco.id, alias="Principal", ultimos4="5634"
        )
        texto = "\n".join([f"LINEA {i}" for i in range(35)] + ["PRECIO 5,634"])
        candidatos, _ = lector.candidatos_de_documento(
            banco=banco, cuentas=[cuenta], texto=texto
        )
        assert candidatos == []

    def test_cuenta_completa_y_solo_ultimos4(self):
        cuenta = CuentaBancariaModel(
            alias="Principal", numero_cuenta="0123456789", ultimos4="6789"
        )
        assert bancos_service.verificar_cuenta("CUENTA 0123456789", cuenta) == "completa"
        assert bancos_service.verificar_cuenta("CUENTA TERMINA 6789", cuenta) == "ultimos4"
        assert bancos_service.verificar_cuenta("CUENTA TERMINA 1234", cuenta) is None

    def test_el_servidor_propone_la_cuenta_del_catalogo(self):
        banco = BancoModel(id=uuid4(), nombre="BBVA", alias="BBVA")
        cuenta = CuentaBancariaModel(
            id=uuid4(),
            banco_id=banco.id,
            alias="Principal",
            numero_cuenta="0123456789",
            ultimos4="6789",
        )
        candidatos, detectada = lector.candidatos_de_documento(
            banco=banco, cuentas=[cuenta], texto=PDF_TEXTO
        )
        assert [c.cuenta_id for c in candidatos] == [cuenta.id]
        assert candidatos[0].coincidencia == "numero_completo"
        assert candidatos[0].cuenta_numero_masked == "******6789"
        assert "0123456789" not in candidatos[0].model_dump_json()
        assert detectada == "6789"

    def test_numero_dentro_de_un_folio_largo_no_es_coincidencia_fuerte(self):
        banco = BancoModel(id=uuid4(), nombre="BBVA", alias="BBVA")
        cuenta = CuentaBancariaModel(
            id=uuid4(),
            banco_id=banco.id,
            alias="Principal",
            numero_cuenta="0123456789",
            ultimos4="6789",
        )
        texto = PDF_TEXTO.replace(
            "CUENTA 0123456789", "FOLIO 9901234567891234"
        )
        candidatos, _ = lector.candidatos_de_documento(
            banco=banco, cuentas=[cuenta], texto=texto
        )
        assert candidatos == []

    def test_documento_sin_digitos_de_cuenta_no_propone_nada(self):
        banco = BancoModel(id=uuid4(), nombre="BBVA", alias="BBVA")
        cuenta = CuentaBancariaModel(
            id=uuid4(),
            banco_id=banco.id,
            alias="Principal",
            numero_cuenta="0123456789",
            ultimos4="6789",
        )
        texto = PDF_TEXTO.replace("CUENTA 0123456789", "CUENTA SIN NUMERO")
        candidatos, _ = lector.candidatos_de_documento(
            banco=banco, cuentas=[cuenta], texto=texto
        )
        assert candidatos == []

    def test_enmascarar_nunca_devuelve_el_numero_completo(self):
        assert lector.enmascarar("0123456789") == "******6789"
        assert lector.enmascarar(None) is None


class TestTokenDelPreview:
    def _filas(self):
        return [
            FilaPropuesta(
                indice=3,
                transaction_date=date(2026, 10, 5),
                amount=Decimal("-89.50"),
                description="FARMACIA",
                confianza=Decimal("1.0000"),
            )
        ]

    def _token(self, empresa, cuenta):
        return lector.emitir_token(
            company_id=empresa,
            cuenta_id=cuenta,
            fuente="pdf_texto",
            coincidencia_cuenta="numero_completo",
            documento_sha256="abc123",
            filas=self._filas(),
        )

    def test_token_firmado_vuelve_con_la_misma_fuente_y_confianza(self):
        empresa, cuenta = uuid4(), uuid4()
        resultado = lector.filas_del_token(self._token(empresa, cuenta), empresa)
        cuenta_token, coincidencia, hash_documento, fuente, filas = resultado
        assert cuenta_token == cuenta
        assert coincidencia == "numero_completo"
        assert hash_documento == "abc123"
        assert fuente == "pdf_texto"
        assert filas[3]["amount"] == Decimal("-89.50")
        assert filas[3]["confianza"] == Decimal("1.0000")

    def test_token_alterado_no_se_acepta(self):
        empresa, cuenta = uuid4(), uuid4()
        with pytest.raises(lector.TokenPreviewInvalido):
            lector.filas_del_token(self._token(empresa, cuenta) + "x", empresa)

    def test_token_de_otra_empresa_no_se_confirma_aqui(self):
        empresa, cuenta = uuid4(), uuid4()
        with pytest.raises(lector.TokenPreviewInvalido):
            lector.filas_del_token(self._token(empresa, cuenta), uuid4())

    def test_la_cuenta_del_token_no_puede_sustituirse_desde_el_cliente(self):
        empresa, cuenta = uuid4(), uuid4()
        token = self._token(empresa, cuenta)
        assert lector.filas_del_token(token, empresa)[0] == cuenta

    def test_hash_de_los_bytes_es_estable(self):
        assert lector.sha256_de(b"estado") == lector.sha256_de(b"estado")
        assert lector.sha256_de(b"estado") != lector.sha256_de(b"otro")

    def test_huella_es_la_misma_para_el_mismo_movimiento(self):
        empresa = uuid4()
        fila = self._filas()[0]
        misma = fila.model_copy(deep=True)
        assert lector.huella_de(empresa, fila) == lector.huella_de(empresa, misma)
        assert lector.huella_de(empresa, fila) != lector.huella_de(uuid4(), fila)
