#!/usr/bin/env python3
"""Mutaciones de la identidad del estado de cuenta.

Tres defensas, cada una con su prueba:

- el banco se lee en una ventana mas ancha que la cuenta -> test de integracion;
- la cuenta NO usa la ventana del banco -> test unitario;
- el router usa la ventana del banco -> test de integracion.

Uso:  python3 scripts/verify_estado_cuenta_mutations.py
Salida: 0 si toda mutacion muere, 1 si alguna sobrevive o quedo obsoleta.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PYTHON = "/opt/homebrew/bin/python3.14"
BASE = [
    "env", "-u", "SECRET_KEY", "-u", "POSTGRES_PASSWORD", "-u", "password_inicial",
    "TICKETS_SCAN_RESET_HABILITADO=false", "PYTHONPATH=.", PYTHON, "-m", "pytest",
]
UNIT = [*BASE, "tests/unit/test_estado_cuenta.py", "-q"]
HTTP = [*BASE, "tests/integration/test_estados_cuenta_api.py", "-q"]

MUTACIONES: list[tuple[str, str, str, str, list[str]]] = [
    (
        "la letra pequena con el nombre del banco vuelve a quedar fuera",
        "app/services/estado_cuenta_service.py",
        "    return \"\\n\".join(texto.splitlines()[:BANCO_CABECERA_LINEAS])\n",
        "    return \"\\n\".join(texto.splitlines()[:CABECERA_LINEAS])\n",
        HTTP,
    ),
    (
        "un precio suelto de la letra pequena vuelve a ser ultimos 4",
        "app/services/estado_cuenta_service.py",
        "    cabecera = \"\\n\".join(texto.splitlines()[:CABECERA_LINEAS])\n",
        "    cabecera = cabecera_para_banco(texto)\n",
        UNIT,
    ),
    (
        "el router vuelve a mirar solo los primeros 30 renglones",
        "app/api/estados_cuenta.py",
        "    cabecera = lector.cabecera_para_banco(texto)\n",
        "    cabecera = \"\\n\".join(texto.splitlines()[:lector.CABECERA_LINEAS])\n",
        HTTP,
    ),
]


def main() -> int:
    supervivientes: list[str] = []
    for nombre, archivo, original, mutado, comando in MUTACIONES:
        ruta = RAIZ / archivo
        fuente = ruta.read_text(encoding="utf-8")
        if original not in fuente:
            print(f"  ?    {nombre}")
            print(f"        NO SE ENCONTRO el texto original en {archivo}.")
            supervivientes.append(f"{nombre} (mutacion obsoleta)")
            continue

        try:
            ruta.write_text(fuente.replace(original, mutado, 1), encoding="utf-8")
            proc = subprocess.run(comando, capture_output=True, text=True, cwd=RAIZ)
        finally:
            ruta.write_text(fuente, encoding="utf-8")

        if proc.returncode != 0:
            print(f"  ok   {nombre} (muere)")
        else:
            print(f"  VIVA {nombre} (la prueba no se dio cuenta)")
            supervivientes.append(nombre)

    print()
    if supervivientes:
        print(f"{len(supervivientes)} de {len(MUTACIONES)} mutaciones sobrevivieron:")
        for nombre in supervivientes:
            print(f"  - {nombre}")
        return 1
    print(f"Las {len(MUTACIONES)} mutaciones de la identidad del estado mueren.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
