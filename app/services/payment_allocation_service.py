"""Servicio de liquidacion/asignacion de pagos (determinista).

Reglas clave:
- Siempre valida `company_id` y pertenencia de ticket/fuente/movimiento.
- Montos en Decimal con ROUND_HALF_UP a centavos.
- Idempotencia por (company_id, idempotency_key) y por source_hash.
- No permite sobrepago ni usar movimientos bancarios excluidos/no elegibles.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import (
    EstadoAsignacionPago,
    EstadoPagoTicket,
    TipoMovimientoBancario,
)
from app.core.time import utcnow
from app.models.bank_transaction import BankTransactionModel
from app.models.caja_chica import MovimientoCajaModel
from app.models.payment_source import PaymentSourceModel
from app.models.ticket import TicketModel
from app.models.ticket_payment_allocation import TicketPaymentAllocationModel
from app.schemas.payment_allocation import (
    PaymentAllocationApplyRequest,
    PaymentAllocationResult,
    PaymentAllocationRevertRequest,
)

CENTAVOS = Decimal("0.01")

MOVIMIENTOS_BANCARIOS_NO_ELEGIBLES = {
    TipoMovimientoBancario.TRANSFERENCIA_INTERNA.value,
    TipoMovimientoBancario.FONDEO_CAJA_CHICA.value,
    TipoMovimientoBancario.RETIRO_CAJA_CHICA.value,
    TipoMovimientoBancario.COMISION_BANCARIA.value,
    TipoMovimientoBancario.PAGO_TARJETA.value,
    TipoMovimientoBancario.AJUSTE_BANCARIO.value,
    TipoMovimientoBancario.INTERES_BANCARIO.value,
    TipoMovimientoBancario.IMPUESTO_BANCARIO.value,
}


class ErrorAsignacionPago(Exception):
    def __init__(self, detail: str, status_code: int = 409) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _q2(valor: Decimal | int | str) -> Decimal:
    return Decimal(str(valor)).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def calcular_estado_pago(total: Decimal, pagado: Decimal) -> EstadoPagoTicket:
    total_q = _q2(total)
    pagado_q = _q2(pagado)
    if pagado_q <= Decimal("0.00"):
        return EstadoPagoTicket.PENDIENTE_PAGO
    if pagado_q < total_q:
        return EstadoPagoTicket.PARCIALMENTE_PAGADO
    return EstadoPagoTicket.PAGADO


def construir_source_hash(request: PaymentAllocationApplyRequest) -> str:
    payload = {
        "company_id": str(request.company_id),
        "ticket_id": str(request.ticket_id),
        "payment_source_id": str(request.payment_source_id),
        "bank_transaction_id": str(request.bank_transaction_id) if request.bank_transaction_id else None,
        "movimiento_caja_id": str(request.movimiento_caja_id) if request.movimiento_caja_id else None,
        "allocated_amount": str(_q2(request.allocated_amount)),
        "currency": request.currency.upper(),
        "allocation_date": request.allocation_date.isoformat(),
    }
    canonico = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


async def _obtener_ticket(db: AsyncSession, *, company_id: UUID, ticket_id: UUID) -> TicketModel:
    ticket = (await db.execute(select(TicketModel).where(TicketModel.id == ticket_id))).scalar_one_or_none()
    if ticket is None or ticket.company_id != company_id:
        raise ErrorAsignacionPago("El ticket no existe en la empresa.", 404)
    return ticket


async def _obtener_fuente(db: AsyncSession, *, company_id: UUID, payment_source_id: UUID) -> PaymentSourceModel:
    fuente = (
        await db.execute(select(PaymentSourceModel).where(PaymentSourceModel.id == payment_source_id))
    ).scalar_one_or_none()
    if fuente is None or fuente.company_id != company_id:
        raise ErrorAsignacionPago("La fuente de pago no existe en la empresa.", 404)
    if not fuente.activo:
        raise ErrorAsignacionPago("La fuente de pago está inactiva.", 409)
    return fuente


async def _obtener_movimiento_bancario(
    db: AsyncSession, *, company_id: UUID, bank_transaction_id: UUID
) -> BankTransactionModel:
    tx = (
        await db.execute(select(BankTransactionModel).where(BankTransactionModel.id == bank_transaction_id))
    ).scalar_one_or_none()
    if tx is None or tx.company_id != company_id:
        raise ErrorAsignacionPago("El movimiento bancario no existe en la empresa.", 404)
    if bool(getattr(tx, "exclude_from_reconciliation", False)):
        raise ErrorAsignacionPago("El movimiento bancario está excluido de conciliación/liquidación.", 409)
    kind = getattr(tx, "movement_kind", None) or TipoMovimientoBancario.PENDIENTE_CLASIFICAR.value
    if kind in MOVIMIENTOS_BANCARIOS_NO_ELEGIBLES:
        raise ErrorAsignacionPago("El movimiento bancario no es elegible para liquidar tickets.", 409)
    if _q2(tx.amount) >= Decimal("0.00"):
        # Para liquidar gasto se espera cargo (negativo). Evita usar abonos por error.
        raise ErrorAsignacionPago("Solo cargos bancarios (monto negativo) pueden liquidar tickets.", 409)
    return tx


async def _obtener_movimiento_caja(
    db: AsyncSession, *, company_id: UUID, movimiento_caja_id: UUID
) -> MovimientoCajaModel:
    mov = (
        await db.execute(select(MovimientoCajaModel).where(MovimientoCajaModel.id == movimiento_caja_id))
    ).scalar_one_or_none()
    if mov is None or mov.company_id != company_id:
        raise ErrorAsignacionPago("El movimiento de caja chica no existe en la empresa.", 404)
    return mov


async def _suma_aplicada_ticket(db: AsyncSession, *, company_id: UUID, ticket_id: UUID) -> Decimal:
    rows = (
        await db.execute(
            select(TicketPaymentAllocationModel.allocated_amount).where(
                TicketPaymentAllocationModel.company_id == company_id,
                TicketPaymentAllocationModel.ticket_id == ticket_id,
                TicketPaymentAllocationModel.status == EstadoAsignacionPago.APLICADO.value,
            )
        )
    ).scalars().all()
    total = sum((_q2(monto) for monto in rows), Decimal("0.00"))
    return _q2(total)


async def _recalcular_ticket_pago(db: AsyncSession, *, ticket: TicketModel, company_id: UUID) -> None:
    pagado = await _suma_aplicada_ticket(db, company_id=company_id, ticket_id=ticket.id)
    total = _q2(ticket.total_amount or Decimal("0.00"))
    estado = calcular_estado_pago(total, pagado)
    ticket.paid_amount = pagado
    ticket.payment_status = estado.value
    ticket.last_payment_at = utcnow() if pagado > Decimal("0.00") else None


async def _buscar_idempotente(
    db: AsyncSession, *, company_id: UUID, idempotency_key: str | None, source_hash: str
) -> TicketPaymentAllocationModel | None:
    if idempotency_key:
        por_key = (
            await db.execute(
                select(TicketPaymentAllocationModel).where(
                    TicketPaymentAllocationModel.company_id == company_id,
                    TicketPaymentAllocationModel.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if por_key is not None:
            return por_key
    por_hash = (
        await db.execute(
            select(TicketPaymentAllocationModel).where(
                TicketPaymentAllocationModel.company_id == company_id,
                TicketPaymentAllocationModel.source_hash == source_hash,
                TicketPaymentAllocationModel.status == EstadoAsignacionPago.APLICADO.value,
            )
        )
    ).scalar_one_or_none()
    return por_hash


def _resultado(allocation: TicketPaymentAllocationModel, ticket: TicketModel, *, idempotent: bool) -> PaymentAllocationResult:
    return PaymentAllocationResult(
        allocation_id=allocation.id,
        ticket_id=allocation.ticket_id,
        payment_source_id=allocation.payment_source_id,
        status=allocation.status,
        allocated_amount=_q2(allocation.allocated_amount),
        ticket_paid_amount=_q2(ticket.paid_amount or Decimal("0.00")),
        ticket_payment_status=ticket.payment_status,
        idempotent=idempotent,
    )


async def aplicar_asignacion_pago(
    db: AsyncSession,
    request: PaymentAllocationApplyRequest,
    *,
    created_by: UUID | None = None,
) -> PaymentAllocationResult:
    company_id = request.company_id
    if company_id is None:
        raise ErrorAsignacionPago("company_id es obligatorio.", 400)

    monto = _q2(request.allocated_amount)
    if monto <= Decimal("0.00"):
        raise ErrorAsignacionPago("El monto asignado debe ser mayor a cero.", 400)
    if request.bank_transaction_id and request.movimiento_caja_id:
        raise ErrorAsignacionPago("No se puede ligar una asignación a banco y caja chica a la vez.", 400)

    ticket = await _obtener_ticket(db, company_id=company_id, ticket_id=request.ticket_id)
    fuente = await _obtener_fuente(db, company_id=company_id, payment_source_id=request.payment_source_id)

    if request.bank_transaction_id:
        await _obtener_movimiento_bancario(db, company_id=company_id, bank_transaction_id=request.bank_transaction_id)
    if request.movimiento_caja_id:
        mov_caja = await _obtener_movimiento_caja(db, company_id=company_id, movimiento_caja_id=request.movimiento_caja_id)
        # Si la fuente es de caja chica, debe corresponder a la misma caja.
        if fuente.caja_chica_id and mov_caja.caja_chica_id != fuente.caja_chica_id:
            raise ErrorAsignacionPago("El movimiento de caja no pertenece a la fuente de pago.", 409)

    source_hash = construir_source_hash(request)
    existente = await _buscar_idempotente(
        db,
        company_id=company_id,
        idempotency_key=request.idempotency_key,
        source_hash=source_hash,
    )
    if existente is not None:
        # Si la key existe pero apunta a otro payload, es conflicto de idempotencia.
        if request.idempotency_key and existente.idempotency_key == request.idempotency_key and existente.source_hash != source_hash:
            raise ErrorAsignacionPago("La idempotency_key ya fue usada con otro payload.", 409)
        await _recalcular_ticket_pago(db, ticket=ticket, company_id=company_id)
        await db.flush()
        return _resultado(existente, ticket, idempotent=True)

    pagado_actual = await _suma_aplicada_ticket(db, company_id=company_id, ticket_id=ticket.id)
    total_ticket = _q2(ticket.total_amount or Decimal("0.00"))
    nuevo_pagado = _q2(pagado_actual + monto)
    if nuevo_pagado > total_ticket:
        raise ErrorAsignacionPago("La asignación excede el total del ticket.", 409)

    allocation = TicketPaymentAllocationModel(
        company_id=company_id,
        ticket_id=ticket.id,
        payment_source_id=fuente.id,
        bank_transaction_id=request.bank_transaction_id,
        movimiento_caja_id=request.movimiento_caja_id,
        allocated_amount=monto,
        currency=request.currency.upper(),
        allocation_date=request.allocation_date,
        status=EstadoAsignacionPago.APLICADO.value,
        notes=request.notes,
        created_by=created_by,
        idempotency_key=request.idempotency_key,
        source_hash=source_hash,
    )
    db.add(allocation)
    await db.flush()

    ticket.paid_amount = nuevo_pagado
    ticket.payment_status = calcular_estado_pago(total_ticket, nuevo_pagado).value
    ticket.last_payment_at = utcnow()
    await db.flush()
    return _resultado(allocation, ticket, idempotent=False)


async def revertir_asignacion_pago(
    db: AsyncSession,
    request: PaymentAllocationRevertRequest,
    *,
    reverted_by: UUID | None = None,
) -> PaymentAllocationResult:
    company_id = request.company_id
    allocation = (
        await db.execute(
            select(TicketPaymentAllocationModel).where(TicketPaymentAllocationModel.id == request.allocation_id)
        )
    ).scalar_one_or_none()
    if allocation is None or allocation.company_id != company_id:
        raise ErrorAsignacionPago("La asignación no existe en la empresa.", 404)

    ticket = await _obtener_ticket(db, company_id=company_id, ticket_id=allocation.ticket_id)

    if allocation.status == EstadoAsignacionPago.REVERTIDO.value:
        await _recalcular_ticket_pago(db, ticket=ticket, company_id=company_id)
        await db.flush()
        return _resultado(allocation, ticket, idempotent=True)

    allocation.status = EstadoAsignacionPago.REVERTIDO.value
    allocation.reverted_at = utcnow()
    allocation.reverted_by = reverted_by
    if request.reason:
        marca = f"[REVERSIÓN] {request.reason}"
        allocation.notes = f"{allocation.notes}\n{marca}".strip() if allocation.notes else marca

    await _recalcular_ticket_pago(db, ticket=ticket, company_id=company_id)
    await db.flush()
    return _resultado(allocation, ticket, idempotent=False)
