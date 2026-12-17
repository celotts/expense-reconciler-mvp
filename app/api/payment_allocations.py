"""API de liquidaciones/asignaciones de pago (3C).

La empresa se toma de la sesion activa. No acepta `company_id` en el body.
La idempotencia se soporta por header `Idempotency-Key` (o por el campo
`idempotency_key` del body, que debe coincidir si ambos vienen).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.deps import EmpresaActiva, RolEnEmpresa, UsuarioActual
from app.core.enums import EstadoAsignacionPago
from app.models.bank_transaction import BankTransactionModel
from app.models.caja_chica import MovimientoCajaModel
from app.models.payment_source import PaymentSourceModel
from app.models.ticket_payment_allocation import TicketPaymentAllocationModel
from app.schemas.payment_allocation import (
    PaymentAllocationApplyIn,
    PaymentAllocationApplyRequest,
    PaymentAllocationResponse,
    PaymentAllocationResult,
    PaymentAllocationRevertIn,
    PaymentAllocationRevertRequest,
)
from app.services.auditoria import registrar_auditoria
from app.services.bancos_service import enmascarar
from app.services.payment_allocation_service import (
    ErrorAsignacionPago,
    aplicar_asignacion_pago,
    revertir_asignacion_pago,
)

router = APIRouter(tags=["Payment Allocations"])


def _rol_str(rol) -> str | None:
    return rol.value if hasattr(rol, "value") else (str(rol) if rol else None)


def _response(modelo: TicketPaymentAllocationModel) -> PaymentAllocationResponse:
    fuente = modelo.payment_source
    tx = modelo.bank_transaction
    mov_caja = modelo.movimiento_caja
    cuenta_masked = None
    ultimos4 = None
    if tx is not None and tx.cuenta is not None:
        cuenta_masked = enmascarar(tx.cuenta.numero_cuenta)
        ultimos4 = tx.cuenta.ultimos4
    return PaymentAllocationResponse(
        id=modelo.id,
        company_id=modelo.company_id,
        ticket_id=modelo.ticket_id,
        payment_source_id=modelo.payment_source_id,
        payment_source_nombre=fuente.nombre if fuente else None,
        payment_source_tipo=fuente.tipo if fuente else None,
        bank_transaction_id=modelo.bank_transaction_id,
        bank_transaction_amount=tx.amount if tx else None,
        bank_transaction_date=tx.transaction_date if tx else None,
        bank_transaction_referencia=tx.reference if tx else None,
        bank_transaction_cuenta_masked=cuenta_masked,
        bank_transaction_cuenta_ultimos4=ultimos4,
        movimiento_caja_id=modelo.movimiento_caja_id,
        movimiento_caja_tipo=mov_caja.tipo if mov_caja else None,
        allocated_amount=modelo.allocated_amount,
        currency=modelo.currency,
        allocation_date=modelo.allocation_date,
        status=EstadoAsignacionPago(modelo.status),
        notes=modelo.notes,
        created_by=modelo.created_by,
        created_at=modelo.created_at,
        reverted_by=modelo.reverted_by,
        reverted_at=modelo.reverted_at,
        idempotency_key=modelo.idempotency_key,
        source_hash=modelo.source_hash,
    )


async def _cargar_asignacion(
    db: AsyncSession, *, company_id: UUID, allocation_id: UUID
) -> TicketPaymentAllocationModel | None:
    stmt = (
        select(TicketPaymentAllocationModel)
        .options(
            selectinload(TicketPaymentAllocationModel.payment_source),
            selectinload(TicketPaymentAllocationModel.bank_transaction).selectinload(BankTransactionModel.cuenta),
            selectinload(TicketPaymentAllocationModel.movimiento_caja),
        )
        .where(
            TicketPaymentAllocationModel.id == allocation_id,
            TicketPaymentAllocationModel.company_id == company_id,
        )
    )
    return (await db.execute(stmt)).scalar_one_or_none()


@router.post("/", response_model=PaymentAllocationResult, status_code=status.HTTP_201_CREATED)
async def crear_asignacion_pago(
    datos: PaymentAllocationApplyIn,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
) -> PaymentAllocationResult:
    key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
    if key and datos.idempotency_key and key != datos.idempotency_key:
        raise HTTPException(status_code=409, detail="La Idempotency-Key del header no coincide con el body")
    payload = datos.model_dump()
    if key and not payload.get("idempotency_key"):
        payload["idempotency_key"] = key
    elif key and payload.get("idempotency_key"):
        payload["idempotency_key"] = key
    payload["company_id"] = empresa
    request = PaymentAllocationApplyRequest(**payload)
    try:
        resultado = await aplicar_asignacion_pago(db, request, created_by=usuario.id)
        asignacion = await _cargar_asignacion(db, company_id=empresa, allocation_id=resultado.allocation_id)
        if asignacion is None:
            raise HTTPException(status_code=500, detail="No se pudo cargar la asignación creada")
        await registrar_auditoria(
            accion="aplicar_asignacion_pago" if not resultado.idempotent else "reintentar_asignacion_pago_idempotente",
            modulo="payment_allocations",
            usuario_id=str(usuario.id),
            rol=_rol_str(rol),
            registro_afectado=str(asignacion.id),
            detalles={
                "descripcion": (
                    "Aplicó asignación de pago" if not resultado.idempotent else "Reintentó asignación de pago idempotente"
                ),
                "company_id": str(empresa),
                "ticket_id": str(asignacion.ticket_id),
                "payment_source_id": str(asignacion.payment_source_id),
                "bank_transaction_id": str(asignacion.bank_transaction_id) if asignacion.bank_transaction_id else None,
                "movimiento_caja_id": str(asignacion.movimiento_caja_id) if asignacion.movimiento_caja_id else None,
                "allocated_amount": str(asignacion.allocated_amount),
                "currency": asignacion.currency,
                "allocation_date": str(asignacion.allocation_date),
                "status": asignacion.status,
                "idempotency_key": asignacion.idempotency_key,
                "source_hash": asignacion.source_hash,
                "idempotent": resultado.idempotent,
            },
            db=db,
        )
        await db.commit()
        return resultado
    except ErrorAsignacionPago as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Conflicto de idempotencia o integridad en la asignación") from exc


@router.get("/", response_model=list[PaymentAllocationResponse])
async def listar_asignaciones_pago(
    empresa: EmpresaActiva,
    ticket_id: UUID | None = Query(default=None),
    status_filter: EstadoAsignacionPago | None = Query(default=None, alias="status"),
    db: AsyncSession = Depends(get_db),
) -> list[PaymentAllocationResponse]:
    stmt = (
        select(TicketPaymentAllocationModel)
        .options(
            selectinload(TicketPaymentAllocationModel.payment_source),
            selectinload(TicketPaymentAllocationModel.bank_transaction).selectinload(BankTransactionModel.cuenta),
            selectinload(TicketPaymentAllocationModel.movimiento_caja),
        )
        .where(TicketPaymentAllocationModel.company_id == empresa)
        .order_by(TicketPaymentAllocationModel.created_at.desc(), TicketPaymentAllocationModel.id.desc())
    )
    if ticket_id is not None:
        stmt = stmt.where(TicketPaymentAllocationModel.ticket_id == ticket_id)
    if status_filter is not None:
        stmt = stmt.where(TicketPaymentAllocationModel.status == status_filter.value)
    filas = list((await db.execute(stmt)).scalars().all())
    return [_response(f) for f in filas]


@router.get("/by-ticket/{ticket_id}", response_model=list[PaymentAllocationResponse])
async def listar_asignaciones_por_ticket(
    ticket_id: UUID,
    empresa: EmpresaActiva,
    db: AsyncSession = Depends(get_db),
) -> list[PaymentAllocationResponse]:
    return await listar_asignaciones_pago(empresa=empresa, ticket_id=ticket_id, status_filter=None, db=db)


@router.post("/{allocation_id}/revert", response_model=PaymentAllocationResult)
async def revertir_asignacion(
    allocation_id: UUID,
    datos: PaymentAllocationRevertIn,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> PaymentAllocationResult:
    if datos.allocation_id != allocation_id:
        raise HTTPException(status_code=409, detail="El allocation_id del body no coincide con la ruta")
    payload = datos.model_dump()
    payload["company_id"] = empresa
    request = PaymentAllocationRevertRequest(**payload)
    try:
        resultado = await revertir_asignacion_pago(db, request, reverted_by=usuario.id)
        asignacion = await _cargar_asignacion(db, company_id=empresa, allocation_id=resultado.allocation_id)
        if asignacion is None:
            raise HTTPException(status_code=404, detail="La asignación no existe")
        await registrar_auditoria(
            accion="revertir_asignacion_pago" if not resultado.idempotent else "reintentar_reversion_asignacion_idempotente",
            modulo="payment_allocations",
            usuario_id=str(usuario.id),
            rol=_rol_str(rol),
            registro_afectado=str(asignacion.id),
            detalles={
                "descripcion": (
                    "Revirtió asignación de pago" if not resultado.idempotent else "Reintentó reversión idempotente"
                ),
                "company_id": str(empresa),
                "allocation_id": str(asignacion.id),
                "ticket_id": str(asignacion.ticket_id),
                "reason": datos.reason,
                "status": asignacion.status,
                "idempotent": resultado.idempotent,
            },
            db=db,
        )
        await db.commit()
        return resultado
    except ErrorAsignacionPago as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
