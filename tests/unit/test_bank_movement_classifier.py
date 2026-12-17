from decimal import Decimal
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.enums import TipoMovimientoBancario
from app.services.bank_movement_classifier import clasificar_movimiento_bancario


def _tx(**kwargs):
    base = {
        "id": uuid4(),
        "company_id": uuid4(),
        "transaction_date": date(2026, 1, 10),
        "amount": Decimal("-100.00"),
        "description": "COMPRA POS",
        "reference": None,
        "cuenta_id": uuid4(),
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


class TestClasificadorDeterminista:
    def test_cargo_operativo_por_defecto(self):
        tx = _tx(description="PAGO A PROVEEDOR", amount=Decimal("-250.00"))
        r = clasificar_movimiento_bancario(tx, company_id=tx.company_id)
        assert r.movement_kind == TipoMovimientoBancario.CARGO_OPERATIVO
        assert r.exclude_from_reconciliation is False
        assert "monto_negativo" in r.reason_codes

    def test_comision_excluida(self):
        tx = _tx(description="COMISION SPEI", amount=Decimal("-12.00"))
        r = clasificar_movimiento_bancario(tx, company_id=tx.company_id)
        assert r.movement_kind == TipoMovimientoBancario.COMISION_BANCARIA
        assert r.exclude_from_reconciliation is True

    def test_pago_tarjeta_excluido(self):
        tx = _tx(description="PAGO TDC BBVA", amount=Decimal("-1500.00"))
        r = clasificar_movimiento_bancario(tx, company_id=tx.company_id)
        assert r.movement_kind == TipoMovimientoBancario.PAGO_TARJETA
        assert r.exclude_from_reconciliation is True

    def test_fondeo_caja_chica_excluido(self):
        tx = _tx(description="RETIRO CAJA CHICA", amount=Decimal("-500.00"))
        r = clasificar_movimiento_bancario(tx, company_id=tx.company_id)
        assert r.movement_kind == TipoMovimientoBancario.FONDEO_CAJA_CHICA
        assert r.exclude_from_reconciliation is True

    def test_detecta_transferencia_interna_misma_empresa(self):
        company_id = uuid4()
        out_id = uuid4()
        in_id = uuid4()
        salida = _tx(
            id=out_id,
            company_id=company_id,
            amount=Decimal("-1000.00"),
            description="TRASPASO SPEI 123456",
            reference="123456",
            transaction_date=date(2026, 1, 10),
            cuenta_id=uuid4(),
        )
        entrada = _tx(
            id=in_id,
            company_id=company_id,
            amount=Decimal("1000.00"),
            description="TRASPASO SPEI 123456",
            reference="123456",
            transaction_date=date(2026, 1, 11),
            cuenta_id=uuid4(),
        )
        r = clasificar_movimiento_bancario(salida, candidatos=[salida, entrada], company_id=company_id)
        assert r.movement_kind == TipoMovimientoBancario.TRANSFERENCIA_INTERNA
        assert r.exclude_from_reconciliation is True
        assert r.counterparty_bank_transaction_id == in_id

    def test_no_detecta_transferencia_de_otra_empresa(self):
        company_a = uuid4()
        company_b = uuid4()
        salida = _tx(company_id=company_a, amount=Decimal("-1000.00"), description="TRASPASO SPEI 999", reference="999")
        entrada = _tx(company_id=company_b, amount=Decimal("1000.00"), description="TRASPASO SPEI 999", reference="999")
        r = clasificar_movimiento_bancario(salida, candidatos=[salida, entrada], company_id=company_a)
        assert r.movement_kind != TipoMovimientoBancario.TRANSFERENCIA_INTERNA
        assert r.counterparty_bank_transaction_id is None

    def test_requiere_company_id_coherente(self):
        tx = _tx()
        with pytest.raises(ValueError):
            clasificar_movimiento_bancario(tx, company_id=uuid4())
