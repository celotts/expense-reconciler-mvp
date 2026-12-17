"""Tickets del periodo que siguen sin CFDI, y el dinero que eso pone en riesgo.

La consulta filtra por empresa SIEMPRE, y esa es la defensa del endpoint: un
reporte fiscal que se pudiera pedir sin decir de que empresa es sumaria gastos
de dos contribuyentes en una sola cifra, y esa cifra no se le puede entregar a
nadie. La empresa la resuelve `EmpresaActiva` desde `X-Company-ID`; el servicio
la recibe ya validada y no la busca en el cuerpo.

Se apoya en `estado_deducibilidad`, no en `uuid_fiscal IS NULL`. La columna es
el veredicto que el sistema ya calculo con las reglas de `deducibilidad_mx`, y
un reporte que recalculara la regla tendria una segunda implementacion que un
dia dira algo distinto que la pantalla del ticket. El estado `PENDIENTE_FACTURA`
es exactamente "todavia no hay factura que lo respalde".

Los importes se suman en la base con `COALESCE`, para que un ticket con
`tax_amount` nulo —las filas mas viejas lo permitian— no convierta la suma en
`NULL` y borre el total del reporte entero.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import EstadoDeducibilidad
from app.models.ticket import TicketModel
from app.schemas.pendientes_factura import (
    ReportePendientesFactura,
    TicketPendienteFactura,
)
from app.services.reporte_cierre import ventana_del_periodo


async def construir_reporte(
    db: AsyncSession,
    *,
    company_id: UUID,
    periodo: str,
) -> ReportePendientesFactura:
    """Los tickets pendientes de factura de la empresa y el periodo.

    El periodo se valida con la misma funcion que el informe de cierre: una
    sola definicion de "que dias son enero" para los dos reportes. Dos regex
    parecidas que un dia acepten meses distintos es la clase de discrepancia
    que nadie nota hasta que los dos numeros no cuadran.
    """
    inicio, fin, _ultimo_dia = ventana_del_periodo(periodo)

    filas = (
        await db.execute(
            select(TicketModel)
            .where(
                TicketModel.company_id == company_id,
                TicketModel.estado_deducibilidad
                == EstadoDeducibilidad.PENDIENTE_FACTURA.value,
                TicketModel.expense_date >= inicio.date(),
                TicketModel.expense_date < fin.date(),
            )
            .order_by(TicketModel.expense_date, TicketModel.provider_name)
        )
    ).scalars().all()

    tickets = [
        TicketPendienteFactura(
            id=fila.id,
            provider_name=fila.provider_name,
            provider_tax_id=fila.provider_tax_id,
            folio=fila.folio,
            expense_date=fila.expense_date,
            total_amount=fila.total_amount,
            tax_amount=fila.tax_amount or Decimal("0.00"),
            estado_deducibilidad=fila.estado_deducibilidad,
            source_type=fila.source_type,
        )
        for fila in filas
    ]

    # La suma se hace en Python sobre las filas que se van a devolver, no en
    # una segunda consulta: si el total y la lista salieran de dos `WHERE`
    # parecidos, un dia el total incluiria una fila que la lista no muestra.
    monto_total = sum((t.total_amount for t in tickets), Decimal("0.00"))
    iva_total = sum((t.tax_amount for t in tickets), Decimal("0.00"))

    return ReportePendientesFactura(
        company_id=company_id,
        periodo=periodo,
        tickets=tickets,
        total_tickets=len(tickets),
        monto_total=monto_total,
        iva_total=iva_total,
    )
