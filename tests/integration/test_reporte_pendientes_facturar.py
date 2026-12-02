"""El reporte de pendientes de facturar: empresa, periodo y dinero en riesgo.

Lo que se prueba es la recorrida, no la funcion: se siembran tickets en la base
con estados fiscales distintos y se mira lo que sale por HTTP. Debajo del
endpoint hay dos decisiones que un test por capa no puede atrapar juntas:

1. La empresa sale de `X-Company-ID`. Un reporte fiscal que sume dos
   contribuyentes en una cifra no se le puede entregar a ninguno.
2. El estado de deducibilidad lo decide el servidor al persistir. Si el filtro
   del reporte y la decision fiscal se implementaran dos veces, un dia la
   pantalla del ticket diria `DEDUCIBLE` y el reporte lo seguiria contando como
   pendiente.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.enums import (
    ConfidenceSource,
    EstadoDeducibilidad,
    RolEmpresa,
    SourceType,
)
from app.models.company import CompanyModel
from app.models.ticket import TicketModel
from app.models.usuario_empresa import UsuarioEmpresaModel
from app.services.parser_service import TicketExtractionResult
from app.services.ticket_persistence import persistir_extraccion

P = "/api/v1/reports/pendientes-facturar"
PERIODO = "2026-01"


def _empresa(db_session, nombre: str) -> CompanyModel:
    empresa = CompanyModel(name=nombre, tax_id=f"FAC{uuid4().hex[:9].upper()}")
    db_session.add(empresa)
    return empresa


def _miembro(db_session, empresa: CompanyModel, usuario, rol=RolEmpresa.ADMIN) -> None:
    db_session.add(
        UsuarioEmpresaModel(
            user_id=usuario.id,
            company_id=empresa.id,
            rol=rol,
            activo=True,
        )
    )


def _ticket(
    db_session,
    empresa: CompanyModel,
    *,
    total: str = "100.00",
    iva: str = "16.00",
    fecha: date = date(2026, 1, 10),
    estado: EstadoDeducibilidad = EstadoDeducibilidad.PENDIENTE_FACTURA,
    proveedor: str = "PROVEEDOR PENDIENTE",
) -> TicketModel:
    ticket = TicketModel(
        company_id=empresa.id,
        provider_name=proveedor,
        provider_tax_id="AAA010101AAA",
        total_amount=Decimal(total),
        tax_amount=Decimal(iva),
        expense_date=fecha,
        extraction_status="AUTO_APROBADO",
        confidence_source="llm",
        confidence=Decimal("0.95"),
        source_type="image",
        estado_deducibilidad=estado.value,
    )
    db_session.add(ticket)
    return ticket


class TestElReporteFiltraPorEmpresaYPeriodo:

    async def test_solo_lista_las_pendientes_de_factura(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        _ticket(db_session, test_company, total="100.00", iva="16.00")
        _ticket(
            db_session,
            test_company,
            total="200.00",
            iva="32.00",
            proveedor="PROVEEDOR CON FACTURA",
            estado=EstadoDeducibilidad.DEDUCIBLE,
        )
        _ticket(
            db_session,
            test_company,
            total="300.00",
            iva="48.00",
            proveedor="PROVEEDOR NO DEDUCIBLE",
            estado=EstadoDeducibilidad.NO_DEDUCIBLE,
        )
        await db_session.commit()

        r = await async_client.get(
            P,
            params={"periodo": PERIODO},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["company_id"] == str(test_company.id)
        assert cuerpo["total_tickets"] == 1
        assert [t["provider_name"] for t in cuerpo["tickets"]] == [
            "PROVEEDOR PENDIENTE"
        ]
        assert Decimal(cuerpo["monto_total"]) == Decimal("100.00")
        assert Decimal(cuerpo["iva_total"]) == Decimal("16.00")
        assert cuerpo["tickets"][0]["estado_deducibilidad"] == "PENDIENTE_FACTURA"

    async def test_un_ticket_de_otro_mes_no_entra(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        _ticket(db_session, test_company, fecha=date(2026, 1, 31), total="100.00")
        _ticket(db_session, test_company, fecha=date(2026, 2, 1), total="999.00")
        await db_session.commit()

        r = await async_client.get(
            P,
            params={"periodo": PERIODO},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["total_tickets"] == 1
        assert Decimal(cuerpo["monto_total"]) == Decimal("100.00")

    async def test_la_empresa_ajena_no_se_cuela(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        otra = _empresa(db_session, "Empresa ajena")
        await db_session.flush()
        _miembro(db_session, test_company, usuario_de_prueba)
        _miembro(db_session, otra, usuario_de_prueba)
        _ticket(db_session, test_company, total="100.00")
        _ticket(db_session, otra, total="750.00", proveedor="AJENA")
        await db_session.commit()

        r = await async_client.get(
            P,
            params={"periodo": PERIODO},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["total_tickets"] == 1
        assert Decimal(cuerpo["monto_total"]) == Decimal("100.00")

    async def test_sin_cabecera_con_dos_empresas_no_adivina(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        otra = _empresa(db_session, "Segunda empresa")
        await db_session.flush()
        _miembro(db_session, test_company, usuario_de_prueba)
        _miembro(db_session, otra, usuario_de_prueba)
        _ticket(db_session, test_company, total="100.00")
        _ticket(db_session, otra, total="200.00")
        await db_session.commit()

        r = await async_client.get(P, params={"periodo": PERIODO})

        assert r.status_code == 409, r.text

    async def test_un_periodo_inexistente_es_422(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        r = await async_client.get(
            P,
            params={"periodo": "2026-13"},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 422, r.text


class TestLaDeducibilidadSeDecideAlPersistir:
    """La decision fiscal y el reporte tienen que contar la misma historia."""

    async def test_un_cfdi_con_tarjeta_entra_deducible_y_no_aparece(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        ticket = await persistir_extraccion(
            db_session,
            test_company.id,
            TicketExtractionResult(
                provider_name="PROVEEDOR CON FACTURA",
                total_amount=Decimal("500.00"),
                tax_amount=Decimal("80.00"),
                subtotal=Decimal("500.00"),
                expense_date=date(2026, 1, 10),
                raw_text="CFDI",
                confidence=1.0,
                confidence_source=ConfidenceSource.XML,
                uuid_fiscal="550E8400-E29B-41D4-A716-446655440000",
                forma_pago_sat="03",
                metodo_pago_sat="PUE",
                items=[
                    {
                        "description": "Licencia de software",
                        "clave_prod_serv": "43231500",
                        "quantity": Decimal("1"),
                        "unit_price": Decimal("500.00"),
                        "total": Decimal("500.00"),
                    }
                ],
            ),
            b"<?xml version='1.0'?><cfdi:Comprobante/>",
            SourceType.MANUAL,
            source_file="factura.xml",
        )

        assert ticket.estado_deducibilidad == EstadoDeducibilidad.DEDUCIBLE.value

        r = await async_client.get(
            P,
            params={"periodo": PERIODO},
            headers={"X-Company-ID": str(test_company.id)},
        )

        assert r.status_code == 200, r.text
        assert r.json()["total_tickets"] == 0

    async def test_efectivo_por_mas_de_dos_mil_entra_no_deducible(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        ticket = await persistir_extraccion(
            db_session,
            test_company.id,
            TicketExtractionResult(
                provider_name="PROVEEDOR EN EFECTIVO",
                total_amount=Decimal("2500.00"),
                tax_amount=Decimal("0.00"),
                expense_date=date(2026, 1, 10),
                raw_text="CFDI",
                confidence=1.0,
                confidence_source=ConfidenceSource.XML,
                uuid_fiscal="660E8400-E29B-41D4-A716-446655440000",
                forma_pago_sat="01",
            ),
            b"<?xml version='1.0'?><cfdi:Comprobante/>",
            SourceType.MANUAL,
            source_file="efectivo.xml",
        )

        assert ticket.estado_deducibilidad == EstadoDeducibilidad.NO_DEDUCIBLE.value

    async def test_sin_cfdi_el_ticket_queda_pendiente(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        _miembro(db_session, test_company, usuario_de_prueba)
        await db_session.commit()

        ticket = await persistir_extraccion(
            db_session,
            test_company.id,
            TicketExtractionResult(
                provider_name="TICKET DE CAJA",
                total_amount=Decimal("250.00"),
                tax_amount=Decimal("0.00"),
                expense_date=date(2026, 1, 10),
                raw_text="TICKET",
                confidence=0.6,
                confidence_source=ConfidenceSource.OCR,
            ),
            b"ticket de caja",
            SourceType.IMAGE,
            source_file="ticket.jpg",
        )

        assert (
            ticket.estado_deducibilidad
            == EstadoDeducibilidad.PENDIENTE_FACTURA.value
        )
