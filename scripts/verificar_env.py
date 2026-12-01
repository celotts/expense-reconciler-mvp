"""La plantilla de entorno es completa; los archivos locales no se tocan.

`.env.example` es la fuente canonical de que variables existen. `.env` lleva solo
configuracion local y `.env.local` solo los dos secretos. Este script NO borra ni
sobrescribe nada:

- sin opciones, solo lee y reporta, incluso quien lee cada archivo al levantar;
- con `--init`, crea `.env` / `.env.local` solo si no existen, con `open("x")`.

El inventario no se escribe a mano: se lee de los campos de `Settings`, de las
variables que interpolate Compose y de las que el codigo lee con `os.getenv`.
Se lee el fuente en vez de importar `Settings` para que este script corra con
cualquier `python3`, sin depender de `pydantic-settings`.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

SECRETOS = {"SECRET_KEY", "POSTGRES_PASSWORD", "password_inicial"}
LOCALES_SECRETOS = ("SECRET_KEY", "POSTGRES_PASSWORD")

_CAMPO_SETTINGS = re.compile(r"^    ([A-Z][A-Z0-9_]*)\s*:", re.MULTILINE)
_INTERPOLADAS = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)")
# `$$VAR` es el escape de Compose: la variable la expande el shell DENTRO del
# contenedor. Sigue siendo configuracion del proyecto y va en la plantilla.
_ESCAPADAS = re.compile(r"\$\$([A-Za-z_][A-Za-z0-9_]*)")
_ACTIVA = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_COMENTADA = re.compile(r"^\s*#\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", re.MULTILINE)
# Leidas directamente con os.getenv, fuera de pydantic-settings.
_DEL_CODIGO = ("email", "password_inicial", "AGENT_OLLAMA_MODEL")
_RUTAS_ENV_FILE = re.compile(r"^\s*-\s+path:\s+(\S+)\s*$", re.MULTILINE)


def _pasa_make(makefile: str, nombre: str) -> bool:
    # `--env-file .env` no debe confundirse con `--env-file .env.local`.
    return bool(re.search(r"--env-file\s+" + re.escape(nombre) + r"(?:\s|$)", makefile))


def fuentes(raiz: Path = RAIZ) -> list[str]:
    """Quien lee cada archivo al levantar contenedores, sin suposiciones.

    La respuesta a "cual de los tres env se usa" no puede vivir solo en la
    cabecera de un archivo: aqui se comprueba en las recetas y en Compose, que
    son los dos sitios que pueden hacer que un archivo exista de verdad.
    """
    makefile = (raiz / "Makefile").read_text(encoding="utf-8")
    compose = (raiz / "docker-compose.yml").read_text(encoding="utf-8")
    inyectadas = set(_RUTAS_ENV_FILE.findall(compose))
    lineas = [".env.example: SOLO plantilla; nadie lo pasa con --env-file ni lo declara env_file:"]
    for nombre in (".env", ".env.local"):
        partes = []
        if _pasa_make(makefile, nombre):
            partes.append("--env-file (interpola ${VAR})")
        if nombre in inyectadas:
            partes.append("env_file: (inyecta variables al contenedor)")
        lineas.append(f"{nombre}: " + (" y ".join(partes) if partes else "NADIE lo lee"))
    return lineas


class ArchivoEnv:
    def __init__(self, ruta: Path):
        self.ruta = ruta
        self.texto = ruta.read_text(encoding="utf-8") if ruta.exists() else ""
        self.activas: dict[str, str] = {}
        self.duplicadas: list[str] = []
        for numero, linea in enumerate(self.texto.splitlines(), 1):
            encontrada = _ACTIVA.match(linea)
            if not encontrada:
                continue
            clave = encontrada.group(1)
            if clave in self.activas:
                self.duplicadas.append(f"{clave} (linea {numero})")
            self.activas[clave] = encontrada.group(2)
        self.comentadas = set(_COMENTADA.findall(self.texto))

    @property
    def documentadas(self) -> set[str]:
        return set(self.activas) | self.comentadas

    def valores_para(self, clave: str) -> list[str]:
        return [
            linea.split("=", 1)[1]
            for linea in self.texto.splitlines()
            if linea.startswith(f"{clave}=")
        ]


def inventario(raiz: Path = RAIZ) -> list[str]:
    config = (raiz / "app" / "core" / "config.py").read_text(encoding="utf-8")
    compose = (raiz / "docker-compose.yml").read_text(encoding="utf-8")
    claves = set(_CAMPO_SETTINGS.findall(config))
    claves.update(_INTERPOLADAS.findall(compose))
    claves.update(_ESCAPADAS.findall(compose))
    claves.update(_DEL_CODIGO)
    return sorted(claves)


def revisar(raiz: Path = RAIZ, estricto: bool = False) -> tuple[list[str], list[str]]:
    """Solo lee. Devuelve (errores, avisos); nunca escribe archivos."""
    errores: list[str] = []
    avisos: list[str] = []
    claves = inventario(raiz)

    # Si alguna de las dos desaparece de las recetas o de Compose, el arranque
    # se rompe en silencio: sin --env-file no se interpola la contrasena y sin
    # env_file: la API no recibe SECRET_KEY. Es un error, no una preferencia.
    makefile = (raiz / "Makefile").read_text(encoding="utf-8")
    compose = (raiz / "docker-compose.yml").read_text(encoding="utf-8")
    inyectadas = set(_RUTAS_ENV_FILE.findall(compose))
    for nombre in (".env", ".env.local"):
        if not _pasa_make(makefile, nombre):
            errores.append(f"ninguna receta pasa {nombre} con --env-file; Compose no interpolatearia")
        if nombre not in inyectadas:
            errores.append(f"{nombre} no esta en env_file: de Compose; no llegaria al contenedor")
    if _pasa_make(makefile, ".env.example") or ".env.example" in inyectadas:
        errores.append(".env.example no se usa para levantar: es solo la plantilla")

    plantilla = ArchivoEnv(raiz / ".env.example")
    config = ArchivoEnv(raiz / ".env")
    local = ArchivoEnv(raiz / ".env.local")

    for nombre, archivo in ((".env.example", plantilla), (".env", config), (".env.local", local)):
        if not archivo.ruta.exists():
            errores.append(f"falta {nombre}; crealo con `make env-init` (no sobrescribe nada)")
        if archivo.duplicadas:
            errores.append(f"{nombre} tiene claves repetidas: {', '.join(archivo.duplicadas)}")

    faltan_en_plantilla = set(claves) - plantilla.documentadas
    if faltan_en_plantilla:
        errores.append(
            ".env.example no es completo; faltan: " + ", ".join(sorted(faltan_en_plantilla))
        )

    for nombre, archivo in ((".env.example", plantilla), (".env", config)):
        secretos_activos = set(archivo.activas) & SECRETOS
        if secretos_activos:
            errores.append(
                f"{nombre} lleva valores de secreto: {', '.join(sorted(secretos_activos))}"
            )

    desconocidas = set(config.activas) - set(claves)
    if desconocidas:
        errores.append(
            ".env tiene claves que ningun componente consume: "
            + ", ".join(sorted(desconocidas))
        )

    if local.ruta.exists() and set(local.activas) != set(LOCALES_SECRETOS):
        errores.append(
            ".env.local debe tener exactamente "
            + " y ".join(LOCALES_SECRETOS)
            + (f"; tiene: {', '.join(sorted(local.activas))}" if local.activas else "; esta vacio")
        )

    for clave in LOCALES_SECRETOS:
        for valor in local.valores_para(clave):
            if not valor.strip():
                errores.append(f".env.local tiene {clave}= vacia")
    for valor in local.valores_para("SECRET_KEY"):
        if valor.strip() and len(valor.strip()) < 32:
            errores.append("SECRET_KEY en .env.local tiene menos de 32 caracteres")

    for linea in config.texto.splitlines():
        if not linea.startswith("DATABASE_URL="):
            continue
        usuario_y_host, _, _ = linea.partition("@")
        if usuario_y_host.count(":") > 1:
            errores.append("DATABASE_URL de .env lleva contrasena: la arma Compose")

    if config.activas.get("TICKETS_SCAN_RESET_HABILITADO", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        avisos.append("TICKETS_SCAN_RESET_HABILITADO=true: POST /scan/reset existe")

    faltan_en_config = set(claves) - SECRETOS - set(config.activas)
    if faltan_en_config:
        mensaje = (
            f".env no nombra {len(faltan_en_config)} claves; usan los defaults de "
            "Settings/compose: " + ", ".join(sorted(faltan_en_config))
        )
        (errores if estricto else avisos).append(mensaje)

    return errores, avisos


def inicializar(raiz: Path = RAIZ) -> None:
    """Crea archivos ausentes. Si existen, los deja exactamente como estan."""
    plantilla = (raiz / ".env.example").read_text(encoding="utf-8")
    secretos = (
        f"SECRET_KEY={secrets.token_urlsafe(48)}\n"
        f"POSTGRES_PASSWORD={secrets.token_urlsafe(48)}\n"
    )
    for nombre, contenido in ((".env", plantilla), (".env.local", secretos)):
        destino = raiz / nombre
        try:
            with destino.open("x", encoding="utf-8") as manejador:
                manejador.write(contenido)
        except FileExistsError:
            print(f"{nombre}: ya existe; no tocado")
            continue
        os.chmod(destino, 0o600)
        print(f"{nombre}: creado con permisos 600")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init", action="store_true", help="crea archivos ausentes; nunca sobrescribe")
    parser.add_argument("--strict", action="store_true", help="exige que .env nombre todas las claves")
    args = parser.parse_args(argv)

    if args.init:
        inicializar(RAIZ)
        return 0

    errores, avisos = revisar(RAIZ, estricto=args.strict)
    print("Quien lee cada archivo al levantar contenedores:")
    for linea in fuentes(RAIZ):
        print(f"  {linea}")
    for aviso in avisos:
        print(f"AVISO: {aviso}")
    for error in errores:
        print(f"ERROR: {error}", file=sys.stderr)
    if errores:
        print(f"{len(errores)} problema(s) de entorno; nada fue modificado.", file=sys.stderr)
        return 1
    print(f"Entorno consistente: {len(inventario(RAIZ))} claves documentadas; nada modificado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
