"""Catalogo de bancos y cuentas, y comprobacion de identidad del documento.

La lectura de un estado de cuenta NO es anonima: antes de parsear una sola fila
hay que responder dos preguntas.

1. ¿El banco que nombra el documento esta registrado?
2. ¿La cuenta que nombra pertenece a la empresa activa?

Si la respuesta a alguna es no, no se leen movimientos. Un banco ajeno no es un
"aviso": es un documento que no debemos importar, aunque sus filas se parezcan a
las de un estado valido.
"""

from __future__ import annotations

import re
import unicodedata
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.enums import RolEmpresa
from app.models.banco import BancoModel, CuentaBancariaModel
from app.schemas.bancos import BancoCreate, BancoUpdate, CuentaCreate, CuentaUpdate


class BancoNoRegistrado(ValueError):
    """El documento no nombra un banco registrado, o nombra otro."""


class CuentaNoCoincide(ValueError):
    """El documento no nombra la cuenta elegida."""


def normalizar_texto(texto: str) -> str:
    """Mayusculas, sin acentos y sin puntuacion. Solo para COMPARAR.

    Lo que se guarda no se toca: la razon social del banco se muestra como la
    persona la escribio. Esta funcion es de juicio, no de persistencia.
    """
    sin_acentos = unicodedata.normalize("NFKD", texto or "")
    sin_marcas = "".join(c for c in sin_acentos if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]+", "", sin_marcas.upper())


async def listar_bancos(
    db: AsyncSession, *, incluir_inactivos: bool = False
) -> list[BancoModel]:
    consulta = select(BancoModel)
    if not incluir_inactivos:
        consulta = consulta.where(BancoModel.activo.is_(True))
    return list(
        (await db.execute(consulta.order_by(BancoModel.nombre))).scalars().all()
    )


async def crear_banco(db: AsyncSession, datos: BancoCreate) -> BancoModel:
    banco = BancoModel(
        nombre=datos.nombre.strip(),
        alias=datos.alias.strip(),
        activo=True,
    )
    db.add(banco)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Ya existe un banco con ese nombre") from exc
    await db.refresh(banco)
    return banco


async def actualizar_banco(
    db: AsyncSession, banco: BancoModel, datos: BancoUpdate
) -> BancoModel:
    cambios = datos.model_dump(exclude_unset=True)
    if "nombre" in cambios:
        cambios["nombre"] = cambios["nombre"].strip()
    if "alias" in cambios and cambios["alias"] is not None:
        cambios["alias"] = cambios["alias"].strip()
    for campo, valor in cambios.items():
        setattr(banco, campo, valor)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Ya existe un banco con ese nombre") from exc
    await db.refresh(banco)
    return banco


async def banco_por_id(db: AsyncSession, banco_id: UUID) -> BancoModel | None:
    return (await db.execute(select(BancoModel).where(BancoModel.id == banco_id))).scalar_one_or_none()


async def listar_cuentas(
    db: AsyncSession, company_id: UUID, *, incluir_inactivas: bool = False
) -> list[CuentaBancariaModel]:
    consulta = (
        select(CuentaBancariaModel)
        .options(selectinload(CuentaBancariaModel.banco))
        .where(CuentaBancariaModel.company_id == company_id)
    )
    if not incluir_inactivas:
        consulta = consulta.where(CuentaBancariaModel.activa.is_(True))
    return list(
        (
            await db.execute(
                consulta.order_by(CuentaBancariaModel.alias, CuentaBancariaModel.id)
            )
        )
        .scalars()
        .all()
    )


async def cuenta_en_empresa(
    db: AsyncSession, cuenta_id: UUID, company_id: UUID
) -> CuentaBancariaModel | None:
    """Una cuenta por id, solo si es de la empresa activa (404 si no)."""
    return (
        await db.execute(
            select(CuentaBancariaModel)
            .options(selectinload(CuentaBancariaModel.banco))
            .where(
                CuentaBancariaModel.id == cuenta_id,
                CuentaBancariaModel.company_id == company_id,
            )
        )
    ).scalar_one_or_none()


def ultimos_cuatro(numero_cuenta: str) -> str:
    digitos = re.sub(r"[^0-9]", "", numero_cuenta)
    if len(digitos) < 4:
        raise ValueError("El numero de cuenta debe tener al menos 4 digitos")
    return digitos[-4:]


def enmascarar(valor: str | None) -> str | None:
    """Para responder al cliente: solo los cuatro ultimos digitos."""
    digitos = digitos_de(valor)
    if len(digitos) <= 4:
        return None
    return "*" * (len(digitos) - 4) + digitos[-4:]


def contiene_numero(digitos: str, numero: str) -> bool:
    """`numero` aparece como grupo completo, no dentro de un folio mas largo.

    Sin estos bordes, un folio de 20 digitos que contuviera por casualidad los
    10 de una cuenta la declararia como coincidencia FUERTE. Un falso positivo
    fuerte es el que permite importar el estado de otra cuenta sin firma.
    """
    if not numero:
        return False
    return re.search(rf"(?<!\d){re.escape(numero)}(?!\d)", digitos) is not None


def digitos_de(valor: str | None) -> str:
    """Solo digitos, para comparar identificadores impresos con el catalogo."""
    return re.sub(r"[^0-9]", "", valor or "")


def digitos_de_documento(texto: str | None) -> str:
    """Digitos por LINEA, separados por un no digito.

    Concatenar todas las lineas pega el numero de cuenta a la fecha de la fila
    siguiente y destruye el borde que distingue un numero completo de un trozo
    de folio. El papel imprime cada identificador en su propia linea.
    """
    return "|".join(
        digitos for linea in (texto or "").splitlines() if (digitos := digitos_de(linea))
    )


async def crear_cuenta(
    db: AsyncSession, company_id: UUID, datos: CuentaCreate
) -> CuentaBancariaModel:
    banco = await banco_por_id(db, datos.banco_id)
    if banco is None or not banco.activo:
        raise ValueError("El banco no existe o esta dado de baja")
    numero = datos.numero_cuenta.strip()
    cuenta = CuentaBancariaModel(
        company_id=company_id,
        banco_id=datos.banco_id,
        alias=datos.alias.strip(),
        numero_cuenta=numero,
        clabe=datos.clabe.strip() if datos.clabe else None,
        ultimos4=ultimos_cuatro(numero),
        activa=True,
    )
    db.add(cuenta)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Esa cuenta ya esta registrada en la empresa") from exc
    await db.refresh(cuenta)
    return cuenta


async def actualizar_cuenta(
    db: AsyncSession, cuenta: CuentaBancariaModel, datos: CuentaUpdate
) -> CuentaBancariaModel:
    cambios = datos.model_dump(exclude_unset=True)
    if "alias" in cambios and cambios["alias"] is not None:
        cambios["alias"] = cambios["alias"].strip()
    if "clabe" in cambios and cambios["clabe"] is not None:
        cambios["clabe"] = cambios["clabe"].strip()
    if cambios.get("numero_cuenta") is not None:
        # `ultimos4` es lo que se compara contra el documento cuando no viene
        # el numero completo. Si se corrige el numero y no se recalcula, la
        # cuenta queda con dos identidades distintas: la que muestra la lista
        # y la que el lector usa para reconocerla.
        numero = cambios["numero_cuenta"].strip()
        cambios["numero_cuenta"] = numero
        cambios["ultimos4"] = ultimos_cuatro(numero)
    for campo, valor in cambios.items():
        setattr(cuenta, campo, valor)
    try:
        await db.commit()
    except IntegrityError as exc:
        # La restriccion (empresa, banco, numero) vive en la base: dos cuentas
        # con el mismo numero en la misma empresa no son dos verdades.
        await db.rollback()
        raise ValueError("Esa cuenta ya esta registrada en la empresa") from exc
    await db.refresh(cuenta)
    return cuenta


def bancos_mencionados(cabecera: str, bancos: list[BancoModel]) -> list[BancoModel]:
    """Todos los bancos que el documento NOMBRA, en el orden del catalogo.

    Se compara contra `nombre` y `alias`, normalizados. Un alias corto como "BBVA"
    puede aparecer dentro de otra palabra: se exige que la forma normalizada del
    alias aparezca como secuencia en la cabecera normalizada, y se descarta un
    alias de menos de 4 caracteres para no declarar banco por dos letras sueltas.

    Se devuelve la lista y no un solo banco porque "no hay ninguno" y "hay dos"
    piden acciones distintas, y el endpoint tiene que decirlas. Un `None` para
    los dos casos obliga a un mensaje que sirve para ninguno.
    """
    texto = normalizar_texto(cabecera)
    encontrados: list[BancoModel] = []
    for banco in bancos:
        formas = [banco.nombre] + [
            parte.strip() for parte in banco.alias.split("|") if parte.strip()
        ]
        if any(
            len(normalizar_texto(forma)) >= 4 and normalizar_texto(forma) in texto
            for forma in formas
        ):
            encontrados.append(banco)
    return encontrados


def detectar_banco(
    cabecera: str, bancos: list[BancoModel]
) -> BancoModel | None:
    """El banco que el documento NOMBRA, o `None` si no se puede afirmar.

    Si dos bancos distintos encajan, no se elige uno: la ambiguedad no es acuerdo.
    """
    encontrados = bancos_mencionados(cabecera, bancos)
    if len(encontrados) == 1:
        return encontrados[0]
    return None


def verificar_cuenta(cabecera: str, cuenta: CuentaBancariaModel) -> str | None:
    """`completa`, `ultimos4` o `None`. Nunca adivina a partir de 3 digitos."""
    digitos = digitos_de_documento(cabecera)
    if contiene_numero(digitos, digitos_de(cuenta.numero_cuenta)):
        return "completa"
    if contiene_numero(digitos, cuenta.ultimos4):
        return "ultimos4"
    return None


def puede_administrar(rol: RolEmpresa | str) -> bool:
    return str(rol) in {RolEmpresa.OWNER.value, RolEmpresa.ADMIN.value}
