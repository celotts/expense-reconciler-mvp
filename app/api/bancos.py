"""Mantenedor de bancos registrados y cuentas de la empresa.

La autoridad no esta en el front: `guardia_de_permisos` clasifica las escrituras
de `/bancos` como ADMINISTRAR (ver `app/core/deps.py`). Y `company_id` nunca se
lee del cuerpo: la cuenta se crea en la empresa activa de `X-Company-ID`.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import EmpresaActiva, RolEnEmpresa, UsuarioActual, empresa_activa
from app.models.banco import BancoModel, CuentaBancariaModel
from app.schemas.bancos import (
    BancoCreate,
    BancoResponse,
    BancoUpdate,
    CuentaCreate,
    CuentaResponse,
    CuentaUpdate,
)
from app.services import bancos_service

# Igual que en el resto de routers sensibles: la empresa se exige una sola vez
# aqui, no endpoint por endpoint. Los handlers la reciben como `EmpresaActiva`
# por que necesitan el UUID para crear y buscar cuentas.
router = APIRouter(tags=["Bancos"], dependencies=[Depends(empresa_activa)])


def _cuenta_response(cuenta: CuentaBancariaModel) -> CuentaResponse:
    return CuentaResponse(
        id=cuenta.id,
        company_id=cuenta.company_id,
        banco_id=cuenta.banco_id,
        banco_nombre=cuenta.banco.nombre if cuenta.banco else None,
        alias=cuenta.alias,
        numero_cuenta_masked=bancos_service.enmascarar(cuenta.numero_cuenta),
        ultimos4=cuenta.ultimos4,
        clabe_masked=bancos_service.enmascarar(cuenta.clabe),
        activa=cuenta.activa,
        created_at=cuenta.created_at,
    )


@router.get("/", response_model=list[BancoResponse])
async def listar_bancos(
    empresa: EmpresaActiva,
    incluir_inactivos: bool = Query(False),
    db: AsyncSession = Depends(get_db),
) -> list[BancoModel]:
    return await bancos_service.listar_bancos(db, incluir_inactivos=incluir_inactivos)


@router.post("/", response_model=BancoResponse, status_code=status.HTTP_201_CREATED)
async def crear_banco(
    datos: BancoCreate,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> BancoModel:
    try:
        return await bancos_service.crear_banco(
            db, datos, actor_id=usuario.id, actor_rol=rol.value
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


# Antes de `/{banco_id}`: si no, la literal "cuentas" cae en el placeholder UUID
# y responde 422 en vez de 200 (trampa ya documentada para otros routers).
@router.get("/cuentas", response_model=list[CuentaResponse])
async def listar_cuentas(
    empresa: EmpresaActiva,
    incluir_inactivas: bool = Query(False),
    db: AsyncSession = Depends(get_db),
) -> list[CuentaResponse]:
    cuentas = await bancos_service.listar_cuentas(
        db, empresa, incluir_inactivas=incluir_inactivas
    )
    return [_cuenta_response(c) for c in cuentas]


@router.post("/cuentas", response_model=CuentaResponse, status_code=status.HTTP_201_CREATED)
async def crear_cuenta(
    datos: CuentaCreate,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> CuentaResponse:
    try:
        cuenta = await bancos_service.crear_cuenta(
            db, empresa, datos, actor_id=usuario.id, actor_rol=rol.value
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await db.refresh(cuenta, attribute_names=["banco"])
    return _cuenta_response(cuenta)


@router.patch("/cuentas/{cuenta_id}", response_model=CuentaResponse)
async def actualizar_cuenta(
    cuenta_id: UUID,
    datos: CuentaUpdate,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> CuentaResponse:
    cuenta = await bancos_service.cuenta_en_empresa(db, cuenta_id, empresa)
    if cuenta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La cuenta no existe")
    try:
        cuenta = await bancos_service.actualizar_cuenta(
            db, cuenta, datos, actor_id=usuario.id, actor_rol=rol.value
        )
    except ValueError as exc:
        # Numero repetido o sin cuatro digitos: el mensaje dice cual de los dos.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await db.refresh(cuenta, attribute_names=["banco"])
    return _cuenta_response(cuenta)


@router.post("/cuentas/{cuenta_id}/desactivar", response_model=CuentaResponse)
async def desactivar_cuenta(
    cuenta_id: UUID,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> CuentaResponse:
    cuenta = await bancos_service.cuenta_en_empresa(db, cuenta_id, empresa)
    if cuenta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La cuenta no existe")
    cuenta = await bancos_service.cambiar_estado_cuenta(
        db, cuenta, activa=False, actor_id=usuario.id, actor_rol=rol.value
    )
    await db.refresh(cuenta, attribute_names=["banco"])
    return _cuenta_response(cuenta)


@router.patch("/{banco_id}", response_model=BancoResponse)
async def actualizar_banco(
    banco_id: UUID,
    datos: BancoUpdate,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> BancoModel:
    banco = await bancos_service.banco_por_id(db, banco_id)
    if banco is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="El banco no existe")
    try:
        return await bancos_service.actualizar_banco(
            db, banco, datos, actor_id=usuario.id, actor_rol=rol.value
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{banco_id}/desactivar", response_model=BancoResponse)
async def desactivar_banco(
    banco_id: UUID,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> BancoModel:
    banco = await bancos_service.banco_por_id(db, banco_id)
    if banco is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="El banco no existe")
    return await bancos_service.cambiar_estado_banco(
        db, banco, activo=False, actor_id=usuario.id, actor_rol=rol.value
    )
