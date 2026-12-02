"""El reporte de tickets sin factura, para pedirlas antes de que cierre el mes.

Es una pregunta distinta de la que responde el informe de cierre: este reporte
no dice cuanto se gasto, dice **cuanto de lo gastado esta en riesgo de no ser
deducible por falta de CFDI**. Por eso no reutiliza `ReporteCierreMensual`: un
schema que sirve para dos preguntas distintas acaba teniendo campos que una de
las dos no puede llenar, y un campo vacio en un reporte se lee como un cero.

Los importes van en `Decimal` y se suman en la base, no en el navegador. El
mismo argumento de `01_caja_chica`: el servidor es el que decide cuanto dinero
esta en riesgo, y el front solo lo formatea.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class TicketPendienteFactura(BaseModel):
    """Una fila del reporte: el gasto y lo que le falta para ser deducible."""

    id: UUID
    provider_name: str
    provider_tax_id: str | None = None
    folio: str | None = None
    expense_date: date
    total_amount: Decimal
    tax_amount: Decimal
    estado_deducibilidad: str
    source_type: str | None = None


class ReportePendientesFactura(BaseModel):
    """Los tickets del periodo que siguen sin CFDI, con el dinero en riesgo.

    `monto_total` es el importe de los gastos y `iva_total` el IVA que se
    perderia como acreditable. Van separados porque son dos perdidas distintas:
    una afecta el ISR y la otra el IVA, y sumarlas daria una cifra que no
    corresponde a ninguna declaracion.
    """

    company_id: UUID
    periodo: str
    tickets: list[TicketPendienteFactura]
    total_tickets: int
    monto_total: Decimal
    iva_total: Decimal
