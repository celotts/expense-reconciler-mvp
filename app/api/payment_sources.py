"""API de fuentes de pago por empresa (3C).

La empresa se toma de la sesion activa (`EmpresaActiva`) y los permisos de
escritura pasan por la guardia global (`/payment-sources` => ADMINISTRAR).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.deps import EmpresaActiva, RolEnEmpresa, UsuarioActual
from app.core.enums import TipoFuentePago
from app.core.time import utcnow
from app.models.banco import CuentaBancariaModel
from app.models.caja_chica import CajaChicaModel
from app.models.payment_source import PaymentSourceModel
from app.schemas.payment_source import (
    PaymentSourceCreate,
    PaymentSourceResponse,
    PaymentSourceUpdate,
)
from app.services.auditoria import registrar_auditoria
from app.services.bancos_service import enmascarar

router = APIRouter(tags=["Payment Sources"])


def _rol_str(rol) -> str | None:
    return rol.value if hasattr(rol, "value") else (str(rol) if rol else None)


def _response(modelo: PaymentSourceModel) -> PaymentSourceResponse:
    cuenta = modelo.bank_account
    caja = modelo.caja_chica
    return PaymentSourceResponse(
        id=modelo.id,
        company_id=modelo.company_id,
        tipo=TipoFuentePago(modelo.tipo),
        nombre=modelo.nombre,
        moneda=modelo.moneda,
        activo=bool(modelo.activo),
        bank_account_id=modelo.bank_account_id,
        caja_chica_id=modelo.caja_chica_id,
        referencia_masked=modelo.referencia_masked,
        cuenta_bancaria_masked=enmascarar(cuenta.numero_cuenta) if cuenta else None,
        cuenta_bancaria_ultimos4=cuenta.ultimos4 if cuenta else None,
        caja_chica_nombre=caja.nombre if caja else None,
        created_by=modelo.created_by,
        created_at=modelo.created_at,
        updated_at=modelo.updated_at,
    )


async def _cargar_fuente(
    db: AsyncSession, *, company_id: UUID, source_id: UUID
) -> PaymentSourceModel | None:
    stmt = (
        select(PaymentSourceModel)
        .options(
            selectinload(PaymentSourceModel.bank_account),
            selectinload(PaymentSourceModel.caja_chica),
        )
        .where(
            PaymentSourceModel.id == source_id,
            PaymentSourceModel.company_id == company_id,
        )
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _validar_referencias(
    db: AsyncSession, *, company_id: UUID, datos: PaymentSourceCreate
) -> tuple[CuentaBancariaModel | None, CajaChicaModel | None]:
    cuenta = None
    caja = None
    if datos.tipo is TipoFuentePago.CUENTA_BANCARIA:
        cuenta = (
            await db.execute(
                select(CuentaBancariaModel).where(
                    CuentaBancariaModel.id == datos.bank_account_id,
                    CuentaBancariaModel.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if cuenta is None:
            raise HTTPException(status_code=404, detail="La cuenta bancaria no existe en la empresa activa")
        if not cuenta.activa:
            raise HTTPException(status_code=409, detail="La cuenta bancaria está inactiva")
    if datos.tipo is TipoFuentePago.CAJA_CHICA:
        caja = (
            await db.execute(
                select(CajaChicaModel).where(
                    CajaChicaModel.id == datos.caja_chica_id,
                    CajaChicaModel.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if caja is None:
            raise HTTPException(status_code=404, detail="La caja chica no existe en la empresa activa")
    return cuenta, caja


def _conflicto_integridad(exc: IntegrityError) -> HTTPException:
    nombre = str(getattr(exc.orig, "diag", None) and exc.orig.diag.constraint_name or exc.orig)
    if "uq_payment_sources_company_bank_account" in nombre:
        return HTTPException(status_code=409, detail="Ya existe una fuente de pago para esa cuenta bancaria")
    if "uq_payment_sources_company_caja_chica" in nombre:
        return HTTPException(status_code=409, detail="Ya existe una fuente de pago para esa caja chica")
    if "uq_payment_sources_company_tipo_nombre" in nombre:
        return HTTPException(status_code=409, detail="Ya existe una fuente de pago con ese nombre y tipo")
    return HTTPException(status_code=409, detail="No se pudo guardar la fuente de pago")


@router.get("/", response_model=list[PaymentSourceResponse])
async def listar_fuentes_pago(
    empresa: EmpresaActiva,
    incluir_inactivas: bool = Query(False),
    tipo: TipoFuentePago | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> list[PaymentSourceResponse]:
    stmt = (
        select(PaymentSourceModel)
        .options(
            selectinload(PaymentSourceModel.bank_account),
            selectinload(PaymentSourceModel.caja_chica),
        )
        .where(PaymentSourceModel.company_id == empresa)
        .order_by(PaymentSourceModel.nombre.asc(), PaymentSourceModel.created_at.asc())
    )
    if not incluir_inactivas:
        stmt = stmt.where(PaymentSourceModel.activo.is_(True))
    if tipo is not None:
        stmt = stmt.where(PaymentSourceModel.tipo == tipo.value)
    filas = list((await db.execute(stmt)).scalars().all())
    return [_response(f) for f in filas]


@router.post("/", response_model=PaymentSourceResponse, status_code=status.HTTP_201_CREATED)
async def crear_fuente_pago(
    datos: PaymentSourceCreate,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> PaymentSourceResponse:
    cuenta, caja = await _validar_referencias(db, company_id=empresa, datos=datos)
    fuente = PaymentSourceModel(
        company_id=empresa,
        tipo=datos.tipo.value,
        nombre=datos.nombre,
        moneda=datos.moneda,
        activo=True,
        bank_account_id=datos.bank_account_id,
        caja_chica_id=datos.caja_chica_id,
        referencia_masked=datos.referencia_masked,
        created_by=usuario.id,
        updated_at=utcnow(),
    )
    db.add(fuente)
    try:
        await db.flush()
        await registrar_auditoria(
            accion="crear_fuente_pago",
            modulo="payment_sources",
            usuario_id=str(usuario.id),
            rol=_rol_str(rol),
            registro_afectado=str(fuente.id),
            detalles={
                "descripcion": f"Creó fuente de pago {fuente.nombre}",
                "company_id": str(empresa),
                "tipo": fuente.tipo,
                "nombre": fuente.nombre,
                "moneda": fuente.moneda,
                "bank_account_id": str(fuente.bank_account_id) if fuente.bank_account_id else None,
                "cuenta_bancaria_ultimos4": cuenta.ultimos4 if cuenta else None,
                "cuenta_bancaria_masked": enmascarar(cuenta.numero_cuenta) if cuenta else None,
                "caja_chica_id": str(fuente.caja_chica_id) if fuente.caja_chica_id else None,
                "caja_chica_nombre": caja.nombre if caja else None,
                "referencia_masked": fuente.referencia_masked,
                "activo": True,
            },
            db=db,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflicto_integridad(exc) from exc
    fuente = await _cargar_fuente(db, company_id=empresa, source_id=fuente.id)
    assert fuente is not None
    return _response(fuente)


@router.patch("/{source_id}", response_model=PaymentSourceResponse)
async def actualizar_fuente_pago(
    source_id: UUID,
    datos: PaymentSourceUpdate,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> PaymentSourceResponse:
    fuente = await _cargar_fuente(db, company_id=empresa, source_id=source_id)
    if fuente is None:
        raise HTTPException(status_code=404, detail="La fuente de pago no existe")
    cambios = datos.model_dump(exclude_unset=True)
    antes = {}
    despues = {}
    for campo, valor in cambios.items():
        anterior = getattr(fuente, campo)
        if anterior != valor:
            antes[campo] = anterior
            setattr(fuente, campo, valor)
            despues[campo] = valor
    if not cambios:
        return _response(fuente)
    fuente.updated_at = utcnow()
    try:
        await registrar_auditoria(
            accion="actualizar_fuente_pago",
            modulo="payment_sources",
            usuario_id=str(usuario.id),
            rol=_rol_str(rol),
            registro_afectado=str(fuente.id),
            detalles={
                "descripcion": f"Actualizó fuente de pago {fuente.nombre}",
                "company_id": str(empresa),
                "tipo": fuente.tipo,
                "campos_modificados": list(cambios.keys()),
                "antes": antes,
                "despues": despues,
            },
            db=db,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflicto_integridad(exc) from exc
    await db.refresh(fuente)
    fuente = await _cargar_fuente(db, company_id=empresa, source_id=source_id)
    assert fuente is not None
    return _response(fuente)


async def _cambiar_estado(
    *,
    source_id: UUID,
    activa: bool,
    empresa: UUID,
    usuario,
    rol,
    db: AsyncSession,
) -> PaymentSourceResponse:
    fuente = await _cargar_fuente(db, company_id=empresa, source_id=source_id)
    if fuente is None:
        raise HTTPException(status_code=404, detail="La fuente de pago no existe")
    antes = bool(fuente.activo)
    fuente.activo = activa
    fuente.updated_at = utcnow()
    if antes != activa:
        await registrar_auditoria(
            accion="reactivar_fuente_pago" if activa else "desactivar_fuente_pago",
            modulo="payment_sources",
            usuario_id=str(usuario.id),
            rol=_rol_str(rol),
            registro_afectado=str(fuente.id),
            detalles={
                "descripcion": ("Reactivó" if activa else "Desactivó") + f" fuente de pago {fuente.nombre}",
                "company_id": str(empresa),
                "tipo": fuente.tipo,
                "activo_antes": antes,
                "activo_despues": activa,
            },
            db=db,
        )
        await db.commit()
        await db.refresh(fuente)
    fuente = await _cargar_fuente(db, company_id=empresa, source_id=source_id)
    assert fuente is not None
    return _response(fuente)


@router.post("/{source_id}/desactivar", response_model=PaymentSourceResponse)
async def desactivar_fuente_pago(
    source_id: UUID,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> PaymentSourceResponse:
    return await _cambiar_estado(
        source_id=source_id, activa=False, empresa=empresa, usuario=usuario, rol=rol, db=db
    )


@router.post("/{source_id}/reactivar", response_model=PaymentSourceResponse)
async def reactivar_fuente_pago(
    source_id: UUID,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> PaymentSourceResponse:
    return await _cambiar_estado(
        source_id=source_id, activa=True, empresa=empresa, usuario=usuario, rol=rol, db=db
    )
