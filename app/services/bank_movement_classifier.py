"""Clasificador determinista de movimientos bancarios.

No usa IA/LLM. La salida es explicable (reason_codes) y conserva compatibilidad:
si no hay evidencia suficiente, clasifica como `pendiente_clasificar`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable
from uuid import UUID

from app.core.enums import OrigenClasificacionMovimiento, TipoMovimientoBancario

CENTAVOS = Decimal("0.01")
VENTANA_TRANSFERENCIA_DIAS = 2


def _q2(valor: Decimal | int | str) -> Decimal:
    return Decimal(str(valor)).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def _normaliza(texto: str | None) -> str:
    base = unicodedata.normalize("NFKD", texto or "")
    base = "".join(ch for ch in base if not unicodedata.combining(ch))
    base = base.upper()
    base = re.sub(r"[^A-Z0-9 ]+", " ", base)
    return re.sub(r"\s+", " ", base).strip()


def _contiene(texto: str, patrones: tuple[str, ...]) -> bool:
    return any(p in texto for p in patrones)


@dataclass(frozen=True)
class ClasificacionMovimiento:
    movement_kind: TipoMovimientoBancario
    exclude_from_reconciliation: bool
    confidence: Decimal
    source: OrigenClasificacionMovimiento
    reason_codes: list[str]
    counterparty_bank_transaction_id: UUID | None = None


_REGLAS: tuple[tuple[TipoMovimientoBancario, tuple[str, ...], bool, str], ...] = (
    (TipoMovimientoBancario.COMISION_BANCARIA, ("COMISION", "COMISIONES", "FEE", "CUOTA MANTENIMIENTO"), True, "keyword_comision"),
    (TipoMovimientoBancario.IMPUESTO_BANCARIO, ("IVA COMISION", "ISR RETENIDO", "IMPUESTO", "IVA "), True, "keyword_impuesto"),
    (TipoMovimientoBancario.INTERES_BANCARIO, ("INTERES", "INTERESES"), True, "keyword_interes"),
    (TipoMovimientoBancario.PAGO_TARJETA, ("PAGO TDC", "PAGO TARJETA", "TARJETA DE CREDITO", "AMEX", "BBVA TDC"), True, "keyword_pago_tarjeta"),
    (TipoMovimientoBancario.FONDEO_CAJA_CHICA, ("CAJA CHICA", "FONDEO CAJA", "REPOSICION CAJA"), True, "keyword_caja_chica"),
    (TipoMovimientoBancario.RETIRO_CAJA_CHICA, ("RETIRO CAJA CHICA", "RETIRO EFECTIVO CAJA"), True, "keyword_retiro_caja"),
    (TipoMovimientoBancario.AJUSTE_BANCARIO, ("AJUSTE", "REVERSO", "DEVOLUCION COMISION"), True, "keyword_ajuste"),
)


def _es_transferencia(texto: str) -> bool:
    return _contiene(texto, ("TRANSFERENCIA", "TRASPASO", "SPEI", "MISMA CUENTA", "ENTRE CUENTAS"))


def _mismo_contexto(a: object, b: object) -> bool:
    cuenta_a = getattr(a, "cuenta_id", None)
    cuenta_b = getattr(b, "cuenta_id", None)
    ref_a = _normaliza(getattr(a, "reference", None))
    ref_b = _normaliza(getattr(b, "reference", None))
    desc_a = _normaliza(getattr(a, "description", None))
    desc_b = _normaliza(getattr(b, "description", None))
    if cuenta_a and cuenta_b and cuenta_a == cuenta_b:
        return False
    if ref_a and ref_b and ref_a == ref_b:
        return True
    # Heuristica conservadora: misma referencia textual ausente pero ambos dicen transferencia
    # y comparten algun token de referencia dentro de descripcion.
    if _es_transferencia(desc_a) and _es_transferencia(desc_b):
        tokens_a = {t for t in desc_a.split() if len(t) >= 6 and any(ch.isdigit() for ch in t)}
        tokens_b = {t for t in desc_b.split() if len(t) >= 6 and any(ch.isdigit() for ch in t)}
        return bool(tokens_a & tokens_b)
    return False


def detectar_transferencia_interna(
    movimiento: object,
    candidatos: Iterable[object],
    *,
    ventana_dias: int = VENTANA_TRANSFERENCIA_DIAS,
) -> UUID | None:
    company_id = getattr(movimiento, "company_id", None)
    monto = _q2(getattr(movimiento, "amount", Decimal("0.00")))
    fecha: date = getattr(movimiento, "transaction_date")
    tx_id = getattr(movimiento, "id", None)
    desc = _normaliza(getattr(movimiento, "description", None))
    if not _es_transferencia(desc):
        return None
    for otro in candidatos:
        if getattr(otro, "id", None) == tx_id:
            continue
        if getattr(otro, "company_id", None) != company_id:
            continue
        monto_otro = _q2(getattr(otro, "amount", Decimal("0.00")))
        if monto_otro != (_q2(Decimal("0") - monto)):
            continue
        fecha_otro: date = getattr(otro, "transaction_date")
        if abs((fecha_otro - fecha).days) > ventana_dias:
            continue
        if not _es_transferencia(_normaliza(getattr(otro, "description", None))):
            continue
        if not _mismo_contexto(movimiento, otro):
            continue
        return getattr(otro, "id", None)
    return None


def clasificar_movimiento_bancario(
    movimiento: object,
    *,
    candidatos: Iterable[object] = (),
    company_id: UUID | None = None,
) -> ClasificacionMovimiento:
    """Clasifica un movimiento de forma determinista.

    `movimiento` puede ser un modelo SQLAlchemy o un objeto simple con atributos
    `company_id`, `amount`, `description`, `reference`, `transaction_date`, `cuenta_id`.
    """
    mov_company = getattr(movimiento, "company_id", None)
    if company_id is not None and mov_company != company_id:
        raise ValueError("El movimiento no pertenece a la empresa solicitada.")
    if mov_company is None:
        raise ValueError("company_id es obligatorio para clasificar movimientos.")

    descripcion = _normaliza(getattr(movimiento, "description", None))
    monto = _q2(getattr(movimiento, "amount", Decimal("0.00")))
    reason_codes: list[str] = []

    contraparte = detectar_transferencia_interna(movimiento, candidatos)
    if contraparte is not None:
        return ClasificacionMovimiento(
            movement_kind=TipoMovimientoBancario.TRANSFERENCIA_INTERNA,
            exclude_from_reconciliation=True,
            confidence=Decimal("0.99"),
            source=OrigenClasificacionMovimiento.REGLA,
            reason_codes=["transferencia_interna_par_detectado", "monto_opuesto", "misma_empresa"],
            counterparty_bank_transaction_id=contraparte,
        )

    for kind, patrones, exclude, reason in _REGLAS:
        if _contiene(descripcion, patrones):
            reason_codes = [reason]
            # retiro/fondeo caja chica segun signo si el texto es ambiguo
            if kind == TipoMovimientoBancario.FONDEO_CAJA_CHICA and monto > 0:
                kind = TipoMovimientoBancario.RETIRO_CAJA_CHICA
                reason_codes = ["keyword_retiro_caja", "monto_positivo"]
            elif kind == TipoMovimientoBancario.RETIRO_CAJA_CHICA and monto < 0:
                kind = TipoMovimientoBancario.FONDEO_CAJA_CHICA
                reason_codes = ["keyword_caja_chica", "monto_negativo"]
            return ClasificacionMovimiento(
                movement_kind=kind,
                exclude_from_reconciliation=exclude,
                confidence=Decimal("0.95"),
                source=OrigenClasificacionMovimiento.REGLA,
                reason_codes=reason_codes,
                counterparty_bank_transaction_id=None,
            )

    if _es_transferencia(descripcion):
        # Sin contraparte comprobada no se excluye automaticamente.
        return ClasificacionMovimiento(
            movement_kind=TipoMovimientoBancario.PENDIENTE_CLASIFICAR,
            exclude_from_reconciliation=False,
            confidence=Decimal("0.40"),
            source=OrigenClasificacionMovimiento.REGLA,
            reason_codes=["transferencia_sin_contraparte_confirmada"],
            counterparty_bank_transaction_id=None,
        )

    if monto < 0:
        return ClasificacionMovimiento(
            movement_kind=TipoMovimientoBancario.CARGO_OPERATIVO,
            exclude_from_reconciliation=False,
            confidence=Decimal("0.70"),
            source=OrigenClasificacionMovimiento.REGLA,
            reason_codes=["monto_negativo", "sin_patron_exclusion"],
            counterparty_bank_transaction_id=None,
        )

    return ClasificacionMovimiento(
        movement_kind=TipoMovimientoBancario.ABONO_OPERATIVO,
        exclude_from_reconciliation=False,
        confidence=Decimal("0.70"),
        source=OrigenClasificacionMovimiento.REGLA,
        reason_codes=["monto_positivo", "sin_patron_exclusion"],
        counterparty_bank_transaction_id=None,
    )
