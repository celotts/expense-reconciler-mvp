from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.subida import leer_csv_bancario
from app.core.database import get_db
from app.core.deps import EmpresaVisible, UsuarioActual
from app.core.permisos import a_rol_de_empresa
from app.models.usuario_empresa import UsuarioEmpresaModel
from app.core.orden import OrdenInvalido, expresion_de_orden
from app.models.bank_transaction import BankTransactionModel
from app.models.company import CompanyModel
from app.schemas.bank_transaction import (
    BankTransactionCreate,
    BankTransactionResponse,
    BankTransactionUpdate,
)
from app.services.auditoria import registrar_auditoria
from app.services.parser_service import BankTransactionRow, parse_bank_csv

router = APIRouter(tags=["Bank Transactions"])


async def _movimiento_en_empresa(
    db: AsyncSession, transaction_id: UUID, empresa: UUID | None
) -> BankTransactionModel:
    """Un movimiento bancario por id, solo si es de la empresa activa."""
    consulta = select(BankTransactionModel).where(
        BankTransactionModel.id == transaction_id
    )
    if empresa is not None:
        consulta = consulta.where(BankTransactionModel.company_id == empresa)
    movimiento = (await db.execute(consulta)).scalar_one_or_none()
    if movimiento is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El movimiento bancario no existe",
        )
    return movimiento


def _rol_str(valor):
    return valor.value if hasattr(valor, 'value') else str(valor)


async def _rol_de_empresa(db: AsyncSession, usuario_id, company_id) -> str | None:
    if company_id is None:
        return None
    rol = await db.scalar(select(UsuarioEmpresaModel.rol).where(UsuarioEmpresaModel.user_id == usuario_id, UsuarioEmpresaModel.company_id == company_id))
    validado = a_rol_de_empresa(rol)
    return validado.value if validado else None


@router.post("/", response_model=BankTransactionResponse, status_code=status.HTTP_201_CREATED)
async def create_bank_transaction(
    transaction_in: BankTransactionCreate,
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    db: AsyncSession = Depends(get_db)
) -> BankTransactionModel:
    """Create a new bank transaction manually."""
    if empresa is not None and transaction_in.company_id != empresa:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La empresa del movimiento no coincide con la empresa activa",
        )
    company_result = await db.execute(
        select(CompanyModel).where(CompanyModel.id == transaction_in.company_id)
    )
    if not company_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La empresa no existe"
        )
    
    transaction = BankTransactionModel(**transaction_in.model_dump())
    db.add(transaction)
    await db.flush()
    await registrar_auditoria(
        accion="crear_movimiento_bancario",
        modulo="bank_transactions",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa),
        registro_afectado=str(transaction.id),
        detalles={
            "descripcion": f"Creó movimiento bancario {transaction.description}",
            "company_id": str(transaction.company_id),
            "transaction_id": str(transaction.id),
            "amount": str(transaction.amount),
            "transaction_date": str(transaction.transaction_date),
            "reference": transaction.reference,
        },
        db=db,
    )
    await db.commit()
    await db.refresh(transaction)
    return transaction


# Los parametros de forma vienen vacios por omision, y vacio significa "detectalo".
#
# ## POR QUE NO SE DEJA UN DEFAULT FIJO
#
# MEDIDO el 2026-10-12: con `date_column: str = Form("fecha")` el backend recibia
# SIEMPRE `"fecha"`, aunque el cliente no mandara nada, y entonces no podia saber si
# el llamador habia pedido "fecha" explicitamente o si solo era el default. Con
# esa confusion el detector de sinonimos no podia actuar —porque la columna ya
# venia "fijada"— y el de separador tampoco.
#
# La distincion importa porque son dos preguntas:
#   - el cliente NO manda nada -> se detecta el archivo
#   - el cliente manda algo    -> se respeta, porque quien lo mando lo sabe
#
# Con `""` como default las dos quedan distinguibles sin cambiar el contrato de
# los clientes que SI mandan valores.
@router.post("/import-csv", response_model=list[BankTransactionRow])
async def import_bank_csv_preview(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    file: UploadFile = File(...),
    date_column: str = Form(""),
    amount_column: str = Form(""),
    description_column: str = Form(""),
    reference_column: str = Form(""),
    date_format: str = Form(""),
    decimal_separator: str = Form(","),
    thousands_separator: str = Form("."),
    encoding: str = Form("utf-8"),
    db: AsyncSession = Depends(get_db),
) -> list[BankTransactionRow]:
    """Preview CSV import without saving to database.

    Sin parametros de forma, detecta separador, encabezados y formato de fecha.
    Ver `parse_bank_csv` y el comentario de los defaults vacios, arriba.
    """
    content = await leer_csv_bancario(file, file.filename or "")
    try:
        transactions = parse_bank_csv(
            content,
            date_column=date_column,
            amount_column=amount_column,
            description_column=description_column,
            reference_column=reference_column,
            date_format=date_format,
            decimal_separator=decimal_separator,
            thousands_separator=thousands_separator,
            encoding=encoding
        )
        await registrar_auditoria(
            accion="preview_importacion_csv_bancario",
            modulo="bank_transactions",
            usuario_id=str(usuario.id),
            rol=await _rol_de_empresa(db, usuario.id, empresa),
            detalles={
                "descripcion": f"Previsualizó importación CSV bancaria ({len(transactions)} filas)",
                "company_id": str(empresa),
                "archivo": file.filename,
                "filas_detectadas": len(transactions),
            },
            db=db,
        )
        return transactions
    except ValueError as e:
        # Solo los ValueError propios del parser llegan aqui. Cualquier otra
        # excepcion (bug) sube como 500 y se registra en el log, no se refleja.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.post(
    "/import-csv-and-create",
    response_model=list[BankTransactionResponse],
    status_code=status.HTTP_201_CREATED,
)
async def import_bank_csv_and_create(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    file: UploadFile = File(...),
    company_id: UUID = Form(...),
    # Defaults vacios, por la misma razon que en el preview: vacio = "detectalo".
    # Ver el comentario de `import_bank_csv_preview`.
    date_column: str = Form(""),
    amount_column: str = Form(""),
    description_column: str = Form(""),
    reference_column: str = Form(""),
    date_format: str = Form(""),
    decimal_separator: str = Form(","),
    thousands_separator: str = Form("."),
    encoding: str = Form("utf-8"),
    db: AsyncSession = Depends(get_db),
) -> list[BankTransactionModel]:
    """Parse CSV and create bank transactions in database."""
    if empresa is not None and company_id != empresa:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La empresa del movimiento no coincide con la empresa activa",
        )
    company_result = await db.execute(
        select(CompanyModel).where(CompanyModel.id == company_id)
    )
    if not company_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La empresa no existe"
        )
    
    content = await leer_csv_bancario(file, file.filename or "")
    try:
        parsed = parse_bank_csv(
            content,
            date_column=date_column,
            amount_column=amount_column,
            description_column=description_column,
            reference_column=reference_column,
            date_format=date_format,
            decimal_separator=decimal_separator,
            thousands_separator=thousands_separator,
            encoding=encoding
        )
    except ValueError as e:
        # Solo los ValueError propios del parser llegan aqui. Cualquier otra
        # excepcion (bug) sube como 500 y se registra en el log, no se refleja.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    
    transactions = []
    for row in parsed:
        transaction = BankTransactionModel(
            company_id=company_id,
            transaction_date=row.transaction_date,
            amount=row.amount,
            description=row.description,
            reference=row.reference
        )
        db.add(transaction)
        transactions.append(transaction)
    await db.flush()
    await registrar_auditoria(
        accion="importar_movimientos_bancarios_csv",
        modulo="bank_transactions",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa),
        detalles={
            "descripcion": f"Importó {len(transactions)} movimientos bancarios desde CSV",
            "company_id": str(company_id),
            "archivo": file.filename,
            "filas_importadas": len(transactions),
            "ids_creados": [str(tx.id) for tx in transactions],
        },
        db=db,
    )
    await db.commit()
    for tx in transactions:
        await db.refresh(tx)
    
    return transactions


@router.get("/", response_model=list[BankTransactionResponse])
async def list_bank_transactions(
    response: Response,
    empresa: EmpresaVisible,
    company_id: UUID | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    ordenar_por: str | None = Query(None, description="Columna permitida para ORDER BY"),
    direccion: str = Query("asc", pattern="^(asc|desc)$"),
    db: AsyncSession = Depends(get_db),
) -> list[BankTransactionModel]:
    """List bank transactions with optional company filter.

    Con membresia, la empresa del token gana: un `?company_id` suelto no puede
    ampliar la lista a otra empresa. Sin membresias se respeta el filtro antiguo.
    """
    company_id = empresa or company_id
    query = select(BankTransactionModel)
    if company_id:
        query = query.where(BankTransactionModel.company_id == company_id)
    # El total sale de la misma consulta filtrada, antes de paginar: empresa y
    # cualquier filtro nuevo cuentan en las dos mitades sin dos listas que
    # puedan divergir.
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    response.headers["X-Total-Count"] = str(total or 0)

    try:
        expresion = expresion_de_orden(
            {
                "transaction_date": BankTransactionModel.transaction_date,
                "description": BankTransactionModel.description,
                "amount": BankTransactionModel.amount,
                "is_reconciled": BankTransactionModel.is_reconciled,
            },
            ordenar_por,
            direccion,
        )
    except OrdenInvalido as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    query = query.order_by(
        expresion if expresion is not None else BankTransactionModel.transaction_date.desc()
    ).offset(skip).limit(limit)
    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/{transaction_id}", response_model=BankTransactionResponse)
async def get_bank_transaction(
    empresa: EmpresaVisible,
    transaction_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> BankTransactionModel:
    """Get a bank transaction by ID."""
    return await _movimiento_en_empresa(db, transaction_id, empresa)


@router.patch("/{transaction_id}", response_model=BankTransactionResponse)
async def update_bank_transaction(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    transaction_id: UUID,
    transaction_in: BankTransactionUpdate,
    db: AsyncSession = Depends(get_db),
) -> BankTransactionModel:
    """Update a bank transaction."""
    transaction = await _movimiento_en_empresa(db, transaction_id, empresa)

    cambios = transaction_in.model_dump(exclude_unset=True)
    antes = {campo: getattr(transaction, campo) for campo in cambios}
    for field, value in cambios.items():
        setattr(transaction, field, value)
    if cambios:
        await registrar_auditoria(
            accion="actualizar_movimiento_bancario",
            modulo="bank_transactions",
            usuario_id=str(usuario.id),
            rol=await _rol_de_empresa(db, usuario.id, empresa),
            registro_afectado=str(transaction.id),
            detalles={
                "descripcion": f"Actualizó movimiento bancario {transaction.description}",
                "company_id": str(transaction.company_id),
                "transaction_id": str(transaction.id),
                "campos_modificados": list(cambios.keys()),
                "antes": {k: str(v) for k, v in antes.items()},
                "despues": {k: str(v) for k, v in cambios.items()},
            },
            db=db,
        )
    await db.commit()
    await db.refresh(transaction)
    return transaction


@router.delete("/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bank_transaction(
    empresa: EmpresaVisible,
    usuario: UsuarioActual,
    transaction_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a bank transaction."""
    transaction = await _movimiento_en_empresa(db, transaction_id, empresa)
    await registrar_auditoria(
        accion="eliminar_movimiento_bancario",
        modulo="bank_transactions",
        usuario_id=str(usuario.id),
        rol=await _rol_de_empresa(db, usuario.id, empresa),
        registro_afectado=str(transaction.id),
        detalles={
            "descripcion": f"Eliminó movimiento bancario {transaction.description}",
            "company_id": str(transaction.company_id),
            "transaction_id": str(transaction.id),
            "amount": str(transaction.amount),
            "transaction_date": str(transaction.transaction_date),
            "reference": transaction.reference,
            "is_reconciled": transaction.is_reconciled,
        },
        db=db,
    )
    await db.delete(transaction)
    await db.commit()