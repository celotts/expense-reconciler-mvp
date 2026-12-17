from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.enums import RolEmpresa
from app.models.bank_transaction import BankTransactionModel
from app.models.caja_chica import CajaChicaModel, MovimientoCajaModel
from app.models.payment_source import PaymentSourceModel
from app.models.ticket import TicketModel
from app.models.usuario_empresa import UsuarioEmpresaModel


BASE = "/api/v1/payment-allocations"


async def _membresia(db_session, *, user_id, company_id, rol: RolEmpresa):
    db_session.add(UsuarioEmpresaModel(user_id=user_id, company_id=company_id, rol=rol.value, activo=True))
    await db_session.commit()


async def _ticket(db_session, *, company_id, total="100.00"):
    t = TicketModel(
        id=uuid4(),
        company_id=company_id,
        provider_name="Proveedor",
        total_amount=Decimal(total),
        expense_date=date(2026, 1, 10),
    )
    db_session.add(t)
    await db_session.commit()
    return t


async def _fuente(db_session, *, company_id, tipo="efectivo", nombre="Efectivo", caja_chica_id=None):
    f = PaymentSourceModel(
        id=uuid4(),
        company_id=company_id,
        tipo=tipo,
        nombre=nombre,
        moneda="MXN",
        activo=True,
        caja_chica_id=caja_chica_id,
    )
    db_session.add(f)
    await db_session.commit()
    return f


async def _mov_banco(db_session, *, company_id, amount="-60.00"):
    tx = BankTransactionModel(
        id=uuid4(),
        company_id=company_id,
        transaction_date=date(2026, 1, 10),
        amount=Decimal(amount),
        description="Cargo",
        reference="R1",
        movement_kind="cargo_operativo",
        movement_kind_source="manual",
        exclude_from_reconciliation=False,
    )
    db_session.add(tx)
    await db_session.commit()
    return tx


class TestPaymentAllocationsAPI:
    @pytest.mark.asyncio
    async def test_crear_asignacion_idempotente_por_header_y_consultar_por_ticket(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN)
        ticket = await _ticket(db_session, company_id=test_company.id, total="100.00")
        fuente = await _fuente(db_session, company_id=test_company.id)
        tx = await _mov_banco(db_session, company_id=test_company.id, amount="-60.00")
        headers = {"X-Company-ID": str(test_company.id), "Idempotency-Key": "k-1"}

        payload = {
            "ticket_id": str(ticket.id),
            "payment_source_id": str(fuente.id),
            "bank_transaction_id": str(tx.id),
            "allocated_amount": "60.00",
            "currency": "MXN",
            "allocation_date": "2026-01-10",
            "notes": "Pago parcial",
        }
        r1 = await async_client.post(f"{BASE}/", headers=headers, json=payload)
        assert r1.status_code == 201, r1.text
        b1 = r1.json()
        assert b1["ticket_paid_amount"] == "60.00"
        assert b1["ticket_payment_status"] == "parcialmente_pagado"
        assert b1["idempotent"] is False

        r2 = await async_client.post(f"{BASE}/", headers=headers, json=payload)
        assert r2.status_code == 201, r2.text
        b2 = r2.json()
        assert b2["allocation_id"] == b1["allocation_id"]
        assert b2["idempotent"] is True

        listado = await async_client.get(f"{BASE}/by-ticket/{ticket.id}", headers={"X-Company-ID": str(test_company.id)})
        assert listado.status_code == 200
        items = listado.json()
        assert len(items) == 1
        assert items[0]["id"] == b1["allocation_id"]
        assert items[0]["ticket_id"] == str(ticket.id)
        assert items[0]["bank_transaction_id"] == str(tx.id)
        assert items[0]["payment_source_nombre"] == "Efectivo"

    @pytest.mark.asyncio
    async def test_revertir_asignacion_actualiza_estado_ticket(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN)
        ticket = await _ticket(db_session, company_id=test_company.id, total="50.00")
        fuente = await _fuente(db_session, company_id=test_company.id)
        headers = {"X-Company-ID": str(test_company.id)}

        creada = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={
                "ticket_id": str(ticket.id),
                "payment_source_id": str(fuente.id),
                "allocated_amount": "50.00",
                "currency": "MXN",
                "allocation_date": "2026-01-10",
            },
        )
        assert creada.status_code == 201
        allocation_id = creada.json()["allocation_id"]

        rev = await async_client.post(
            f"{BASE}/{allocation_id}/revert",
            headers=headers,
            json={"allocation_id": allocation_id, "reason": "captura duplicada"},
        )
        assert rev.status_code == 200, rev.text
        body = rev.json()
        assert body["ticket_paid_amount"] == "0.00"
        assert body["ticket_payment_status"] == "pendiente_pago"
        assert body["idempotent"] is False

        detalle = await async_client.get(f"{BASE}/by-ticket/{ticket.id}", headers=headers)
        assert detalle.status_code == 200
        assert detalle.json()[0]["status"] == "revertido"
        assert detalle.json()[0]["reverted_at"] is not None

    @pytest.mark.asyncio
    async def test_no_permite_sobrepago_ni_asignar_fuente_ajena(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN)
        ticket = await _ticket(db_session, company_id=test_company.id, total="30.00")
        fuente = await _fuente(db_session, company_id=test_company.id)
        headers = {"X-Company-ID": str(test_company.id)}
        ticket_id = str(ticket.id)
        fuente_id = str(fuente.id)

        ok = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={
                "ticket_id": ticket_id,
                "payment_source_id": fuente_id,
                "allocated_amount": "20.00",
                "currency": "MXN",
                "allocation_date": "2026-01-10",
            },
        )
        assert ok.status_code == 201

        sobre = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={
                "ticket_id": ticket_id,
                "payment_source_id": fuente_id,
                "allocated_amount": "15.00",
                "currency": "MXN",
                "allocation_date": "2026-01-10",
            },
        )
        assert sobre.status_code == 409
        assert "excede" in sobre.json()["detail"].lower()

        # fuente de otra empresa
        otra = type(test_company)(id=uuid4(), name="Otra SA", tax_id="XAXX010101001")
        db_session.add(otra)
        await db_session.flush()
        fuente_ajena = PaymentSourceModel(
            id=uuid4(),
            company_id=otra.id,
            tipo="efectivo",
            nombre="Ajena",
            moneda="MXN",
            activo=True,
        )
        db_session.add(fuente_ajena)
        await db_session.commit()
        await db_session.refresh(usuario_de_prueba)
        fuente_ajena_id = str(fuente_ajena.id)
        bad = await async_client.post(
            f"{BASE}/",
            headers=headers,
            json={
                "ticket_id": ticket_id,
                "payment_source_id": fuente_ajena_id,
                "allocated_amount": "10.00",
                "currency": "MXN",
                "allocation_date": "2026-01-10",
            },
        )
        assert bad.status_code == 404

    @pytest.mark.asyncio
    async def test_idempotency_key_conflicto_con_payload_distinto(
        self, async_client, db_session, test_company, usuario_de_prueba
    ):
        await _membresia(db_session, user_id=usuario_de_prueba.id, company_id=test_company.id, rol=RolEmpresa.ADMIN)
        ticket = await _ticket(db_session, company_id=test_company.id, total="100.00")
        fuente = await _fuente(db_session, company_id=test_company.id)
        headers = {"X-Company-ID": str(test_company.id), "Idempotency-Key": "misma"}

        p1 = {
            "ticket_id": str(ticket.id),
            "payment_source_id": str(fuente.id),
            "allocated_amount": "10.00",
            "currency": "MXN",
            "allocation_date": "2026-01-10",
        }
        p2 = {**p1, "allocated_amount": "11.00"}
        r1 = await async_client.post(f"{BASE}/", headers=headers, json=p1)
        assert r1.status_code == 201
        r2 = await async_client.post(f"{BASE}/", headers=headers, json=p2)
        assert r2.status_code == 409
