"""El copiloto: la consulta la elige el servidor, nunca el modelo.

Lo que se prueba aqui son las tres cosas que pueden salir caras:

1. **El aislamiento por empresa.** Todas las consultas llevan `company_id` al
   `WHERE` porque se arma con `_condiciones_base`. Un resumen que sume dos
   contribuyentes no se le puede entregar a ninguno.
2. **El modelo no manda.** Si no responde, los datos calculados viajan igual.
   Si inventa un numero, la redaccion se descarta pero los datos se devuelven.
   Si la pregunta no coincide, se dice que si se puede preguntar.
3. **La clasificacion es por palabra clave y en orden.** "no deducible" tiene
   que ganarle a "deducible" y a "factura": si no, la pregunta por lo no
   deducible responde otra consulta y nadie lo nota porque el 200 llega igual.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.enums import EstadoDeducibilidad, ExtractionStatus
from app.models.company import CompanyModel
from app.models.ticket import TicketModel
from app.services import copiloto
from app.services.ai_client import AIResponse
from app.services.copiloto import CopilotoContable, elegir_consulta
from app.services.reporte_cierre import PeriodoInvalido


class _ClienteFalso:
    def __init__(self, texto: str, modelo: str = "modelo-falso") -> None:
        self.texto = texto
        self.modelo = modelo
        self.llamadas: list[list[dict]] = []

    async def chat_completion(self, messages, **kwargs):  # noqa: ANN002, ANN003
        self.llamadas.append(messages)
        return AIResponse(content=self.texto, model=self.modelo)


class _ClienteCaido:
    def __init__(self) -> None:
        self.llamadas = 0

    async def chat_completion(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.llamadas += 1
        raise ConnectionError(
            "No se pudo conectar con http://ollama:11434/api/chat (interno)"
        )


async def _empresa(db_session, nombre: str) -> CompanyModel:
    empresa = CompanyModel(name=nombre, tax_id=f"COP{abs(hash(nombre)) % 10**9:09d}")
    db_session.add(empresa)
    # Sin `flush`, el id sigue en `None` y los tickets se insertan sin empresa.
    await db_session.flush()
    return empresa


def _ticket(
    db_session,
    empresa: CompanyModel,
    *,
    total: str = "100.00",
    iva: str = "16.00",
    fecha: date = date(2026, 10, 5),
    estado: EstadoDeducibilidad = EstadoDeducibilidad.DEDUCIBLE,
    conciliacion: str = "PENDIENTE",
    proveedor: str = "PROVEEDOR",
    lectura: str = ExtractionStatus.AUTO_APROBADO.value,
) -> TicketModel:
    ticket = TicketModel(
        company_id=empresa.id,
        provider_name=proveedor,
        provider_tax_id="AAA010101AAA",
        total_amount=Decimal(total),
        tax_amount=Decimal(iva),
        expense_date=fecha,
        extraction_status=lectura,
        estado_deducibilidad=estado.value,
        estado_conciliacion=conciliacion,
    )
    db_session.add(ticket)
    return ticket


async def _consultar(db_session, empresa, pregunta, periodo=None, **kwargs):
    """Sin modelo: lo que se prueba es la consulta, no la redaccion."""
    bot = CopilotoContable(habilitado=False, **kwargs)
    return await bot.consultar(
        db_session, company_id=empresa.id, pregunta=pregunta, periodo=periodo
    )


# --- La clasificacion de la pregunta ---------------------------------------


class TestLaPreguntaSeClasifica:
    def test_lo_no_deducible_gana_sobre_lo_deducible_y_sobre_factura(self):
        # "no deducible" contiene "deducible", y una pregunta por facturas
        # podria caer en `pendientes_factura`. El orden es la regla.
        assert elegir_consulta("que gastos no deducibles tengo").clave == (
            "no_deducibles"
        )

    def test_las_facturas_pendientes_no_caen_en_el_resumen(self):
        assert elegir_consulta("que facturas estan pendientes").clave == (
            "pendientes_factura"
        )

    def test_la_conciliacion_no_cae_en_el_resumen(self):
        assert elegir_consulta("como va la conciliacion bancaria").clave == (
            "conciliacion"
        )

    def test_el_proveedor_no_cae_en_el_resumen(self):
        assert elegir_consulta("cuanto le pague a cada proveedor").clave == (
            "por_proveedor"
        )

    def test_una_pregunta_corriente_cae_en_el_resumen(self):
        assert elegir_consulta("cuanto gaste este mes").clave == "resumen_gastos"

    def test_una_pregunta_que_no_es_de_negocio_no_elige_nada(self):
        assert elegir_consulta("quien gano el partido ayer") is None


# --- El aislamiento por empresa --------------------------------------------


class TestElAislamientoPorEmpresa:
    async def test_el_resumen_solo_suma_la_empresa_pedida(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        b = await _empresa(db_session, "Empresa B")
        _ticket(db_session, a, total="100.00", iva="16.00")
        _ticket(db_session, b, total="999.00", iva="160.00")
        await db_session.commit()

        de_a = await _consultar(db_session, a, "cuanto gaste")
        de_b = await _consultar(db_session, b, "cuanto gaste")

        assert de_a.datos["monto total de gastos"] == "100.00"
        assert de_b.datos["monto total de gastos"] == "999.00"
        assert de_a.company_id == str(a.id)
        assert de_b.company_id == str(b.id)

    async def test_los_proveedores_de_otra_empresa_no_aparecen(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        b = await _empresa(db_session, "Empresa B")
        _ticket(db_session, a, proveedor="PROVEEDOR DE A")
        _ticket(db_session, b, proveedor="PROVEEDOR DE B")
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "gastos por proveedor")

        texto = " ".join(respuesta.datos.values())
        assert "PROVEEDOR DE A" in texto
        assert "PROVEEDOR DE B" not in texto

    async def test_los_pendientes_de_factura_son_de_la_empresa(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        b = await _empresa(db_session, "Empresa B")
        _ticket(
            db_session,
            a,
            total="100.00",
            estado=EstadoDeducibilidad.PENDIENTE_FACTURA,
        )
        _ticket(
            db_session,
            b,
            total="999.00",
            estado=EstadoDeducibilidad.PENDIENTE_FACTURA,
        )
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "tickets pendientes de factura")

        assert respuesta.datos["tickets sin factura"] == "1"
        assert respuesta.datos["monto sin factura"] == "100.00"


# --- El periodo ------------------------------------------------------------


class TestElPeriodo:
    async def test_el_periodo_explicito_filtra_las_fechas(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00", fecha=date(2026, 10, 5))
        _ticket(db_session, a, total="200.00", fecha=date(2026, 11, 5))
        await db_session.commit()

        octubre = await _consultar(db_session, a, "cuanto gaste", periodo="2026-10")
        noviembre = await _consultar(db_session, a, "cuanto gaste", periodo="2026-11")

        assert octubre.periodo == "2026-10"
        assert octubre.datos["monto total de gastos"] == "100.00"
        assert noviembre.datos["monto total de gastos"] == "200.00"

    async def test_sin_periodo_responde_sobre_el_historico(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00", fecha=date(2026, 10, 5))
        _ticket(db_session, a, total="200.00", fecha=date(2026, 11, 5))
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "cuanto gaste")

        assert respuesta.periodo is None
        assert respuesta.datos["monto total de gastos"] == "300.00"

    async def test_este_mes_se_resuelve_sin_preguntarle_al_modelo(
        self, db_session, monkeypatch
    ):
        class _FechaFija(date):
            @classmethod
            def today(cls):
                return date(2026, 10, 15)

        monkeypatch.setattr(copiloto, "date", _FechaFija)
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00", fecha=date(2026, 10, 5))
        _ticket(db_session, a, total="200.00", fecha=date(2026, 11, 5))
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "cuanto gaste este mes")

        assert respuesta.periodo == "2026-10"
        assert respuesta.datos["monto total de gastos"] == "100.00"

    async def test_un_periodo_invalido_no_se_adivina(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        await db_session.commit()

        with pytest.raises(PeriodoInvalido):
            await _consultar(db_session, a, "cuanto gaste", periodo="2026-13")


# --- Cada consulta cuenta lo que dice --------------------------------------


class TestLasConsultas:
    async def test_el_resumen_no_cuenta_los_rechazados(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00")
        _ticket(
            db_session,
            a,
            total="500.00",
            lectura=ExtractionStatus.RECHAZADO.value,
        )
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "cuanto gaste")

        assert respuesta.datos["tickets"] == "1"
        assert respuesta.datos["monto total de gastos"] == "100.00"

    async def test_los_no_deducibles_solo_cuentan_esos(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(
            db_session, a, total="100.00", estado=EstadoDeducibilidad.NO_DEDUCIBLE
        )
        _ticket(db_session, a, total="50.00", estado=EstadoDeducibilidad.DEDUCIBLE)
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "gastos no deducibles")

        assert respuesta.datos["tickets no deducibles"] == "1"
        assert respuesta.datos["monto no deducible"] == "100.00"

    async def test_los_pendientes_de_factura_llevan_el_iva_en_riesgo(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(
            db_session,
            a,
            total="100.00",
            iva="16.00",
            estado=EstadoDeducibilidad.PENDIENTE_FACTURA,
        )
        _ticket(db_session, a, total="200.00", estado=EstadoDeducibilidad.DEDUCIBLE)
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "pendientes de factura")

        assert respuesta.datos["tickets sin factura"] == "1"
        assert respuesta.datos["monto sin factura"] == "100.00"
        assert respuesta.datos["iva que se pierde sin factura"] == "16.00"

    async def test_la_conciliacion_agrupa_por_estado(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00", conciliacion="PENDIENTE")
        _ticket(db_session, a, total="200.00", conciliacion="CONCILIADO")
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "conciliacion bancaria")

        assert "PENDIENTE" in respuesta.datos
        assert "CONCILIADO" in respuesta.datos

    async def test_un_periodo_sin_gastos_lo_dice_sin_inventar(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        await db_session.commit()

        respuesta = await _consultar(db_session, a, "cuanto gaste", periodo="2026-10")

        assert respuesta.datos["tickets"] == "0"
        assert respuesta.datos["monto total de gastos"] == "0.00"


# --- El modelo: sin el, y con el -------------------------------------------


class TestElModelo:
    async def test_si_el_modelo_no_responde_los_datos_viajan_igual(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00")
        await db_session.commit()
        caido = _ClienteCaido()

        bot = CopilotoContable(cliente=caido, habilitado=True)
        respuesta = await bot.consultar(
            db_session, company_id=a.id, pregunta="cuanto gaste"
        )

        assert caido.llamadas == 1
        assert respuesta.estado == "no_disponible"
        assert respuesta.datos["monto total de gastos"] == "100.00"
        assert respuesta.respuesta is None
        # El cuerpo del proveedor puede traer rutas internas y no se filtra.
        assert "ollama" not in (respuesta.motivo or "").lower()

    async def test_con_la_ia_apagada_no_se_llama_al_modelo(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00")
        await db_session.commit()
        cliente = _ClienteFalso("no deberia usarse")

        bot = CopilotoContable(cliente=cliente, habilitado=False)
        respuesta = await bot.consultar(
            db_session, company_id=a.id, pregunta="cuanto gaste"
        )

        assert cliente.llamadas == []
        assert respuesta.estado == "no_disponible"
        assert respuesta.datos["monto total de gastos"] == "100.00"

    async def test_el_modelo_puede_citar_los_numeros_que_recibio(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00", iva="16.00")
        await db_session.commit()
        cliente = _ClienteFalso("Gastaste 100.00 en 1 ticket, con 16.00 de IVA.")

        bot = CopilotoContable(cliente=cliente, habilitado=True)
        respuesta = await bot.consultar(
            db_session, company_id=a.id, pregunta="cuanto gaste"
        )

        assert respuesta.estado == "disponible"
        assert respuesta.respuesta == cliente.texto
        assert respuesta.modelo == "modelo-falso"

    async def test_el_modelo_no_puede_inventar_un_importe(self, db_session):
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00", iva="16.00")
        await db_session.commit()
        cliente = _ClienteFalso("Gastaste 555.55 en total.")

        bot = CopilotoContable(cliente=cliente, habilitado=True)
        respuesta = await bot.consultar(
            db_session, company_id=a.id, pregunta="cuanto gaste"
        )

        assert respuesta.estado == "descartada"
        assert respuesta.respuesta is None
        assert "555.55" in (respuesta.motivo or "")
        # Los datos no se tiran: el copiloto sigue sirviendo sin la redaccion.
        assert respuesta.datos["monto total de gastos"] == "100.00"

    async def test_una_pregunta_no_entendida_dice_que_si_se_puede_preguntar(
        self, db_session
    ):
        a = await _empresa(db_session, "Empresa A")
        await db_session.commit()
        cliente = _ClienteFalso("no deberia usarse")

        bot = CopilotoContable(cliente=cliente, habilitado=True)
        respuesta = await bot.consultar(
            db_session, company_id=a.id, pregunta="quien gano el partido"
        )

        assert respuesta.estado == "no_entendida"
        assert cliente.llamadas == []
        assert respuesta.consultas_disponibles
        assert "resumen de gastos" in respuesta.consultas_disponibles

    async def test_la_pregunta_no_llega_a_la_base(self, db_session):
        """El texto del usuario se usa para elegir una consulta, no para armarla.

        Si el texto pudiera tocar el SQL, una pregunta con comillas o un
        `DROP TABLE` tendria efecto. Aqui solo se comprueba que una pregunta
        hostil no rompe ni cambia el resultado: se clasifica o no se entiende.
        """
        a = await _empresa(db_session, "Empresa A")
        _ticket(db_session, a, total="100.00")
        await db_session.commit()

        respuesta = await _consultar(
            db_session,
            a,
            "cuanto gaste'; DROP TABLE tickets; --",
        )

        assert respuesta.estado in {"no_disponible", "no_entendida"}
        # Y la tabla sigue ahi, con su fila.
        assert (await _consultar(db_session, a, "cuanto gaste")).datos[
            "monto total de gastos"
        ] == "100.00"
