"""Orden de las tablas, decidido en el servidor y paginado en el servidor.

Ordenar en el navegador solo ordena la pagina que vino: con 200 tickets y 10 por
pagina, la persona ve "A, B, C" y cree que la tabla esta ordenada mientras el
resto sigue en otro orden. Por eso la columna y la direccion viajan en la URL y
el `ORDER BY` se aplica ANTES del `OFFSET/LIMIT`.

Las columnas permitidas son un mapa explicito en cada endpoint. No se toma el
nombre que mande el cliente y se pegue en SQL: `orden=id; DROP TABLE...` nunca
llega a la consulta porque solo existen las claves del mapa.
"""

from typing import Any

from sqlalchemy.sql.elements import ColumnElement


class OrdenInvalido(ValueError):
    """La columna o la direccion no estan en la lista permitida."""


def expresion_de_orden(
    columnas: dict[str, ColumnElement[Any]], campo: str | None, direccion: str = "asc"
) -> ColumnElement[Any] | None:
    """La expresion `ORDER BY`, o `None` cuando el cliente no pidio orden.

    Un campo desconocido es un error y no un silencio: si el front pide ordenar
    por una columna que el backend no conoce, tiene que enterarse.
    """
    if campo is None:
        return None
    if campo not in columnas:
        raise OrdenInvalido(f"No se puede ordenar por {campo!r}.")
    if direccion not in ("asc", "desc"):
        raise OrdenInvalido(f"Direccion de orden no valida: {direccion!r}.")
    columna = columnas[campo]
    return columna.desc() if direccion == "desc" else columna.asc()
