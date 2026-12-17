from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.enums import EstadoAsignacionPago, EstadoPagoTicket, TipoFuentePago, TipoMovimientoBancario
from app.models.bank_transaction import BankTransactionModel
from app.models.caja_chica import CajaChicaModel, MovimientoCajaModel
from app.models.payment_source import PaymentSourceModel
from app.models.ticket import TicketModel
from app.schemas.payment_allocation import PaymentAllocationApplyRequest, PaymentAllocationRevertRequest
from app.services.payment_allocation_service import (
    ErrorAsignacionPago,
    aplicar_asignacion_pago,
    construir_source_hash,
    revertir_asignacion_pago,
)


async def _ticket(db, company_id, total="100.00"):
    t = TicketModel(
        id=uuid4(),
        company_id=company_id,
        provider_name="P",
        total_amount=Decimal(total),
        expense_date=date(2026, 1, 10),
    )
    db.add(t)
    await db.flush()
    return t


async def _fuente(db, company_id, tipo=TipoFuentePago.OTRO.value, **kwargs):
    f = PaymentSourceModel(
        id=uuid4(),
        company_id=company_id,
        tipo=tipo,
        nombre="Fuente",
        moneda="MXN",
        activo=kwargs.pop("activo", True),
        bank_account_id=kwargs.pop("bank_account_id", None),
        caja_chica_id=kwargs.pop("caja_chica_id", None),
        referencia_masked=kwargs.pop("referencia_masked", None),
    )
    db.add(f)
    await db.flush()
    return f


async def _bank_tx(db, company_id, amount="-100.00", **kwargs):
    tx = BankTransactionModel(
        id=uuid4(),
        company_id=company_id,
        transaction_date=date(2026, 1, 10),
        amount=Decimal(amount),
        description=kwargs.pop("description", "CARGO"),
        is_reconciled=False,
        movement_kind=kwargs.pop("movement_kind", TipoMovimientoBancario.CARGO_OPERATIVO.value),
        exclude_from_reconciliation=kwargs.pop("exclude_from_reconciliation", False),
    )
    for k, v in kwargs.items():
        setattr(tx, k, v)
    db.add(tx)
    await db.flush()
    return tx


class TestPaymentAllocationService:
    @pytest.mark.asyncio
    async def test_aplica_asignacion_y_actualiza_ticket(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(db_session, test_company.id, "-60.00")

        res = await aplicar_asignacion_pago(
            db_session,
            PaymentAllocationApplyRequest(
                company_id=test_company.id,
                ticket_id=ticket.id,
                payment_source_id=fuente.id,
                bank_transaction_id=tx.id,
                allocated_amount=Decimal("60.00"),
                currency="MXN",
                allocation_date=date(2026, 1, 10),
                idempotency_key="k-1",
            ),
            created_by=None,
        )

        assert res.idempotent is False
        assert res.ticket_paid_amount == Decimal("60.00")
        assert res.ticket_payment_status == EstadoPagoTicket.PARCIALMENTE_PAGADO.value
        assert ticket.paid_amount == Decimal("60.00")
        assert ticket.payment_status == EstadoPagoTicket.PARCIALMENTE_PAGADO.value

    @pytest.mark.asyncio
    async def test_idempotencia_por_key_misma_respuesta(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(db_session, test_company.id, "-100.00")
        req = PaymentAllocationApplyRequest(
            company_id=test_company.id,
            ticket_id=ticket.id,
            payment_source_id=fuente.id,
            bank_transaction_id=tx.id,
            allocated_amount=Decimal("100.00"),
            currency="MXN",
            allocation_date=date(2026, 1, 10),
            idempotency_key="same-key",
        )

        r1 = await aplicar_asignacion_pago(db_session, req)
        r2 = await aplicar_asignacion_pago(db_session, req)

        assert r1.allocation_id == r2.allocation_id
        assert r2.idempotent is True
        assert ticket.paid_amount == Decimal("100.00")
        assert ticket.payment_status == EstadoPagoTicket.PAGADO.value

    @pytest.mark.asyncio
    async def test_idempotency_key_reusada_con_payload_distinto_falla(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(db_session, test_company.id, "-100.00")
        base = dict(
            company_id=test_company.id,
            ticket_id=ticket.id,
            payment_source_id=fuente.id,
            bank_transaction_id=tx.id,
            currency="MXN",
            allocation_date=date(2026, 1, 10),
            idempotency_key="dup-key",
        )
        await aplicar_asignacion_pago(db_session, PaymentAllocationApplyRequest(**base, allocated_amount=Decimal("40.00")))
        with pytest.raises(ErrorAsignacionPago) as exc:
            await aplicar_asignacion_pago(db_session, PaymentAllocationApplyRequest(**base, allocated_amount=Decimal("50.00")))
        assert exc.value.status_code == 409

    @pytest.mark.asyncio
    async def test_bloquea_sobrepago(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(db_session, test_company.id, "-200.00")

        await aplicar_asignacion_pago(
            db_session,
            PaymentAllocationApplyRequest(
                company_id=test_company.id,
                ticket_id=ticket.id,
                payment_source_id=fuente.id,
                bank_transaction_id=tx.id,
                allocated_amount=Decimal("80.00"),
                currency="MXN",
                allocation_date=date(2026, 1, 10),
                idempotency_key="k-80",
            ),
        )
        with pytest.raises(ErrorAsignacionPago) as exc:
            await aplicar_asignacion_pago(
                db_session,
                PaymentAllocationApplyRequest(
                    company_id=test_company.id,
                    ticket_id=ticket.id,
                    payment_source_id=fuente.id,
                    bank_transaction_id=tx.id,
                    allocated_amount=Decimal("30.00"),
                    currency="MXN",
                    allocation_date=date(2026, 1, 10),
                    idempotency_key="k-30",
                ),
            )
        assert exc.value.status_code == 409
        assert ticket.paid_amount == Decimal("80.00")

    @pytest.mark.asyncio
    async def test_bloquea_movimiento_bancario_excluido(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(
            db_session,
            test_company.id,
            "-100.00",
            movement_kind=TipoMovimientoBancario.TRANSFERENCIA_INTERNA.value,
            exclude_from_reconciliation=True,
        )
        with pytest.raises(ErrorAsignacionPago) as exc:
            await aplicar_asignacion_pago(
                db_session,
                PaymentAllocationApplyRequest(
                    company_id=test_company.id,
                    ticket_id=ticket.id,
                    payment_source_id=fuente.id,
                    bank_transaction_id=tx.id,
                    allocated_amount=Decimal("100.00"),
                    currency="MXN",
                    allocation_date=date(2026, 1, 10),
                ),
            )
        assert exc.value.status_code == 409

    @pytest.mark.asyncio
    async def test_bloquea_fuente_de_otra_empresa(self, db_session, test_company):
        other_company = uuid4()
        # create other company row minimal? not needed; FK not enforced in sqlite by default unless setup. easier use test_company and another company model.
        from app.models.company import CompanyModel
        c2 = CompanyModel(id=other_company, name="Otra", tax_id="XAXX010101002")
        db_session.add(c2)
        await db_session.flush()

        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente_otra = await _fuente(db_session, other_company)
        with pytest.raises(ErrorAsignacionPago) as exc:
            await aplicar_asignacion_pago(
                db_session,
                PaymentAllocationApplyRequest(
                    company_id=test_company.id,
                    ticket_id=ticket.id,
                    payment_source_id=fuente_otra.id,
                    allocated_amount=Decimal("50.00"),
                    currency="MXN",
                    allocation_date=date(2026, 1, 10),
                ),
            )
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_revertir_recalcula_ticket(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(db_session, test_company.id, "-100.00")
        aplicada = await aplicar_asignacion_pago(
            db_session,
            PaymentAllocationApplyRequest(
                company_id=test_company.id,
                ticket_id=ticket.id,
                payment_source_id=fuente.id,
                bank_transaction_id=tx.id,
                allocated_amount=Decimal("100.00"),
                currency="MXN",
                allocation_date=date(2026, 1, 10),
                idempotency_key="rev-1",
            ),
        )
        assert ticket.payment_status == EstadoPagoTicket.PAGADO.value

        rev = await revertir_asignacion_pago(
            db_session,
            PaymentAllocationRevertRequest(company_id=test_company.id, allocation_id=aplicada.allocation_id, reason="error"),
        )
        assert rev.status == EstadoAsignacionPago.REVERTIDO.value
        assert rev.ticket_paid_amount == Decimal("0.00")
        assert rev.ticket_payment_status == EstadoPagoTicket.PENDIENTE_PAGO.value
        assert ticket.payment_status == EstadoPagoTicket.PENDIENTE_PAGO.value

    @pytest.mark.asyncio
    async def test_source_hash_es_determinista(self, test_company):
        req = PaymentAllocationApplyRequest(
            company_id=test_company.id,
            ticket_id=uuid4(),
            payment_source_id=uuid4(),
            bank_transaction_id=uuid4(),
            allocated_amount=Decimal("10.00"),
            currency="MXN",
            allocation_date=date(2026, 1, 10),
        )
        assert construir_source_hash(req) == construir_source_hash(req)

    @pytest.mark.asyncio
    async def test_no_acepta_cargo_positivo(self, db_session, test_company):
        ticket = await _ticket(db_session, test_company.id, "100.00")
        fuente = await _fuente(db_session, test_company.id)
        tx = await _bank_tx(db_session, test_company.id, "100.00")  # abono
        with pytest.raises(ErrorAsignacionPago):
            await aplicar_asignacion_pago(
                db_session,
                PaymentAllocationApplyRequest(
                    company_id=test_company.id,
                    ticket_id=ticket.id,
                    payment_source_id=fuente.id,
                    bank_transaction_id=tx.id,
                    allocated_amount=Decimal("100.00"),
                    currency="MXN",
                    allocation_date=date(2026, 1, 10),
                ),
            )
