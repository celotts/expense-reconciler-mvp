"""Las reglas de deducibilidad mexicana, probadas por sus bordes.

El borde de los $2,000.00 se prueba con los dos centavos que lo rodean porque un
`>=` y un `>` dan el mismo resultado en casi todo el rango y distinto en el
unico caso que importa. Lo mismo con el combustible: la regla no tiene umbral,
asi que un importe pequeno es justamente el caso que una implementacion
perezosa dejaria pasar.

Ningun test llama a un modelo ni a la red: la decision fiscal es determinista o
no es auditable.
"""

from __future__ import annotations

from decimal import Decimal

from app.core.enums import EstadoDeducibilidad
from app.services.deducibilidad_mx import (
    UMBRAL_EFECTIVO,
    es_combustible,
    evaluar_deducibilidad,
)


def _concepto(clave: str | None = None, descripcion: str = "Articulo") -> dict:
    return {"clave_prod_serv": clave, "description": descripcion}


class TestElUmbralDeEfectivo:

    def test_dos_mil_exactos_si_es_deducible(self):
        resultado = evaluar_deducibilidad(
            total=Decimal("2000.00"),
            forma_pago="01",
            tiene_cfdi=True,
            conceptos=[_concepto("43231500", "Licencia de software")],
        )

        assert resultado.estado is EstadoDeducibilidad.DEDUCIBLE
        assert resultado.deducible is True

    def test_dos_mil_un_centavo_ya_no_es_deducible(self):
        resultado = evaluar_deducibilidad(
            total=Decimal("2000.01"),
            forma_pago="01",
            tiene_cfdi=True,
            conceptos=[_concepto("43231500", "Licencia de software")],
        )

        assert resultado.estado is EstadoDeducibilidad.NO_DEDUCIBLE
        assert resultado.motivos == ("efectivo_mayor_a_2000",)

    def test_el_umbral_es_de_la_ley(self):
        # Si alguien "redondea" la regla a 2,500 o a 2,000.50, este test muere.
        assert UMBRAL_EFECTIVO == Decimal("2000.00")

    def test_tarjeta_sin_importe_tope_es_deducible(self):
        resultado = evaluar_deducibilidad(
            total=Decimal("50000.00"),
            forma_pago="03",
            tiene_cfdi=True,
            conceptos=[_concepto("43231500", "Equipo de computo")],
        )

        assert resultado.estado is EstadoDeducibilidad.DEDUCIBLE

    def test_sin_forma_de_pago_no_se_asume_efectivo(self):
        # Inventar que fue efectivo seria inventar una restriccion que el papel
        # no declara. Se decide con lo que hay.
        resultado = evaluar_deducibilidad(
            total=Decimal("5000.00"),
            forma_pago=None,
            tiene_cfdi=True,
        )

        assert resultado.estado is EstadoDeducibilidad.DEDUCIBLE

    def test_la_clave_se_compara_sin_espacios(self):
        resultado = evaluar_deducibilidad(
            total=Decimal("2500.00"),
            forma_pago=" 01 ",
            tiene_cfdi=True,
        )

        assert resultado.estado is EstadoDeducibilidad.NO_DEDUCIBLE


class TestCombustibleEnEfectivo:

    def test_una_carga_pequena_en_efectivo_no_es_deducible(self):
        """La regla de combustible no tiene umbral: $100 en efectivo tampoco."""
        resultado = evaluar_deducibilidad(
            total=Decimal("100.00"),
            forma_pago="01",
            tiene_cfdi=True,
            conceptos=[_concepto("15101501", "Gasolina Magna")],
        )

        assert resultado.estado is EstadoDeducibilidad.NO_DEDUCIBLE
        assert resultado.motivos == ("combustible_en_efectivo",)

    def test_la_misma_carga_con_tarjeta_si_es_deducible(self):
        resultado = evaluar_deducibilidad(
            total=Decimal("100.00"),
            forma_pago="03",
            tiene_cfdi=True,
            conceptos=[_concepto("15101501", "Gasolina Magna")],
        )

        assert resultado.estado is EstadoDeducibilidad.DEDUCIBLE

    def test_reconoce_el_prefijo_del_catalogo_sat(self):
        for clave in ("15101500", "15101501", "15101504", "15101507"):
            assert es_combustible(_concepto(clave, "Cualquier texto")) is True

    def test_reconoce_el_combustible_por_la_descripcion_sin_clave(self):
        assert es_combustible(_concepto(None, "Gasolina Premium")) is True
        assert es_combustible(_concepto(None, "Diesel")) is True
        assert es_combustible(_concepto(None, "DIESEL SIN AZUFRE")) is True
        # Con acento y con mayusculas: el OCR y los tickets de caja no son
        # consistentes con la ortografia.
        assert es_combustible(_concepto(None, "Diésel")) is True
        assert es_combustible(_concepto(None, "COMBUSTIBLE PARA FLOTA")) is True

    def test_no_confunde_alimentos_ni_servicios_con_combustible(self):
        assert es_combustible(_concepto(None, "Alimento premium para mascotas")) is False
        assert es_combustible(_concepto(None, "Servicio de limpieza")) is False
        assert es_combustible(_concepto("43231500", "Licencia de software")) is False

    def test_un_concepto_puede_venir_como_objeto(self):
        """El parser CFDI entrega dataclasses, no dicts. Los dos deben servir."""

        class Concepto:
            clave_prod_serv = "15101504"
            descripcion = "Diesel"

        assert "combustible_en_efectivo" in evaluar_deducibilidad(
            total=Decimal("50.00"),
            forma_pago="01",
            tiene_cfdi=True,
            conceptos=[Concepto()],
        ).motivos


class TestSinCFDI:

    def test_un_ticket_sin_factura_esta_pendiente_y_no_rechazado(self):
        resultado = evaluar_deducibilidad(
            total=Decimal("500.00"),
            forma_pago="01",
            tiene_cfdi=False,
            conceptos=[_concepto("43231500", "Articulo de papelería")],
        )

        assert resultado.estado is EstadoDeducibilidad.PENDIENTE_FACTURA
        assert resultado.motivos == ("sin_cfdi",)

    def test_sin_factura_con_condiciones_ya_visibles_las_reporta(self):
        """El estado es pendiente, pero la condicion fiscal no se oculta.

        Cuando llegue la factura, el motivo ya esta dicho. Y si no llega, el
        reporte de pendientes puede decir que ademas no seria deducible.
        """
        resultado = evaluar_deducibilidad(
            total=Decimal("3000.00"),
            forma_pago="01",
            tiene_cfdi=False,
            conceptos=[_concepto("15101501", "Gasolina Magna")],
        )

        assert resultado.estado is EstadoDeducibilidad.PENDIENTE_FACTURA
        assert resultado.motivos == (
            "sin_cfdi",
            "combustible_en_efectivo",
            "efectivo_mayor_a_2000",
        )

    def test_la_factura_convierte_el_pendiente_en_deducible(self):
        """La misma compra, con y sin CFDI, es la comparacion que importa."""
        sin = evaluar_deducibilidad(
            total=Decimal("500.00"),
            forma_pago="03",
            tiene_cfdi=False,
        )
        con = evaluar_deducibilidad(
            total=Decimal("500.00"),
            forma_pago="03",
            tiene_cfdi=True,
        )

        assert sin.estado is EstadoDeducibilidad.PENDIENTE_FACTURA
        assert con.estado is EstadoDeducibilidad.DEDUCIBLE
