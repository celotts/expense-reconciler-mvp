"""`.env.example` es completo y los archivos locales nunca se tocan.

La estandarizacion no puede consistir en copiar la plantilla sobre `.env`: eso
borraria la configuracion de la maquina y los secretos. Por eso la puerta es de
solo lectura y el iniciador usa `open("x")`. Los tests de abajo comprueban las
dos mitades, incluido el caso de que el verificador modifique archivos por
accidente.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))

import verificar_env as ve  # noqa: E402

SECRETO_LARGO = "k" * 48


def _huella(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def _raiz_de_prueba(tmp_path: Path, env: str, local: str) -> Path:
    """Copia solo lo que el verificador lee; nunca toca los archivos reales."""
    (tmp_path / "app" / "core").mkdir(parents=True)
    (tmp_path / ".env.example").write_text((RAIZ / ".env.example").read_text())
    (tmp_path / "docker-compose.yml").write_text((RAIZ / "docker-compose.yml").read_text())
    (tmp_path / "Makefile").write_text((RAIZ / "Makefile").read_text())
    (tmp_path / "app" / "core" / "config.py").write_text(
        (RAIZ / "app" / "core" / "config.py").read_text()
    )
    (tmp_path / ".env").write_text(env)
    (tmp_path / ".env.local").write_text(local)
    return tmp_path


def _local_valido() -> str:
    return f"SECRET_KEY={SECRETO_LARGO}\nPOSTGRES_PASSWORD={SECRETO_LARGO}\n"


class TestLaPlantillaEsCompleta:
    def test_nombra_todas_las_variables_del_proyecto(self):
        plantilla = ve.ArchivoEnv(RAIZ / ".env.example")
        faltan = set(ve.inventario(RAIZ)) - plantilla.documentadas
        assert not faltan, f".env.example no es completo; faltan: {sorted(faltan)}"

    def test_las_claves_de_settings_estan_en_el_inventario(self):
        from app.core.config import Settings

        assert set(Settings.model_fields) <= set(ve.inventario(RAIZ))

    def test_las_claves_que_faltaban_ya_estan_documentadas(self):
        documentadas = ve.ArchivoEnv(RAIZ / ".env.example").documentadas
        esperadas = {
            "POSTGRES_USER",
            "POSTGRES_DB",
            "SECRET_KEY",
            "POSTGRES_PASSWORD",
            "password_inicial",
            "AGENT_OLLAMA_MODEL",
            "OLLAMA_KEEP_ALIVE",
            "OLLAMA_NUM_PARALLEL",
            "MAX_LADO_VISION",
            "IMAGENES_VISION_PRIMERO",
            "TICKETS_SCAN_RESET_HABILITADO",
            "TICKETS_EXPORT_HOST_DIR",
            "TICKETS_VERDAD_HOST_DIR",
        }
        assert esperadas <= documentadas, sorted(esperadas - documentadas)

    def test_los_secretos_estan_comentados_y_no_tienen_valor(self):
        plantilla = ve.ArchivoEnv(RAIZ / ".env.example")
        assert not (set(plantilla.activas) & ve.SECRETOS)
        assert ve.SECRETOS <= plantilla.comentadas


class TestElCheckSoloLee:
    def test_revisar_no_modifica_los_archivos_locales(self):
        rutas = (RAIZ / ".env", RAIZ / ".env.local")
        antes = tuple(_huella(ruta) for ruta in rutas)
        ve.revisar(RAIZ)
        assert tuple(_huella(ruta) for ruta in rutas) == antes

    def test_el_makefile_expone_las_dos_recetas(self):
        texto = (RAIZ / "Makefile").read_text()
        for objetivo in ("env-check", "env-init"):
            assert f"\n{objetivo}:\n" in texto, f"falta la receta {objetivo}"
        assert "scripts/verificar_env.py" in texto

    def test_detecta_un_secreto_en_env(self, tmp_path):
        raiz = _raiz_de_prueba(
            tmp_path,
            "DATABASE_URL=postgresql+asyncpg://admin@127.0.0.1:5434/x\n"
            f"SECRET_KEY={SECRETO_LARGO}\n",
            _local_valido(),
        )
        errores, _ = ve.revisar(raiz)
        assert any("SECRET_KEY" in error and "secreto" in error for error in errores)

    def test_detecta_una_clave_que_nadie_consume(self, tmp_path):
        raiz = _raiz_de_prueba(
            tmp_path,
            "DATABASE_URL=postgresql+asyncpg://admin@127.0.0.1:5434/x\nCHAVE_NUEVA=1\n",
            _local_valido(),
        )
        errores, _ = ve.revisar(raiz)
        assert any("CHAVE_NUEVA" in error for error in errores)

    def test_no_exige_copiar_toda_la_configuracion_al_env(self, tmp_path):
        raiz = _raiz_de_prueba(
            tmp_path,
            "DATABASE_URL=postgresql+asyncpg://admin@127.0.0.1:5434/x\n",
            _local_valido(),
        )
        errores, avisos = ve.revisar(raiz)
        assert not errores, errores
        assert any("no nombra" in aviso for aviso in avisos)

        errores, _ = ve.revisar(raiz, estricto=True)
        assert any("no nombra" in error for error in errores)

    def test_dice_quien_leva_los_contenedores(self):
        lineas = ve.fuentes(RAIZ)
        assert any(linea.startswith(".env.example: SOLO plantilla") for linea in lineas)
        for nombre in (".env", ".env.local"):
            linea = next(linea for linea in lineas if linea.startswith(f"{nombre}:"))
            assert "--env-file" in linea, linea
            assert "env_file:" in linea, linea

    def test_sin_env_file_el_arranque_se_rompe_y_el_check_lo_dice(self, tmp_path):
        raiz = _raiz_de_prueba(tmp_path, "DATABASE_URL=x\n", _local_valido())
        compose = raiz / "docker-compose.yml"
        compose.write_text(compose.read_text().replace("      - path: .env.local\n", ""))
        errores, _ = ve.revisar(raiz)
        assert any(".env.local no esta en env_file:" in error for error in errores)

    def test_sin_env_file_en_la_receta_compose_no_interpola(self, tmp_path):
        raiz = _raiz_de_prueba(tmp_path, "DATABASE_URL=x\n", _local_valido())
        makefile = raiz / "Makefile"
        makefile.write_text(makefile.read_text().replace("--env-file .env.local ", ""))
        errores, _ = ve.revisar(raiz)
        assert any("ninguna receta pasa .env.local" in error for error in errores)

    def test_la_plantilla_nunca_se_pasa_a_compose(self, tmp_path):
        raiz = _raiz_de_prueba(tmp_path, "DATABASE_URL=x\n", _local_valido())
        makefile = raiz / "Makefile"
        makefile.write_text(
            makefile.read_text().replace("--env-file .env ", "--env-file .env.example ")
        )
        errores, _ = ve.revisar(raiz)
        assert any(".env.example no se usa para levantar" in error for error in errores)


class TestElIniciadorNoBorra:
    def test_no_sobrescribe_archivos_que_ya_existen(self, tmp_path):
        (tmp_path / ".env.example").write_text((RAIZ / ".env.example").read_text())
        (tmp_path / ".env").write_text("DATABASE_URL=la-mia\n")
        (tmp_path / ".env.local").write_text("SECRET_KEY=la-mia\n")

        ve.inicializar(tmp_path)

        assert (tmp_path / ".env").read_text() == "DATABASE_URL=la-mia\n"
        assert (tmp_path / ".env.local").read_text() == "SECRET_KEY=la-mia\n"

    def test_crea_solo_los_que_faltan_con_permisos_600(self, tmp_path):
        (tmp_path / ".env.example").write_text((RAIZ / ".env.example").read_text())

        ve.inicializar(tmp_path)

        config = ve.ArchivoEnv(tmp_path / ".env")
        secretos = ve.ArchivoEnv(tmp_path / ".env.local")
        assert config.texto == (tmp_path / ".env.example").read_text()
        assert set(secretos.activas) == set(ve.LOCALES_SECRETOS)
        assert len(secretos.activas["SECRET_KEY"]) >= 32
        assert secretos.activas["POSTGRES_PASSWORD"]
        for nombre in (".env", ".env.local"):
            modo = stat.S_IMODE(os.stat(tmp_path / nombre).st_mode)
            assert modo == 0o600, f"{nombre} quedo con permisos {modo:o}"
