from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.deps import EmpresaVisible, UsuarioActual
from app.core.permisos import a_rol_de_empresa
from app.models.usuario_empresa import UsuarioEmpresaModel
from app.core.time import utcnow
from app.models.accounting_mapping import AccountingMappingModel
from app.models.bank_transaction import BankTransactionModel
from app.models.reconciliation import ReconciliationModel
from app.models.ticket import TicketModel
from app.schemas.accounting_mapping import (
    AccountingMappingCreate,
    AccountingMappingResponse,
    AccountingMappingUpdate,
)
from app.schemas.reconciliation import (
    ReconciliationCreate,
    ReconciliationResponse,
    ReconciliationRunRequest,
    ReconciliationRunResponse,
    ReconciliationUpdate,
)
from app.services.auditoria import registrar_auditoria
from app.services.export_service import (
    export_generic,
    export_to_contpaqi,
    export_to_excel,
)
from app.services.reconciliation_service import run_reconciliation

router = APIRouter(tags=["Reconciliations"])


def _con_s_relaciones(consulta):
    """Las dos relaciones que necesita `ReconciliationResponse` para serializar."""
    return consulta.options(
        selectinload(ReconciliationModel.ticket),
        selectinload(ReconciliationModel.bank_transaction),
    )


async def _conciliacion_en_empresa(
    db: AsyncSession, reconciliation_id: UUID, empresa: UUID | None
) -> ReconciliationModel:
    """Una conciliacion por id, solo si toca la empresa activa.

    La empresa de la fila no es una columna: se deriva del ticket O del
    movimiento bancario. Un `404` y no un `403` para no confirmar que el id
    ajeno existe. Sin membresias (`empresa is None`) se conserva el contrato
    anterior, igual que en tickets y banco.
    """
    consulta = _con_s_relaciones(
        select(ReconciliationModel)
        .outerjoin(ReconciliationModel.ticket)
        .outerjoin(ReconciliationModel.bank_transaction)
    ).where(ReconciliationModel.id == reconciliation_id)
    if empresa is not None:
        consulta = consulta.where(
            or_(
                TicketModel.company_id == empresa,
                BankTransactionModel.company_id == empresa,
            )
        )
    conciliacion = (await db.execute(consulta)).scalar_one_or_none()
    if conciliacion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La conciliación no existe",
        )
    return conciliacion


async def _mapeo_en_empresa(
    db: AsyncSession, mapping_id: UUID, empresa: UUID | None
) -> AccountingMappingModel:
    """Un mapeo contable por id, solo si es de la empresa activa."""
    consulta = select(AccountingMappingModel).where(
        AccountingMappingModel.id == mapping_id
    )
    if empresa is not None:
        consulta = consulta.where(AccountingMappingModel.company_id == empresa)
    mapeo = (await db.execute(consulta)).scalar_one_or_none()
    if mapeo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No existe el mapeo contable",
        )
    return mapeo


@router.post("/run", response_model=ReconciliationRunResponse)
async def run_reconciliation_engine(
    request: ReconciliationRunRequest,
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    db: AsyncSession = Depends(get_db)
) -> ReconciliationRunResponse:
    """Run the automatic reconciliation engine."""
    response = await run_reconciliation(db, request, empresa_esperada=empresa)
    await registrar_auditoria(
        accion="ejecutar_conciliacion",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        detalles={
            "descripcion": f"Ejecutó conciliación para empresa {request.company_id}",
            "company_id": str(request.company_id),
            "total_tickets": response.total_tickets,
            "total_bank_transactions": response.total_bank_transactions,
            "perfect_matches": response.perfect_matches,
            "manual_review": response.manual_review,
            "discrepancies": response.discrepancies,
            "unmatched_tickets": response.unmatched_tickets,
            "unmatched_bank_transactions": response.unmatched_bank_transactions,
        },
        db=db,
    )
    await db.commit()
    return response


@router.get("/", response_model=list[ReconciliationResponse])
async def list_reconciliations(
    empresa: EmpresaVisible,
    company_id: UUID | None = None,
    match_status: str | None = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
) -> list[ReconciliationModel]:
    """List reconciliations with optional filters.

    Con membresia la empresa activa manda; sin ella se respeta el filtro antiguo.
    """
    company_id = empresa or company_id
    query = select(ReconciliationModel).options(
        selectinload(ReconciliationModel.ticket),
        selectinload(ReconciliationModel.bank_transaction)
    )

    if company_id:
        # La empresa de una conciliacion se deriva del ticket O del movimiento:
        # exigir el ticket la dejaria fuera de su propia lista cuando alguien
        # emparejo solo un cargo bancario. `or_` con dos `outerjoin` la mantiene.
        query = (
            query.outerjoin(ReconciliationModel.ticket)
            .outerjoin(ReconciliationModel.bank_transaction)
            .where(
                or_(
                    TicketModel.company_id == company_id,
                    BankTransactionModel.company_id == company_id,
                )
            )
        )
    if match_status:
        query = query.where(ReconciliationModel.match_status == match_status)
    
    query = query.offset(skip).limit(limit).order_by(ReconciliationModel.matched_at.desc())
    result = await db.execute(query)
    return list(result.scalars().all())




@router.post("/", response_model=ReconciliationResponse, status_code=status.HTTP_201_CREATED)
async def create_reconciliation(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    reconciliation_in: ReconciliationCreate,
    db: AsyncSession = Depends(get_db),
) -> ReconciliationModel:
    """Create a manual reconciliation link."""
    if reconciliation_in.ticket_id:
        consulta = select(TicketModel).where(
            TicketModel.id == reconciliation_in.ticket_id
        )
        if empresa is not None:
            consulta = consulta.where(TicketModel.company_id == empresa)
        ticket_result = await db.execute(consulta)
        if not ticket_result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El ticket no existe"
            )
    
    if reconciliation_in.bank_transaction_id:
        consulta = select(BankTransactionModel).where(
            BankTransactionModel.id == reconciliation_in.bank_transaction_id
        )
        if empresa is not None:
            consulta = consulta.where(BankTransactionModel.company_id == empresa)
        bank_result = await db.execute(consulta)
        bank_tx = bank_result.scalar_one_or_none()
        if not bank_tx:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El movimiento bancario no existe"
            )
        if bank_tx.is_reconciled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Este movimiento bancario ya está conciliado"
            )
        bank_tx.is_reconciled = True
    
    reconciliation = ReconciliationModel(**reconciliation_in.model_dump())
    db.add(reconciliation)
    await db.flush()
    await registrar_auditoria(
        accion="crear_conciliacion_manual",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        registro_afectado=str(reconciliation.id),
        detalles={
            "descripcion": "Creó conciliación manual",
            "company_id": str(empresa) if empresa else None,
            "reconciliation_id": str(reconciliation.id),
            "ticket_id": str(reconciliation.ticket_id) if reconciliation.ticket_id else None,
            "bank_transaction_id": str(reconciliation.bank_transaction_id) if reconciliation.bank_transaction_id else None,
            "match_status": reconciliation.match_status,
        },
        db=db,
    )
    await db.commit()
    await db.refresh(reconciliation)
    
    # Reload with relationships for response
    result = await db.execute(
        select(ReconciliationModel)
        .options(
            selectinload(ReconciliationModel.ticket),
            selectinload(ReconciliationModel.bank_transaction)
        )
        .where(ReconciliationModel.id == reconciliation.id)
    )
    return result.scalar_one()


@router.delete("/{reconciliation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_reconciliation(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    reconciliation_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a reconciliation and mark bank transaction as unreconciled."""
    reconciliation = await _conciliacion_en_empresa(
        db, reconciliation_id, empresa
    )

    # Check if bank_transaction_id exists and retrieve the associated transaction
    # Using isinstance() to avoid "Invalid conditional operand" warning from Pylance/SQLAlchemy
    if reconciliation.bank_transaction_id is not None:
        if BankTransactionModel is None:
            raise HTTPException(
                status_code=500, detail="BankTransactionModel not imported"
            )
        bank_result = await db.execute(
            select(BankTransactionModel).where(BankTransactionModel.id == reconciliation.bank_transaction_id)
        )
        bank_tx = bank_result.scalar_one_or_none()
        if bank_tx:
            bank_tx.is_reconciled = False
    await registrar_auditoria(
        accion="eliminar_conciliacion",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        registro_afectado=str(reconciliation.id),
        detalles={
            "descripcion": "Eliminó conciliación",
            "company_id": str(empresa) if empresa else None,
            "reconciliation_id": str(reconciliation.id),
            "ticket_id": str(reconciliation.ticket_id) if reconciliation.ticket_id else None,
            "bank_transaction_id": str(reconciliation.bank_transaction_id) if reconciliation.bank_transaction_id else None,
            "match_status": reconciliation.match_status,
        },
        db=db,
    )
    await db.delete(reconciliation)
    await db.commit()


@router.get("/export/excel", response_class=Response)
async def export_reconciliations_excel(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    company_id: UUID = Query(...),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    only_reconciled: bool = Query(True),
    db: AsyncSession = Depends(get_db)
) -> Response:
    """Export reconciliations to standard Excel format."""
    content = await export_to_excel(
        db, company_id, date_from, date_to, only_reconciled, empresa_esperada=empresa
    )
    await registrar_auditoria(
        accion="exportar_conciliacion_excel",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        detalles={
            "descripcion": "Exportó conciliaciones a Excel",
            "company_id": str(company_id),
            "date_from": str(date_from) if date_from else None,
            "date_to": str(date_to) if date_to else None,
            "only_reconciled": only_reconciled,
            "bytes": len(content),
        },
        db=db,
    )
    await db.commit()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=conciliacion.xlsx"}
    )


@router.get("/export/contpaqi", response_class=Response)
async def export_reconciliations_contpaqi(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    company_id: UUID = Query(...),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    only_reconciled: bool = Query(True),
    mapping_id: UUID | None = Query(None),
    db: AsyncSession = Depends(get_db)
) -> Response:
    """Export reconciliations to CONTPAQI format."""
    content = await export_to_contpaqi(
        db, company_id, date_from, date_to, only_reconciled, mapping_id, empresa_esperada=empresa
    )
    await registrar_auditoria(
        accion="exportar_conciliacion_contpaqi",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        detalles={
            "descripcion": "Exportó conciliaciones a CONTPAQI",
            "company_id": str(company_id),
            "date_from": str(date_from) if date_from else None,
            "date_to": str(date_to) if date_to else None,
            "only_reconciled": only_reconciled,
            "mapping_id": str(mapping_id) if mapping_id else None,
            "bytes": len(content),
        },
        db=db,
    )
    await db.commit()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=contpaqi_polizas.xlsx"}
    )


@router.get("/export/generic", response_class=Response)
async def export_reconciliations_generic(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    company_id: UUID = Query(...),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    only_reconciled: bool = Query(True),
    columns: str | None = Query(None),
    db: AsyncSession = Depends(get_db)
) -> Response:
    """Export reconciliations with custom columns."""
    column_list = None
    if columns:
        column_list = [c.strip() for c in columns.split(",")]
    content = await export_generic(
        db, company_id, date_from, date_to, only_reconciled, columns=column_list, empresa_esperada=empresa
    )
    await registrar_auditoria(
        accion="exportar_conciliacion_generica",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        detalles={
            "descripcion": "Exportó conciliaciones en formato genérico",
            "company_id": str(company_id),
            "date_from": str(date_from) if date_from else None,
            "date_to": str(date_to) if date_to else None,
            "only_reconciled": only_reconciled,
            "columnas": column_list,
            "bytes": len(content),
        },
        db=db,
    )
    await db.commit()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=export.xlsx"}
    )


@router.post("/mappings", response_model=AccountingMappingResponse, status_code=status.HTTP_201_CREATED)
async def create_accounting_mapping(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    mapping_in: AccountingMappingCreate,
    db: AsyncSession = Depends(get_db)
) -> AccountingMappingModel:
    """Create an accounting mapping template."""
    if empresa is not None and mapping_in.company_id != empresa:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La empresa del mapeo no coincide con la empresa activa",
        )
    mapping = AccountingMappingModel(**mapping_in.model_dump())
    db.add(mapping)
    await db.flush()
    await registrar_auditoria(
        accion="crear_mapeo_contable",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        registro_afectado=str(mapping.id),
        detalles={
            "descripcion": f"Creó mapeo contable {mapping.software_name}",
            "company_id": str(mapping.company_id),
            "mapping_id": str(mapping.id),
            "software_name": mapping.software_name,
        },
        db=db,
    )
    await db.commit()
    await db.refresh(mapping)
    return mapping


@router.get("/mappings", response_model=list[AccountingMappingResponse])
async def list_accounting_mappings(
    empresa: EmpresaVisible,
    company_id: UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[AccountingMappingModel]:
    """List accounting mappings."""
    company_id = empresa or company_id
    query = select(AccountingMappingModel)
    if company_id:
        query = query.where(AccountingMappingModel.company_id == company_id)
    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/mappings/{mapping_id}", response_model=AccountingMappingResponse)
async def get_accounting_mapping(
    empresa: EmpresaVisible,
    mapping_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> AccountingMappingModel:
    """Get an accounting mapping by ID."""
    return await _mapeo_en_empresa(db, mapping_id, empresa)


@router.patch("/mappings/{mapping_id}", response_model=AccountingMappingResponse)
async def update_accounting_mapping(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    mapping_id: UUID,
    mapping_in: AccountingMappingUpdate,
    db: AsyncSession = Depends(get_db)
) -> AccountingMappingModel:
    """Corrige un mapeo: el nombre del software o el diccionario de columnas.

    `exclude_unset=True` y no `exclude_none`: sin eso, un `PATCH` que solo manda
    `software_name` borraria `column_mappings`, que es el cuerpo del mapeo. El
    200 llegaria igual y el export CONTPAQI dejaria de encontrar las columnas.
    """
    mapping = await _mapeo_en_empresa(db, mapping_id, empresa)

    cambios = mapping_in.model_dump(exclude_unset=True)
    if not cambios:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No mandaste ningún campo que se pueda cambiar",
        )
    antes = {campo: getattr(mapping, campo) for campo in cambios}
    for campo, valor in cambios.items():
        setattr(mapping, campo, valor)
    await registrar_auditoria(
        accion="actualizar_mapeo_contable",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        registro_afectado=str(mapping.id),
        detalles={
            "descripcion": f"Actualizó mapeo contable {mapping.software_name}",
            "company_id": str(mapping.company_id),
            "mapping_id": str(mapping.id),
            "campos_modificados": list(cambios.keys()),
            "antes": antes,
            "despues": cambios,
        },
        db=db,
    )
    await db.commit()
    await db.refresh(mapping)
    return mapping


@router.delete("/mappings/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_accounting_mapping(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    mapping_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Borra un mapeo.

    Que el borrado sea definitivo y no una baja logica es una decision distinta de
    la de los productos, y merece decirse: un mapeo no tiene historial. No es una
    fila de la que se deriven saldos ni una firma de un cierre; es un diccionario
    de tradaccion de columnas que el export lee. Guardarlo como `activo=false`
    anadiria una columna y una condicion al unico consumidor, a cambio de poder
    deshacer un `DELETE` equivocado.

    Y lo que NO se borra con el es lo que el mapeo hizo: los tickets, los
    movimientos y las conciliaciones no lo referencian. Por eso esto no toca el
    historico contable y por eso es seguro.
    """
    mapping = await _mapeo_en_empresa(db, mapping_id, empresa)
    await registrar_auditoria(
        accion="eliminar_mapeo_contable",
        modulo="reconciliations",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa or request.company_id),
        registro_afectado=str(mapping.id),
        detalles={
            "descripcion": f"Eliminó mapeo contable {mapping.software_name}",
            "company_id": str(mapping.company_id),
            "mapping_id": str(mapping.id),
            "software_name": mapping.software_name,
        },
        db=db,
    )
    await db.delete(mapping)
    await db.commit()


@router.patch(
    "/{reconciliation_id}",
    response_model=ReconciliationResponse,
    summary="Corrige a mano el veredicto que puso el motor",
)
async def update_reconciliation(
    empresa: EmpresaVisible,
    reconciliation_id: UUID,
    reconciliacion_in: ReconciliationUpdate,
    usuario: UsuarioActual,
    rol: RolEnEmpresa,
    db: AsyncSession = Depends(get_db),
) -> ReconciliationModel:
    """Una persona corrige el `match_status` que produjo el motor.

    QUE POR QUE HAY UNA COLUMNA `revisado_por` Y NO SOLO EL CAMBIO
    -----------------------------------------------------------

    Porque `match_status` decide que se exporta: `export_service` filtra por
    `MATCHED_STATUSES`, y `DISCREPANCY` esta fuera a proposito. Sin `revisado_por`,
    un `PERFECT` que decidio el motor y uno que aprobo una persona serían la misma
    fila, y no habria forma de saber cual se esta mandando a CONTPAQI.

    Es el mismo motivo por el que existe `confidence_source` en `tickets`, y por el
    que `compras.confirmada_por` es obligatorio para PROCESADO: "lo automatico lo
    hizo" y "lo hizo una persona" no se suman, y mezclarlos produce un numero que
    no describe a ninguno de los dos.

    POR QUE NO SE CAMBIA EL TICKET NI EL MOVIMIENTO AQUI
    ---------------------------------------------------

    Porque un emparejamiento equivocado se corrige de otra manera —`DELETE` y
    `POST`—, y mezclar las dos cosas en un endpoint deja la fila sin poder decir
    que se cambio. Ver `ReconciliationUpdate`.

    Y ADEMAS el estado del movimiento bancario. Este endpoint NO toca
    `bank_transactions.is_reconciled`: un cruce a mano sigue siendo un cruce
    (hay reconciliacion, y el movimiento esta emparejado), lo que cambio es si
    cuenta como cuadrado. Marcar el movimiento como no conciliado desde aqui
    dejaria la fila de `reconciliations` apuntando a un movimiento que dice que no
    esta conciliado, que es la contradiccion que `delete_reconciliation` si
    resuelve.
    """
    conciliacion = await _conciliacion_en_empresa(
        db, reconciliation_id, empresa
    )

    # Idempotente a proposito: si el estado ya era ese, no se lanza un 409. Un
    # cliente que reintenta tras un timeout no debe recibir un error por algo que
    # ya esta aplicado. Y `revisado_at` se escribe igual en los dos casos, porque
    # la columna dice "cuando lo reviso por ultima vez una persona", no "cuando
    # cambio el veredicto": eso ultimo ya lo dice `match_status` junto con
    # `matched_at`.
    conciliacion.match_status = reconciliacion_in.match_status
    conciliacion.revisado_por = usuario.email
    conciliacion.revisado_at = utcnow()

    await db.commit()

    # Se RE-CONSULTA con `selectinload` y no se devuelve el objeto del `select` de
    # arriba. El motivo es concreto: tras el commit, el objeto tiene las
    # relaciones expiradas, y `ReconciliationResponse` pide `ticket` y
    # `bank_transaction`. Serializarlo sin recargarlas lanza MissingGreenlet —el
    # mismo motivo por el que `create_reconciliation` hace su segunda consulta— y
    # el sintoma es un 500 en un endpoint que en realidad funciono.
    resultado = await db.execute(
        select(ReconciliationModel)
        .options(
            selectinload(ReconciliationModel.ticket),
            selectinload(ReconciliationModel.bank_transaction),
        )
        .where(ReconciliationModel.id == conciliacion.id)
    )
    return resultado.scalar_one()


# Esta ruta va AL FINAL a proposito, despues de /mappings y /export/*.
#
# Starlette resuelve las rutas en orden de declaracion y gana el primer match.
# Un("/{reconciliation_id}") declarado antes se traga los paths literales de un
# solo segmento: "GET /mappings" llegaba aqui, el UUID "mappings" no parseaba, y
# la respuesta era 422 en vez de la lista de mapeos.
#
# Nota: /export/excel, /export/contpaqi, /export/generic y /mappings/{id} NO se
# veian afectados. Son dos o mas segmentos de path, y un placeholder de un solo
# segmento no compite con ellos. Solo "GET /mappings" (un segmento) colisionaba.
#
# Antes el test no lo Notaba porque afirmaba `len(respuesta.json()) == 1`, y el
# {"detail": [...]} de un 422 tambien cumple len == 1. Un test de API exige el
# codigo de estado explicito; afirmar sobre la forma de la respuesta puede
# darle el visto bueno a un error.
#
# Al anadir una ruta literal nueva, declarala ANTES de esta.
@router.get("/{reconciliation_id}", response_model=ReconciliationResponse)
async def get_reconciliation(
    empresa: EmpresaVisible,
    reconciliation_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ReconciliationModel:
    """Get a reconciliation by ID."""
    return await _conciliacion_en_empresa(db, reconciliation_id, empresa)
