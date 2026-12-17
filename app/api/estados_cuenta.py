"""Lectura de estados de cuenta: el servidor identifica, la persona confirma.

La cuenta no la elige el navegador. El servidor lee el documento, busca el
banco y la cuenta en el catalogo de la empresa activa y propone un candidato.
El preview no escribe; la confirmacion toma cuenta, fuente, confianza y hash del
token firmado, nunca del cuerpo.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.archivo_real import FORMATO_DESCONOCIDO, FORMATO_IMAGEN, FORMATO_PDF, sniff_tipo
from app.core.database import get_db
from app.core.deps import EmpresaActiva, RolEnEmpresa, UsuarioActual, empresa_activa
from app.core.subida import leer_estado_de_cuenta
from app.models.bank_transaction import BankTransactionModel
from app.schemas.estado_cuenta import (
    ConfirmarEstadoCuentaRequest,
    EstadoCuentaConfirmado,
    EstadoCuentaPreview,
    FilaConfirmada,
)
from app.services import auditoria, bancos_service, estado_cuenta_service as lector

# La empresa se exige a nivel de router: un endpoint nuevo que se anada aqui
# nace con la misma puerta. Los handlers conservan `EmpresaActiva` porque
# necesitan el UUID para firmar el preview y filtrar el catalogo.
router = APIRouter(
    tags=["Estados de Cuenta"], dependencies=[Depends(empresa_activa)]
)

FUERTES = {"numero_completo", "clabe"}


@router.post("/preview", response_model=EstadoCuentaPreview)
async def previsualizar_estado(
    file: UploadFile = File(...),
    cuenta_id: UUID | None = Form(None),
    decimal_separator: str = Form(","),
    thousands_separator: str = Form("."),
    empresa: EmpresaActiva = None,
    usuario: UsuarioActual = None,
    rol: RolEnEmpresa = None,
    db: AsyncSession = Depends(get_db),
) -> EstadoCuentaPreview:
    contenido = await leer_estado_de_cuenta(file, file.filename or "")
    formato = sniff_tipo(contenido).formato
    if formato not in (FORMATO_PDF, FORMATO_IMAGEN, FORMATO_DESCONOCIDO):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El estado de cuenta debe ser un PDF o una imagen",
        )

    try:
        texto, fuente = lector.texto_del_documento(contenido, formato)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    # El banco se decide con la CABECERA, no con el cuerpo: un concepto como
    # "PAGO BBVA" en la fila 200 no convierte un estado de otro banco en BBVA.
    cabecera = lector.cabecera_para_banco(texto)
    bancos = await bancos_service.listar_bancos(db)
    banco = bancos_service.detectar_banco(cabecera, bancos)
    if banco is None:
        # "No se reconoce el banco" y "el banco esta dado de baja" son dos
        # situaciones con acciones opuestas: registrar uno nuevo o reactivar el
        # que ya existe. El mensaje viejo decia "registre el banco" delante de un
        # catalogo que ya lo tenia, y quien lo leia no podia seguirlo.
        todos = await bancos_service.listar_bancos(db, incluir_inactivos=True)
        mencionados = bancos_service.bancos_mencionados(cabecera, todos)
        if len(mencionados) == 1 and not mencionados[0].activo:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"El documento es de {mencionados[0].nombre}, que esta dado de "
                    "baja en el catalogo de bancos. Reactívelo en Bancos y cuentas "
                    "para leer este estado; sus cuentas y movimientos se conservan."
                ),
            )
        if len(mencionados) > 1:
            nombres = ", ".join(b.nombre for b in mencionados)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"El documento nombra varios bancos registrados ({nombres}). Un "
                    "estado de cuenta no puede ser de dos bancos: revise los alias "
                    "del catalogo antes de leerlo."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "No se reconoce en el documento un banco registrado. Registrelo, "
                "con sus alias, antes de leer este estado."
            ),
        )

    cuentas = [
        c
        for c in await bancos_service.listar_cuentas(db, empresa)
        if c.banco_id == banco.id
    ]
    candidatos, detectada = lector.candidatos_de_documento(
        banco=banco, cuentas=cuentas, texto=texto
    )
    if not candidatos:
        # Mismo defecto que arriba, un nivel mas abajo: la cuenta puede existir
        # y estar dada de baja. "No nombra ninguna cuenta registrada" delante de
        # una cuenta registrada manda a crear un duplicado.
        todas = [
            c
            for c in await bancos_service.listar_cuentas(
                db, empresa, incluir_inactivas=True
            )
            if c.banco_id == banco.id and not c.activa
        ]
        inactivas, _ = lector.candidatos_de_documento(
            banco=banco, cuentas=todas, texto=texto
        )
        if inactivas:
            cuentas_legibles = ", ".join(
                c.cuenta_numero_masked or f"terminada en {c.ultimos4}"
                for c in inactivas
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"El documento nombra la cuenta {cuentas_legibles} de "
                    f"{banco.nombre}, que esta dada de baja. Reactívela en Bancos y "
                    "cuentas para leer este estado; sus movimientos se conservan."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"El documento dice {banco.nombre} pero no nombra ninguna cuenta "
                "registrada de la empresa (ni completa, ni CLABE, ni ultimos 4). "
                "No se leen movimientos."
            ),
        )

    # La persona no elige entre TODAS las cuentas: solo puede desempatar entre
    # las que el servidor ya encontro en el documento. Si no hay desempate, el
    # servidor decide; mandar un id ajeno no cambia la cuenta del preview.
    if cuenta_id is not None and all(c.cuenta_id != cuenta_id for c in candidatos):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La cuenta enviada no es un candidato leido del documento",
        )

    fuertes = [c for c in candidatos if c.coincidencia in FUERTES]
    seleccion_requerida = len(fuertes) > 1 or (not fuertes and len(candidatos) > 1)
    # Con ambiguedad se propone la primera cuenta y se marca la bandera. Un 409
    # aqui seria un callejon sin salida: el cliente no tendria candidatos que
    # mostrar para desempatar y tendria que adivinar un id. Si elige otra, vuelve
    # a pedir el preview con ese id y el servidor firma un token nuevo.
    if fuertes:
        if cuenta_id is not None and any(c.cuenta_id == cuenta_id for c in fuertes):
            elegida = next(c for c in fuertes if c.cuenta_id == cuenta_id)
        else:
            elegida = fuertes[0]
    elif cuenta_id is not None and any(c.cuenta_id == cuenta_id for c in candidatos):
        elegida = next(c for c in candidatos if c.cuenta_id == cuenta_id)
    else:
        elegida = candidatos[0]

    filas = lector.parsear_filas(
        texto,
        fuente=fuente,
        decimal_separator=decimal_separator,
        thousands_separator=thousands_separator,
    )
    if not filas:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No se leyeron movimientos del estado de cuenta",
        )

    documento_sha256 = lector.sha256_de(contenido)
    token = lector.emitir_token(
        company_id=empresa,
        cuenta_id=elegida.cuenta_id,
        coincidencia_cuenta=elegida.coincidencia,
        documento_sha256=documento_sha256,
        fuente=fuente,
        filas=filas,
    )
    await auditoria.registrar_auditoria(
        accion="preview_estado_cuenta",
        modulo="estados_cuenta",
        usuario_id=str(usuario.id),
        rol=rol.value,
        detalles={
            "descripcion": f"Previsualizó estado de cuenta para {banco.nombre} {elegida.cuenta_numero_masked or elegida.ultimos4}",
            "company_id": str(empresa),
            "banco_id": str(elegida.banco_id),
            "cuenta_id": str(elegida.cuenta_id),
            "cuenta_ultimos4": elegida.ultimos4,
            "coincidencia": elegida.coincidencia,
            "seleccion_requerida": seleccion_requerida,
            "fuente": fuente,
            "filas_detectadas": len(filas),
            "documento_sha256": documento_sha256,
        },
        db=db,
    )
    await db.commit()
    return EstadoCuentaPreview(
        preview_token=token,
        candidatos=candidatos,
        cuenta_id=elegida.cuenta_id,
        banco_id=elegida.banco_id,
        banco_nombre=elegida.banco_nombre,
        cuenta_numero_masked=elegida.cuenta_numero_masked,
        clabe_masked=elegida.clabe_masked,
        ultimos4=elegida.ultimos4,
        coincidencia=elegida.coincidencia,
        requiere_confirmacion_cuenta=elegida.coincidencia == "ultimos4",
        seleccion_requerida=seleccion_requerida,
        banco_detectado=banco.nombre,
        cuenta_detectada=detectada,
        documento_sha256=documento_sha256,
        fuente=fuente,
        filas=filas,
    )


@router.post("/confirmar", response_model=EstadoCuentaConfirmado)
async def confirmar_estado(
    datos: ConfirmarEstadoCuentaRequest,
    empresa: EmpresaActiva,
    usuario: UsuarioActual,
    db: AsyncSession = Depends(get_db),
) -> EstadoCuentaConfirmado:
    try:
        cuenta_id, coincidencia, hash_documento, fuente, por_indice = (
            lector.filas_del_token(datos.preview_token, empresa)
        )
    except lector.TokenPreviewInvalido as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    cuenta = await bancos_service.cuenta_en_empresa(db, cuenta_id, empresa)
    if cuenta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="La cuenta no existe en la empresa"
        )
    if not cuenta.activa:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="La cuenta esta dada de baja"
        )
    if coincidencia == "ultimos4" and not datos.cuenta_confirmada:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Confirme que la cuenta por ultimos 4 digitos es la correcta",
        )

    if datos.filas is None:
        seleccionadas = [
            FilaConfirmada(
                indice=i,
                transaction_date=f["transaction_date"],
                amount=f["amount"],
                description=f["description"],
                reference=f["reference"],
            )
            for i, f in sorted(por_indice.items())
        ]
    else:
        seleccionadas = datos.filas
    indices = [f.indice for f in seleccionadas]
    if len(set(indices)) != len(indices):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Hay filas repetidas en la confirmacion",
        )
    desconocidos = [i for i in indices if i not in por_indice]
    if desconocidos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Las filas {desconocidos} no vienen del preview",
        )
    if not seleccionadas:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No se acepto ninguna fila del preview",
        )

    huellas = {lector.huella_de(empresa, f) for f in seleccionadas}
    ya_vistas: set[str] = set()
    if huellas:
        encontradas = (
            await db.execute(
                select(BankTransactionModel.huella).where(
                    BankTransactionModel.company_id == empresa,
                    BankTransactionModel.huella.in_(huellas),
                )
            )
        ).scalars().all()
        ya_vistas.update(h for h in encontradas if h)

    creadas: list[BankTransactionModel] = []
    duplicadas = 0
    for propuesta in seleccionadas:
        original = por_indice[propuesta.indice]
        huella = lector.huella_de(empresa, propuesta)
        if huella in ya_vistas:
            duplicadas += 1
            continue
        ya_vistas.add(huella)
        corregida = (
            propuesta.transaction_date != original["transaction_date"]
            or propuesta.amount != original["amount"]
            or propuesta.description != original["description"]
            or (propuesta.reference or None) != original["reference"]
        )
        movimiento = BankTransactionModel(
            company_id=empresa,
            cuenta_id=cuenta_id,
            transaction_date=propuesta.transaction_date,
            amount=propuesta.amount,
            description=propuesta.description,
            reference=propuesta.reference,
            fuente=fuente,
            # Una fila corregida ya no mide al lector: la firma la puso una
            # persona y confundiria la exactitud del OCR con la del operador.
            confianza=None if corregida else original["confianza"],
            huella=huella,
            revisada_por=usuario.email,
            documento_sha256=hash_documento,
        )
        db.add(movimiento)
        creadas.append(movimiento)

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El estado ya fue importado por otra peticion",
        ) from exc

    await auditoria.registrar_auditoria(
        accion="importar_estado_de_cuenta",
        modulo="bancos",
        usuario_id=str(usuario.id),
        registro_afectado=str(cuenta_id),
        detalles={
            "documento_sha256": hash_documento,
            "fuente": fuente,
            "coincidencia": coincidencia,
            "creadas": len(creadas),
            "duplicadas": duplicadas,
        },
        db=db,
    )
    return EstadoCuentaConfirmado(
        creadas=len(creadas),
        omitidas_duplicadas=duplicadas,
        cuenta_id=cuenta_id,
        banco_nombre=cuenta.banco.nombre if cuenta.banco else "",
        documento_sha256=hash_documento,
        revisada_por=usuario.email,
    )
