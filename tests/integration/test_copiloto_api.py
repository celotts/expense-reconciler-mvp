"""El copiloto por HTTP: empresa obligatoria, solo lectura y sin SQL libre.

Lo que se prueba es la recorrida: `X-Company-ID` decide los datos, el cuerpo no
puede declarar empresa, un `viewer` puede preguntar (es una lectura aunque sea
POST) y una pregunta que no se entiende responde 200 con lo que si se puede
preguntar. Nada de esto se ve mirando el servicio por dentro.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.api.copiloto import get_copiloto
from app.core.enums import EstadoDeducibilidad, ExtractionStatus, RolEmpresa
from app.main import app
from app.models.company import CompanyModel
from app.models.ticket import TicketModel
from app.models.usuario_empresa import UsuarioEmpresaModel
from app.services.copiloto import CopilotoContable

P = "/api/v1/ia/consultar"


def _empresa(db_session, nombre: str) -> CompanyModel:
    empresa = CompanyModel(name=nombre, tax_id=f"COP{uuid4().hex[:9].upper()}")
    db_session.add(empresa)
    return empresa


def _miembro(db_session, empresa, usuario, rol=RolEmpresa.ADMIN) -> None:
    db_session.add(
        UsuarioEmpresaModel(
            user_id=usuario.id,
            company_id=empresa.id,
            rol=rol,
            activo=True,
        )
    )


def _ticket(db_session, empresa, total: str = "100.00", iva: str = "16.00"):
    db_session.add(
        TicketModel(
            company_id=empresa.id,
            provider_name="PROVEEDOR",
            total_amount=Decimal(total),
            tax_amount=Decimal(iva),
            expense_date=date(2026, 10, 5),
            extraction_status=ExtractionStatus.AUTO_APROBADO.value,
            estado_deducibilidad=EstadoDeducibilidad.DEDUCIBLE.value,
        )
    )


@pytest.fixture(autouse=True)
def _sin_modelo():
    """El endpoint se prueba con la IA apagada: sin red y sin Ollama."""
    app.dependency_overrides[get_copiloto] = lambda: CopilotoContable(habilitado=False)
    yield
    app.dependency_overrides.pop(get_copiloto, None)


class TestLaEmpresaSaleDeLaCabecera:
    async def test_responde_sobre_la_empresa_activa(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        _ticket(db_session, test_company, total="100.00")
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "cuanto gaste"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["company_id"] == str(test_company.id)
        assert cuerpo["consulta"] == "resumen_gastos"
        assert cuerpo["datos"]["monto total de gastos"] == "100.00"
        # La IA esta apagada, pero los datos calculados viajan igual.
        assert cuerpo["estado"] == "no_disponible"

    async def test_sin_cabecera_con_dos_empresas_no_adivina(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        otra = _empresa(db_session, "Segunda empresa")
        await db_session.flush()
        _miembro(db_session, test_company, usuario_de_prueba)
        _miembro(db_session, otra, usuario_de_prueba)
        await db_session.commit()

        r = await async_client.post(P, json={"pregunta": "cuanto gaste"})

        assert r.status_code == 409, r.text

    async def test_la_empresa_no_se_puede_declarar_en_el_cuerpo(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "cuanto gaste", "company_id": str(test_company.id)},
            headers={"X-Company-ID": str(test_company.id)},
        )

        # `extra="forbid"`: una segunda fuente de la empresa se rechaza en vez
        # de ignorarse en silencio.
        assert r.status_code == 422, r.text

    async def test_la_empresa_ajena_no_ve_los_datos(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        otra = _empresa(db_session, "Empresa ajena")
        await db_session.flush()
        _miembro(db_session, test_company, usuario_de_prueba)
        _miembro(db_session, otra, usuario_de_prueba)
        _ticket(db_session, test_company, total="100.00")
        _ticket(db_session, otra, total="999.00")
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "cuanto gaste"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        assert r.json()["datos"]["monto total de gastos"] == "100.00"


class TestElCopilotoEsSoloLectura:
    async def test_un_viewer_puede_preguntar(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba, rol=RolEmpresa.VIEWER)
        _ticket(db_session, test_company, total="100.00")
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "cuanto gaste"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        # Es un POST porque lleva pregunta en el cuerpo, no porque escriba.
        assert r.status_code == 200, r.text
        assert r.json()["datos"]["monto total de gastos"] == "100.00"


class TestLasPreguntasQueNoSeEntienden:
    async def test_responde_200_y_dice_que_si_se_puede_preguntar(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "quien gano el partido"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["estado"] == "no_entendida"
        assert "resumen de gastos" in cuerpo["consultas_disponibles"]

    async def test_un_periodo_invalido_es_422(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "cuanto gaste", "periodo": "2026-13"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 422, r.text

    async def test_una_pregunta_demasiado_corta_es_422(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        r = await async_client.post(
            P,
            json={"pregunta": "x"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 422, r.text
