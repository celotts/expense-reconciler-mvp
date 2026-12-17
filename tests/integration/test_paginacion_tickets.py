"""La paginacion de la tabla de tickets NO se inventa en el navegador.

El total viaja en `X-Total-Count` y lo calcula el servidor con la MISMA clausula
WHERE que la consulta paginada. Si se contara por separado, un filtro nuevo
(sin_categoria, empresa) se anadiria en un sitio y se olvidaria en el otro, y la
tabla diria "1 de 1" mientras quedan tickets fuera de alcance.

El front pide siempre 10 filas. Aqui se comprueba que el servidor responde solo
esa pagina y que el total sigue siendo el de la consulta completa.
"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.models.company import CompanyModel


async def _crear(cliente: AsyncClient, compañía, prefijo: str, cuantos: int, categoria: str | None = None):
    for i in range(cuantos):
        cuerpo = {
            "company_id": str(compañía.id),
            "provider_name": f"{prefijo} {i}",
            "total_amount": f"{100 + i}.00",
            "expense_date": "2026-01-15",
        }
        if categoria:
            cuerpo["category"] = categoria
        respuesta = await cliente.post("/api/v1/tickets/", json=cuerpo)
        assert respuesta.status_code == 201, respuesta.text


class TestPaginacionDeLaTablaDeTickets:
    @pytest.mark.asyncio
    async def test_pide_diez_y_el_total_viene_del_servidor(self, async_client: AsyncClient, test_company):
        await _crear(async_client, test_company, "PAGINA", 12)

        primera = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&skip=0&limit=10"
        )
        assert primera.status_code == 200
        assert len(primera.json()) == 10
        assert primera.headers["X-Total-Count"] == "12"

        segunda = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&skip=10&limit=10"
        )
        assert segunda.status_code == 200
        assert len(segunda.json()) == 2
        assert segunda.headers["X-Total-Count"] == "12"

        # Ningun proveedor se repite entre paginas: la paginacion no duplica
        # filas ni se salta una.
        nombres_primera = {f["provider_name"] for f in primera.json()}
        nombres_segunda = {f["provider_name"] for f in segunda.json()}
        assert nombres_primera.isdisjoint(nombres_segunda)
        assert len(nombres_primera | nombres_segunda) == 12

    @pytest.mark.asyncio
    async def test_el_total_sigue_los_mismos_filtros_del_select(self, async_client: AsyncClient, test_company):
        await _crear(async_client, test_company, "SIN CAT", 12)
        await _crear(async_client, test_company, "CON CAT", 3, categoria="PAPELERIA")

        sin_categoria = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&sin_categoria=true&skip=0&limit=10"
        )
        assert sin_categoria.headers["X-Total-Count"] == "12"
        assert len(sin_categoria.json()) == 10

        con_categoria = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&con_categoria=true&skip=0&limit=10"
        )
        assert con_categoria.headers["X-Total-Count"] == "3"
        assert len(con_categoria.json()) == 3

        por_categoria = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&categoria=PAPELERIA&skip=0&limit=10"
        )
        assert por_categoria.headers["X-Total-Count"] == "3"

    @pytest.mark.asyncio
    async def test_el_total_es_de_la_empresa_activa(self, async_client: AsyncClient, test_company, db_session):
        ajena = CompanyModel(name="Otra", tax_id=f"OTRA{uuid4().hex[:9].upper()}")
        db_session.add(ajena)
        await db_session.commit()
        await db_session.refresh(ajena)

        await _crear(async_client, test_company, "MIA", 11)
        await _crear(async_client, ajena, "AJENA", 4)

        respuesta = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&skip=0&limit=10"
        )
        assert respuesta.headers["X-Total-Count"] == "11"
        assert all(f["provider_name"].startswith("MIA") for f in respuesta.json())

    @pytest.mark.asyncio
    async def test_limite_fuera_de_rango_se_rechaza(self, async_client: AsyncClient, test_company):
        sin_filas = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&skip=-1&limit=10"
        )
        assert sin_filas.status_code == 422

        demasiadas = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&skip=0&limit=5000"
        )
        assert demasiadas.status_code == 422

    @pytest.mark.asyncio
    async def test_el_orden_se_aplica_antes_de_paginar(
        self, async_client: AsyncClient, test_company
    ):
        for nombre in ["ZETA", "ALFA", "BETA"]:
            respuesta = await async_client.post(
                "/api/v1/tickets/",
                json={
                    "company_id": str(test_company.id),
                    "provider_name": nombre,
                    "total_amount": "10.00",
                    "expense_date": "2026-02-10",
                },
            )
            assert respuesta.status_code == 201, respuesta.text

        primera = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}"
            "&ordenar_por=provider_name&direccion=asc&skip=0&limit=2"
        )
        assert primera.status_code == 200
        assert [f["provider_name"] for f in primera.json()] == ["ALFA", "BETA"]
        assert primera.headers["X-Total-Count"] == "3"

        segunda = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}"
            "&ordenar_por=provider_name&direccion=asc&skip=2&limit=2"
        )
        assert [f["provider_name"] for f in segunda.json()] == ["ZETA"]

        descendente = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}"
            "&ordenar_por=provider_name&direccion=desc&skip=0&limit=3"
        )
        assert [f["provider_name"] for f in descendente.json()] == ["ZETA", "BETA", "ALFA"]

    @pytest.mark.asyncio
    async def test_una_columna_no_permitida_no_llega_al_sql(
        self, async_client: AsyncClient, test_company
    ):
        respuesta = await async_client.get(
            f"/api/v1/tickets/?company_id={test_company.id}&ordenar_por=raw_text"
        )
        assert respuesta.status_code == 422
