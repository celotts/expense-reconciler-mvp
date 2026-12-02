"""El escudo del SAT: lista 69-B y estado del CFDI.

Lo que se prueba aqui es el modo de fallo, no el camino feliz. Un validador que
funciona cuando el SAT responde no vale nada: el SAT responde justo cuando no
hace falta. Lo que importa es que un timeout, un 500 o una lista que no se pudo
leer NO se conviertan en "esta vigente".
"""

from datetime import date
from decimal import Decimal

import pytest

from app.core.config import settings
from app.core.enums import ExtractionStatus
from app.services.confidence_gate import gate_ticket
from app.services.sat_validator import (
    EstadoCfdi,
    ResultadoSAT,
    cargar_lista_efos,
    consultar_estado_cfdi,
    errores_de_validacion,
    es_efos,
    evaluar_riesgo_sat,
)


class _Respuesta:
    def __init__(self, status_code: int = 200, text: str = "") -> None:
        self.status_code = status_code
        self.text = text


class _ClienteQueResponde:
    def __init__(self, respuesta: _Respuesta) -> None:
        self.respuesta = respuesta
        self.llamadas = 0

    async def post(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.llamadas += 1
        return self.respuesta


class _ClienteQueRevienta:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def post(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise self.error


XML_VIGENTE = (
    '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
    "<s:Body><ConsultaResponse xmlns=\"http://tempuri.org/\">"
    "<ConsultaResult><a:Estado xmlns:a=\"http://schemas.datacontract.org/2004"
    '/07/System.Collections.Generic">Vigente</a:Estado>'
    "</ConsultaResult></ConsultaResponse></s:Body></s:Envelope>"
)
XML_CANCELADO = XML_VIGENTE.replace("Vigente", "Cancelado")


# --- La lista 69-B (local y determinista) -----------------------------------


class TestLaLista69B:
    def test_un_rfc_en_la_lista_es_efos(self):
        assert es_efos("aaa010101aaa", ["AAA010101AAA"]) is True

    def test_un_rfc_ajeno_no_es_efos(self):
        assert es_efos("BBB020202BBB", ["AAA010101AAA"]) is False

    def test_sin_rfc_no_se_afirma_nada(self):
        assert es_efos(None, ["AAA010101AAA"]) is False
        assert es_efos("   ", ["AAA010101AAA"]) is False

    def test_la_lista_se_carga_de_un_json(self, tmp_path):
        archivo = tmp_path / "efos.json"
        archivo.write_text('["AAA010101AAA", "bbb020202bbb"]', encoding="utf-8")
        assert cargar_lista_efos(archivo) == frozenset(
            {"AAA010101AAA", "BBB020202BBB"}
        )

    def test_la_lista_se_carga_de_un_json_con_clave(self, tmp_path):
        archivo = tmp_path / "efos.json"
        archivo.write_text('{"rfc": ["AAA010101AAA"]}', encoding="utf-8")
        assert cargar_lista_efos(archivo) == frozenset({"AAA010101AAA"})

    def test_la_lista_se_carga_de_texto_plano(self, tmp_path):
        archivo = tmp_path / "efos.txt"
        archivo.write_text("AAA010101AAA\nBBB020202BBB\n", encoding="utf-8")
        assert cargar_lista_efos(archivo) == frozenset(
            {"AAA010101AAA", "BBB020202BBB"}
        )

    def test_una_ruta_que_no_existe_no_inventa_efos(self, tmp_path):
        # Una lista ausente no puede marcar a todos como EFOS: bloquearia la
        # carga de cualquier proveedor legitimo.
        assert cargar_lista_efos(tmp_path / "no-existe.json") == frozenset()

    def test_sin_ruta_configurada_la_lista_esta_vacia(self, monkeypatch):
        monkeypatch.setattr(settings, "SAT_EFOS_PATH", "")
        assert cargar_lista_efos() == frozenset()

    def test_la_lista_configurada_se_usa_sin_pasarla(self, tmp_path, monkeypatch):
        archivo = tmp_path / "efos.json"
        archivo.write_text('["AAA010101AAA"]', encoding="utf-8")
        monkeypatch.setattr(settings, "SAT_EFOS_PATH", str(archivo))
        assert es_efos("AAA010101AAA") is True


# --- El estado del CFDI (red, con timeout) ----------------------------------


class TestElEstadoDelCfdi:
    async def test_sin_folio_no_se_consulta(self):
        assert (
            await consultar_estado_cfdi(None, rfc_emisor="AAA010101AAA")
            == EstadoCfdi.DESCONOCIDO
        )

    async def test_sin_servicio_configurado_no_se_consulta(self, monkeypatch):
        monkeypatch.setattr(settings, "SAT_CFDI_STATUS_URL", "")
        assert (
            await consultar_estado_cfdi("UUID", rfc_emisor="AAA010101AAA")
            == EstadoCfdi.DESCONOCIDO
        )

    async def test_vigente_se_lee_del_xml(self, monkeypatch):
        monkeypatch.setattr(
            settings, "SAT_CFDI_STATUS_URL", "https://sat.example/consulta"
        )
        cliente = _ClienteQueResponde(_Respuesta(text=XML_VIGENTE))
        assert (
            await consultar_estado_cfdi(
                "UUID", rfc_emisor="AAA010101AAA", cliente=cliente
            )
            == EstadoCfdi.VIGENTE
        )
        assert cliente.llamadas == 1

    async def test_cancelado_se_lee_del_xml(self, monkeypatch):
        monkeypatch.setattr(
            settings, "SAT_CFDI_STATUS_URL", "https://sat.example/consulta"
        )
        cliente = _ClienteQueResponde(_Respuesta(text=XML_CANCELADO))
        assert (
            await consultar_estado_cfdi(
                "UUID", rfc_emisor="AAA010101AAA", cliente=cliente
            )
            == EstadoCfdi.CANCELADO
        )

    async def test_un_500_no_es_vigente(self, monkeypatch):
        monkeypatch.setattr(
            settings, "SAT_CFDI_STATUS_URL", "https://sat.example/consulta"
        )
        cliente = _ClienteQueResponde(_Respuesta(status_code=500, text=XML_VIGENTE))
        assert (
            await consultar_estado_cfdi(
                "UUID", rfc_emisor="AAA010101AAA", cliente=cliente
            )
            == EstadoCfdi.DESCONOCIDO
        )

    async def test_un_timeout_no_es_vigente(self, monkeypatch):
        monkeypatch.setattr(
            settings, "SAT_CFDI_STATUS_URL", "https://sat.example/consulta"
        )
        cliente = _ClienteQueRevienta(TimeoutError("se acabo el tiempo"))
        assert (
            await consultar_estado_cfdi(
                "UUID", rfc_emisor="AAA010101AAA", cliente=cliente
            )
            == EstadoCfdi.DESCONOCIDO
        )

    async def test_una_respuesta_que_no_se_entiende_no_es_vigente(self, monkeypatch):
        monkeypatch.setattr(
            settings, "SAT_CFDI_STATUS_URL", "https://sat.example/consulta"
        )
        cliente = _ClienteQueResponde(_Respuesta(text="<html>no soy el SAT</html>"))
        assert (
            await consultar_estado_cfdi(
                "UUID", rfc_emisor="AAA010101AAA", cliente=cliente
            )
            == EstadoCfdi.DESCONOCIDO
        )


# --- Los dos hechos juntos --------------------------------------------------


class TestEvaluarRiesgo:
    async def test_apagado_no_bloquea_nada(self, monkeypatch):
        monkeypatch.setattr(settings, "SAT_VALIDACION_HABILITADA", False)
        resultado = await evaluar_riesgo_sat(
            rfc_emisor="AAA010101AAA",
            uuid_fiscal="UUID",
            lista_efos=["AAA010101AAA"],
        )
        assert resultado == ResultadoSAT()
        assert errores_de_validacion(resultado) == []

    async def test_efos_y_cfdi_unknown_dan_dos_motivos(self, monkeypatch):
        monkeypatch.setattr(settings, "SAT_VALIDACION_HABILITADA", True)
        monkeypatch.setattr(settings, "SAT_CFDI_STATUS_URL", "")
        resultado = await evaluar_riesgo_sat(
            rfc_emisor="AAA010101AAA",
            uuid_fiscal="UUID-1",
            lista_efos=["AAA010101AAA"],
        )
        errores = errores_de_validacion(resultado)
        assert any(e.startswith("rfc_en_lista_69b") for e in errores)
        assert any(e.startswith("cfdi_status_no_verificado") for e in errores)

    async def test_un_ticket_sin_cfdi_no_lleva_error_de_estado(self):
        resultado = ResultadoSAT(efos=False, consultado=False)
        assert errores_de_validacion(resultado) == []

    async def test_un_cfdi_cancelado_se_reporta(self):
        resultado = ResultadoSAT(
            estado_cfdi=EstadoCfdi.CANCELADO,
            consultado=True,
            uuid_consultado="UUID-1",
        )
        assert errores_de_validacion(resultado) == ["cfdi_cancelado(UUID-1)"]

    async def test_un_cfdi_vigente_no_reporta_nada(self):
        resultado = ResultadoSAT(
            estado_cfdi=EstadoCfdi.VIGENTE,
            consultado=True,
            uuid_consultado="UUID-1",
        )
        assert errores_de_validacion(resultado) == []


# --- La integracion con el gate --------------------------------------------


class TestElGateNoAutoApruebaConRiesgoSat:
    """La confianza alta no compensa un problema fiscal, igual que no compensa
    una aritmetica rota. Es el mismo principio de la regla 1."""

    def _gate(self, sat_errors):
        return gate_ticket(
            provider_name="PROVEEDOR",
            total_amount=Decimal("116.00"),
            tax_amount=Decimal("16.00"),
            subtotal=Decimal("100.00"),
            expense_date=date(2026, 1, 10),
            provider_tax_id="AAA010101AAA",
            confidence=1.0,
            sat_errors=sat_errors,
        )

    def test_sin_riesgo_si_se_auto_aprueba(self):
        decision = self._gate(None)
        assert decision.status == ExtractionStatus.AUTO_APROBADO

    def test_efos_nunca_se_auto_aprueba(self):
        decision = self._gate(["rfc_en_lista_69b(AAA010101AAA)"])
        assert decision.status != ExtractionStatus.AUTO_APROBADO
        assert decision.status == ExtractionStatus.REQUIERE_REVISION
        assert "rfc_en_lista_69b" in (decision.validation.as_text() or "")

    def test_cfdi_cancelado_nunca_se_auto_aprueba(self):
        decision = self._gate(["cfdi_cancelado(UUID-1)"])
        assert decision.status != ExtractionStatus.AUTO_APROBADO
        assert "cfdi_cancelado" in (decision.validation.as_text() or "")

    def test_cfdi_no_verificado_nunca_se_auto_aprueba(self):
        decision = self._gate(["cfdi_status_no_verificado(UUID-1)"])
        assert decision.status != ExtractionStatus.AUTO_APROBADO
        assert "cfdi_status_no_verificado" in (
            decision.validation.as_text() or ""
        )
