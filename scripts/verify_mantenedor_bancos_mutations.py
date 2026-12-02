#!/usr/bin/env python3
"""Mutaciones del alta de cuentas del lado del navegador.

`npm run verify:bancos` mira el HTML del formulario real, no el texto del
codigo. Aqui se quitan siete decisiones y se exige que el verificador muera:

- sin la opcion vacia, el banco parece elegido pero el cuerpo lleva `''`;
- sin la alerta dentro del formulario, el 422 queda detras del modal;
- sin la guardia de `banco_id`, se gasta una peticion que ya se sabe que da 422;
- sin `required`, el navegador deja enviar el formulario incompleto;
- al editar, exigir el numero que el servidor no devuelve hace imposible
  cambiar solo el alias;
- al editar, dejar mover la cuenta de banco es registrar otra cuenta;
- sin el placeholder, el campo vacio no dice que conserva el numero actual y
  se lee como "borrar".

Uso:  python3 scripts/verify_mantenedor_bancos_mutations.py
Salida: 0 si toda mutacion muere, 1 si alguna sobrevive o quedo obsoleta.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
ARCHIVO = "front/src/pages/BankTransactions.tsx"
VERIFICADOR = "verify:bancos"

MUTACIONES: list[tuple[str, str, str]] = [
    (
        "el selector vuelve a ocultar que no hay banco elegido",
        "          { value: '', label: 'Seleccione un banco' },\n",
        "",
    ),
    (
        "el error del 422 vuelve a quedar detras del modal",
        "      <AvisoErrorDelModal mensaje={error} />\n",
        "",
    ),
    (
        "un cuerpo con banco vacio se envia igual al servidor",
        "  if (modo === 'crear' && !datos.banco_id) return 'Seleccione un banco antes de registrar la cuenta.';\n",
        "",
    ),
    (
        "el navegador deja de bloquear el formulario incompleto",
        "        required\n      />\n      <Input label=\"Alias\"",
        "      />\n      <Input label=\"Alias\"",
    ),
    (
        "la edicion vuelve a exigir el numero que no se puede precargar",
        "        required={!editando}\n",
        "        required\n",
    ),
    (
        "la edicion deja mover la cuenta de banco",
        "        disabled={editando}\n",
        "        disabled={false}\n",
    ),
    (
        "el formulario deja de decir que vacio conserva el numero",
        "        placeholder={editando ? `Dejar en blanco para conservar ${numeroActual ?? 'el actual'}` : undefined}\n",
        "",
    ),
]


def main() -> int:
    supervivientes: list[str] = []
    ruta = RAIZ / ARCHIVO
    fuente = ruta.read_text(encoding="utf-8")

    for nombre, original, mutado in MUTACIONES:
        if original not in fuente:
            print(f"  ?    {nombre}")
            print(f"        NO SE ENCONTRO el texto original en {ARCHIVO}.")
            supervivientes.append(f"{nombre} (mutacion obsoleta)")
            continue

        try:
            ruta.write_text(fuente.replace(original, mutado, 1), encoding="utf-8")
            proc = subprocess.run(
                ["npm", "--prefix", "front", "run", VERIFICADOR],
                capture_output=True,
                text=True,
                cwd=RAIZ,
            )
        finally:
            ruta.write_text(fuente, encoding="utf-8")

        if proc.returncode != 0:
            print(f"  ok   {nombre} (detectada por {VERIFICADOR})")
        else:
            print(f"  VIVA {nombre} ({VERIFICADOR} no se dio cuenta)")
            supervivientes.append(nombre)

    print()
    if supervivientes:
        print(f"{len(supervivientes)} de {len(MUTACIONES)} mutaciones sobrevivieron:")
        for nombre in supervivientes:
            print(f"  - {nombre}")
        return 1
    print(f"Las {len(MUTACIONES)} mutaciones del alta de cuentas del front mueren.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
