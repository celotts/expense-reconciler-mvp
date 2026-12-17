from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.enums import RolEmpresa
from app.models.banco import BancoModel, CuentaBancariaModel
from app.models.caja_chica import CajaChicaModel
from app.models.usuario_empresa import UsuarioEmpresaModel


BASE = "/api/v1/payment-sources"


async def _membresia(db_session, *, user_id, company_id, rol: RolEmpresa):
    db_session.add(
        UsuarioEmpresaModel(user_id=user_id, company_id=company_id, rol=rol.value, activo=True)
    )
    await db_session.commit()


async def _crear_banco_y_cuenta(db_session, *, company_id):
    banco = BancoModel(id=uuid4(), nombre="BBVA", alias="BBVA", activo=True)
    cuenta = CuentaBancariaModel(
        id=uuid4(),
        company_id=company_id,
        banco_id=banco.id,
        alias="Principal",
        numero_cuenta="01234567890123",
        clabe="012180001234567890",
        ultimos4="0123",
        activa=True,
    )
    db_session.add_all([banco, cuenta])
    await db_session.commit()
    return banco, cuenta


async def _crear_caja(db_session, *, company_id, responsable_id):
    caja = CajaChicaModel(
        id=uuid4(),
        company_id=company_id,
        responsable_id=responsable_id,
        nombre="Caja oficina",
        monto_inicial=0,
        saldo_actual=0,
        umbral_alerta=0,
        estado="abierta",
    )
    db_session.add(caja)
    await db_session.commit()
    return caja


class TestPaymentSourcesAPI:
    @pytest.mark.asyncio
    async def test_crear_listar_y_actualizar_fuente_cuenta_bancaria(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(
            db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN
        )
        _, cuenta = await _crear_banco_y_cuenta(db_session, company_id=test_company.id)
        headers = {"X-Company-ID": str(test_company.id)}

        resp = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={
                "tipo": "cuenta_bancaria",
                "nombre": "Cuenta principal",
                "moneda": "mxn",
                "bank_account_id": str(cuenta.id),
                "referencia_masked": "****0123",
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["company_id"] == str(test_company.id)
        assert body["tipo"] == "cuenta_bancaria"
        assert body["moneda"] == "MXN"
        assert body["activo"] is True
        assert body["cuenta_bancaria_ultimos4"] == "0123"
        assert body["cuenta_bancaria_masked"].endswith("0123")
        assert "01234567890123" not in resp.text

        listado = await async_client.get(f"{BASE}/", headers=headers)
        assert listado.status_code == 200
        items = listado.json()
        assert len(items) == 1
        assert items[0]["id"] == body["id"]

        upd = await async_client.patch(
            f"{BASE}/{body['id']}",
            headers=headers,
            json={"nombre": "Cuenta BBVA principal", "referencia_masked": "****9999"},
        )
        assert upd.status_code == 200
        assert upd.json()["nombre"] == "Cuenta BBVA principal"
        assert upd.json()["referencia_masked"] == "****9999"

    @pytest.mark.asyncio
    async def test_desactivar_y_reactivar_fuente(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(
            db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN
        )
        headers = {"X-Company-ID": str(test_company.id)}
        creada = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={"tipo": "efectivo", "nombre": "Efectivo oficina", "moneda": "MXN"},
        )
        assert creada.status_code == 201
        source_id = creada.json()["id"]

        off = await async_client.post(f"{BASE}/{source_id}/desactivar", headers=headers)
        assert off.status_code == 200
        assert off.json()["activo"] is False

        listado_activos = await async_client.get(f"{BASE}/", headers=headers)
        assert listado_activos.status_code == 200
        assert listado_activos.json() == []

        listado_todos = await async_client.get(f"{BASE}/?incluir_inactivas=true", headers=headers)
        assert len(listado_todos.json()) == 1

        on = await async_client.post(f"{BASE}/{source_id}/reactivar", headers=headers)
        assert on.status_code == 200
        assert on.json()["activo"] is True

    @pytest.mark.asyncio
    async def test_fuente_caja_chica_valida_pertenencia_empresa(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(
            db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN
        )
        caja = await _crear_caja(db_session, company_id=test_company.id, responsable_id=usuario_de_prueba.id)
        headers = {"X-Company-ID": str(test_company.id)}

        ok = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={"tipo": "caja_chica", "nombre": "Caja chica principal", "caja_chica_id": str(caja.id)},
        )
        assert ok.status_code == 201, ok.text
        assert ok.json()["caja_chica_id"] == str(caja.id)
        assert ok.json()["caja_chica_nombre"] == "Caja oficina"

        # caja de otra empresa no debe aceptarse
        otra_company = test_company.__class__(id=uuid4(), name="Otra", tax_id="XAXX010101000")
        db_session.add(otra_company)
        await db_session.commit()
        caja_ajena = CajaChicaModel(
            id=uuid4(),
            company_id=otra_company.id,
            responsable_id=usuario_de_prueba.id,
            nombre="Ajena",
            monto_inicial=0,
            saldo_actual=0,
            umbral_alerta=0,
            estado="abierta",
        )
        db_session.add(caja_ajena)
        await db_session.commit()

        bad = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={"tipo": "caja_chica", "nombre": "No debe", "caja_chica_id": str(caja_ajena.id)},
        )
        assert bad.status_code == 404

    @pytest.mark.asyncio
    async def test_rechaza_payload_incoherente_y_no_expone_cuenta_completa(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(
            db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN
        )
        _, cuenta = await _crear_banco_y_cuenta(db_session, company_id=test_company.id)
        headers = {"X-Company-ID": str(test_company.id)}

        bad = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={"tipo": "efectivo", "nombre": "Mala", "bank_account_id": str(cuenta.id)},
        )
        assert bad.status_code == 422

        ok = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={"tipo": "cuenta_bancaria", "nombre": "Cuenta", "bank_account_id": str(cuenta.id)},
        )
        assert ok.status_code == 201
        assert "01234567890123" not in ok.text
        assert "012180001234567890" not in ok.text
