import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    TIMESTAMP,
    Column,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import backref, relationship

from app.core.database import Base
from app.core.time import utcnow


class BancoModel(Base):
    """Institucion registrada. Un estado de banco no registrado no se lee.

    El nombre es unico y global: "BBVA" es el mismo banco para todas las
    empresas. `alias` guarda las formas en que el nombre aparece impreso en un
    estado ("BBVA BANCOMER", "BANCOMER"), para poder reconocerlo sin adivinar.
    """

    __tablename__ = "bancos"
    __table_args__ = (
        CheckConstraint("length(trim(nombre)) > 0", name="ck_bancos_nombre_no_vacio"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nombre = Column(String(120), nullable=False, unique=True)
    alias = Column(String(500), nullable=False, default="")
    activo = Column(Boolean, nullable=False, default=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=utcnow)

    # Sin cascade: la FK es ON DELETE RESTRICT. Un banco con cuentas no se
    # borra; se da de baja con `activo=false` para no llevarse el historial.
    cuentas = relationship("CuentaBancariaModel", back_populates="banco")


class CuentaBancariaModel(Base):
    """Cuenta de una empresa en un banco registrado.

    Se da de baja con `activa=false`, nunca se borra: los movimientos ya
    importados apuntan a ella y el rastro de donde vinieron tiene que seguir
    existiendo (regla 24).
    """

    __tablename__ = "cuentas_bancarias"
    # La misma restriccion que la migracion y `init.sql`. SQLite no la tiene si
    # solo vive en el DDL de Postgres, y la suite correria sobre una base que
    # acepta dos cuentas identicas: el dedup pareceria funcionar hasta produccion.
    __table_args__ = (
        UniqueConstraint(
            "company_id", "banco_id", "numero_cuenta",
            name="ux_cuentas_empresa_banco_numero",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(
        UUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False,
    )
    banco_id = Column(
        UUID(as_uuid=True),
        ForeignKey("bancos.id", ondelete="RESTRICT"),
        nullable=False,
    )
    alias = Column(String(80), nullable=False)
    numero_cuenta = Column(String(40), nullable=False)
    clabe = Column(String(18), nullable=True)
    ultimos4 = Column(String(4), nullable=False)
    activa = Column(Boolean, nullable=False, default=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, default=utcnow)

    company = relationship(
        "CompanyModel",
        backref=backref("cuentas_bancarias", passive_deletes=True),
        passive_deletes=True,
    )
    banco = relationship("BancoModel", back_populates="cuentas")
