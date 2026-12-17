.PHONY: build up up-force down logs ps stats disk clean prune insomnia insomnia-check \
        env-check env-init verificar-defensas \
        migrar migrar-list migrar-estado up-dev up-qa up-prod up_dev up_qa

# Forzar el socket correcto de Docker en macOS si Docker Desktop lo requiere
export DOCKER_HOST ?= unix://$(HOME)/.docker/run/docker.sock

# Ambiente: prod (default), dev o qa. Se puede usar con `make up ENV=dev`.
ENV ?= prod
COMPOSE_FILES := -f docker-compose.yml
# Compose no interpola desde `env_file:`, solo desde `--env-file`. Cada receta
# que parsea el proyecto lleva los dos.
#
# `unexport` es lo que hace que esos archivos GANEN al shell. Compose resuelve
# `${POSTGRES_PASSWORD:?...}` primero desde el entorno del proceso: si el shell
# exporta una clave distinta de `.env.local`, Postgres nace con la del archivo
# (`env_file:`) y `migraciones` intenta entrar con la del shell -> `password
# authentication failed`. MEDIDO el 2026-11-29 en `make up`: exit 2 antes de
# crear la API. `env -u ... make up` arreglaba una corrida y no el proyecto.
# Las tres se quitan juntas: `password_inicial` es el alias que compose inyecta,
# y `SECRET_KEY` es el otro secreto que no debe venir del entorno del shell.
unexport SECRET_KEY POSTGRES_PASSWORD password_inicial

ifeq ($(ENV),dev)
COMPOSE_FILES += -f docker-compose.dev.yml
else ifeq ($(ENV),qa)
COMPOSE_FILES += -f docker-compose.qa.yml
endif

build:
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local build

# up reconstruye las imagenes (usa cache de capas) antes de levantar,
# para no usar imagenes vieja cuando cambia requirements.txt o el codigo del front.
#
# `--wait` Y POR QUE HACE FALTA
# ------------------------------
# Sin `--wait`, `docker compose up -d` devuelve el control en cuanto los
# contenedores EXISTEN, que no es lo mismo que estén sirviendo. Quien lo corre
# abre `localhost:3000` al segundo 2 y encuentra el front sin API detras.
#
# No es una carrera teorica: es lo que pasaba. `expense-api` espera a que
# Postgres este healthy, y su healthcheck tiene que preguntar por el esquema
# (no por el socket) porque durante el init la conexion responde antes de que
# existan las tablas — MEDIDO: `pg_isready` decia "aceptando conexiones" a los
# 1.3s y `tickets` existia a los 21s. Sin `--wait` no hay forma de saber si ya
# se puede abrir el navegador.
#
# `--wait-timeout 120` y no el default: el arranque incluye `init.sql` en una
# base nueva y la subida de uvicorn con torch. Si se pasa, `make up` sale con
# codigo != 0 y dice CUAL contenedor no llego — que es la unica forma de que un
# fallo de arranque sea visible en vez de silencioso.
# DOS PASOS, Y POR QUE NO UNO SOLO
# ---------------------------------
# `modelos` es un instalador de UNA PASADA: corre el script, deja los modelos en
# el volumen y sale con 0. `--wait` no distingue "salio bien" de "se cayo": con
# el servicio en estado `exited` devuelve **1** igual. MEDIDO el 2026-10-31:
# `docker compose up -d --wait` -> EXIT 1 con `container expense_modelos exited
# (0)`, y `make up` acababa en "Error 1" en CADA corrida aunque el stack quedara
# arriba y sirviendo.
#
# El primer paso levanta todo y sigue respetando `depends_on:
# service_completed_successfully`, asi que el API no arranca hasta que los
# modelos terminaron de bajar. El segundo espera SOLO a los que tienen que
# quedarse sirviendo: con `--no-deps`, `modelos` no entra en la espera y el
# codigo de salida dice la verdad.
up: build
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local up -d --remove-orphans
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local up -d --no-deps --wait --wait-timeout 120 expense-api expense-front

# up-force ignora la cache de Docker y rehace todas las capas.
# El `--wait` es el mismo y por el mismo motivo: `--no-cache` tarda mas, no
# significa que la app quede mas lista.
up-force:
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local build --no-cache
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local up -d --remove-orphans
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local up -d --no-deps --wait --wait-timeout 120 expense-api expense-front

up-dev:
	$(MAKE) up ENV=dev

up-qa:
	$(MAKE) up ENV=qa

up-prod:
	$(MAKE) up ENV=prod

up_dev:
	$(MAKE) up ENV=dev

up_qa:
	$(MAKE) up ENV=qa

down:
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local down

ps:
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local ps

logs:
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local logs -f

# Consumo de RAM/CPU en vivo contra la cuota de cada contenedor.
stats:
	docker stats --format 'table {{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}'

# Espacio que ocupa Docker en disco.
disk:
	docker system df

# Regenera la coleccion de Insomnia desde el OpenAPI de la API viva. El
# archivo se versiona, asi que sin esto se queda viejo solo: la coleccion
# anterior estaba exportada de 2025-01-21 y le faltan 27 de las 52 rutas.
insomnia:
	python3 scripts/generar_insomnia.py

# Falla si el archivo no corresponde a la API actual. Para CI, o para cuando
# anades una ruta y te quieres acordar de que hay que regenerar.
insomnia-check:
	python3 scripts/generar_insomnia.py --check

# `.env.example` es la plantilla COMPLETA. `env-check` solo lee: no borra ni
# sobrescribe .env ni .env.local. `env-init` crea archivos ausentes con open("x"):
# si ya existen, los deja intactos. Es la forma de estandarizar sin perder
# configuracion local ni secretos.
env-check:
	python3 scripts/verificar_env.py

env-init:
	python3 scripts/verificar_env.py --init

# Todas las defensas por mutacion. El orquestador descubre los scripts por
# nombre: anadir uno nuevo no pide tocar esta receta ni el CI. Secuencial porque
# cada verificador escribe el archivo original, corre los tests y lo restaura.
verificar-defensas:
	python3 scripts/verificar_todas_las_mutaciones.py

# ===========================================================================
# Migraciones: SOLO para una base que YA EXISTE
# ===========================================================================
#
#   Instalacion nueva  ->  `make up`.       Las migraciones NO se necesitan.
#   Base ya existente   ->  `make migrar`.  Esta es la unica razon de existir.
#
# POR QUE LA LOGICA ESTA EN scripts/migrar.sh Y NO AQUI
# -----------------------------------------------------
# La primera version eran dos bloques de recipe y fallaba de una forma que es
# facil de no ver: imprimia el estado, no aplicaba nada y salia con codigo 0.
# Un `make` que dice "ok" y no hace nada es peor que uno que falla, porque el
# operador cree que migro. Las dos causas son de Make, no bugs:
#
#   1. Cada linea de un recipe es un shell DISTINTO. Un `if ... fi` y un
#      `for ... done` en lineas separadas son dos procesos que no comparten ni
#      las variables, y el `if` se comia el bucle entero.
#   2. El shell por defecto es `/bin/sh`, no bash: `read -p`, `case` con `;;`
#      y los acentos en los patrones se portan mal.
#
# En un script hay un shell, el quoting es normal y el exit code es el del
# script. Ademas se corre sin `make`, que es lo que necesita alguien que no
# conoce el Makefile.
#
# POR QUE HACE FALTA LA TABLA `schema_migrations`
# ----------------------------------------------
# Antes no se podia saber si una base necesitaba migraciones. Se probo mirar el
# esquema y NO sirve: `init.sql` replica las 12 migraciones, asi que una base
# creada desde cero y una migrada son IDENTICAS. Se intento usar
# `cierres_periodo` como discriminante (es la 0007) y dio "esta base es vieja"
# sobre una base recien creada, porque `init.sql` tambien la crea.
#
# Un esquema completo no dice de que parte del camino viene la base. Por eso
# existe el registro: es lo mismo que hace Alembic con su tabla de version, que
# es justo la razon por la que este proyecto no necesita Alembic todavia.
#
# POR QUE NO HAY ALEMBIC
# -----------------------
# El README lo lista como proximo paso y no esta. Con 12 migraciones escritas a
# mano y una base que se crea desde cero, un bucle sobre los archivos en orden
# hace lo mismo sin una dependencia mas. Alembic tiene sentido cuando las
# migraciones se GENERAN de los modelos; aqui son el unico sitio donde el DDL
# esta escrito, y autogenerarlas seria justo lo que este repo no quiere.
#
# LA RUTA DENTRO DEL CONTENEDOR es `/docker-entrypoint-initdb.d/migrations/`,
# que es donde el compose monta `./db`. NO es `/db/`: el unico montaje es el del
# init, y usar la ruta equivocada da "No such file or directory" y parece que
# las migraciones no existen.

# Que migraciones faltan en esta base. NO aplica nada.
#
# Este es el comando de la duda "¿esto lo necesito?": responde mirando el
# registro, no suponiendo, y separa tres casos que antes se confundian — base al
# dia, base con pendientes, y base SIN registro (creada antes de que la tabla
# existiera), donde no se puede saber y hay que decirlo en vez de adivinar.
migrar-estado:
	@bash scripts/migrar.sh --estado

# Aplica las que faltan, en orden, dentro del contenedor.
#
#   make migrar              -> pregunta
#   make migrar MIGRAR_SI=1  -> no pregunta (script y CI)
#
# `IF NOT EXISTS` y `DROP CONSTRAINT IF EXISTS` hacen que reaplicar una
# migracion no rompa nada. No hay transaccion global: cada archivo va entero o
# no va, y por eso el registro se escribe SOLO despues de que `psql` salio con
# 0. Registrar antes seria marcar como al dia una base a la que no le corrio
# el DDL.
migrar:
	@bash scripts/migrar.sh $(if $(MIGRAR_SI),--si,)

# Borra contenedores, red y volumenes (INCLUYE la base de datos y los modelos).
clean:
	docker compose $(COMPOSE_FILES) --env-file .env --env-file .env.local down -v

# Borra solo imagenes huerfanas y cache de build. Conserva volumenes y datos.
# No toca imagenes de infraestructura de Docker Desktop (kindest/node, envoy).
prune:
	docker image prune -f
	docker builder prune -f
