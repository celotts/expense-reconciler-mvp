# Expense Reconciler MVP

## Visión del Producto

**La evidencia de que el cierre mensual del cliente está bien.**

### Para quién: el contador, no el comercio

Este proyecto cambió de comprador a propósito, y la razón está medida.

La versión anterior de este README vendía un **automatizador de facturas para pequeños comercios y freelancers**. Eso fue un error de segmentación, no de tecnología: el cliente objetivo del comercio pequeño documenta con **fotos de tickets arrugados**, y la exactitud medida del OCR sobre fotos es **33.3%** (`docs/known-issues.md` §21). Para una taquería, leer `31.50` donde el papel dice `51.50` no es imprecisión: es un número falso en su contabilidad.

El contador vive el problema al revés. Sus comprobantes llegan como **PDF de proveedor o CFDI**, que es donde el pipeline funciona, y su problema no es leer el papel — es **defender el resultado**.

> Un contador nunca es cuestionado por no haber leído un comprobante. Es cuestionado porque un cliente le
> preguntó *"¿cómo sabe usted que este gasto es real?"* y no tenía nada más que su palabra.

**Ese es el problema que este producto resuelve.** El insumo ya lo produce cualquiera. Lo que falta
es la evidencia.

### Qué es el producto

Una cadena de custodia para el cierre mensual, corriendo **privada y local**:

```
archivo → hash → lectura → confianza → muestra del 5% → veredicto firmado → informe
```

- Los comprobantes se leen y se concilian contra el extracto bancario.
- Cada lectura automática entra a una **muestra determinista del 5%**, decidida por hash de contenido.
- Quien revisa esa muestra **queda registrado** (`spot_checked_by` sale del token, nunca de un campo del cuerpo).
- El documento original **no se altera nunca**: es append-only por trigger de Postgres. Subir una versión nueva no borra la anterior; exige actor y motivo.
- El estado de conciliación es de tres valores y `DISCREPANCY` **no cuenta como conciliado**, a propósito.

### Lo que este producto NO hace

Es la parte del mensaje que más cuesta escribir y la que más lo distingue. Un competidor con una
API de visión no puede replicarla sin reconstruirla, porque no es código: es postura.

| El producto SÍ dice | El producto NO dice |
|---|---|
| "El 5% de las lecturas automáticas se verificó a mano" | "Leemos el 96% de los comprobantes" |
| "El intervalo de esta vía es [0.74, 0.99]" | "La exactitud es 96%" |
| "No hay evidencia suficiente para afirmarlo" | "La exactitud es 0%" |
| "Estos N pendientes requieren tu criterio" | — |
| "El tipo de cambio no está disponible" | "El tipo de cambio es 1.0000" |

El veredicto se toma sobre el **intervalo de Wilson entero**, nunca sobre el punto medio, y el
veredicto global es **el peor de los orígenes**, nunca el promedio. Los tres orígenes se reportan
aunque estén vacíos, para que un vacío no se lea como un acierto.

**Una foto de ticket no auto-aprueba jamás.** El OCR cambia cifras sin avisar —midido: `51.50`
leído como `31.50` con 93 de confianza del motor— y la defensa vigente no es un filtro sobre la
cifra: es que la cifra no se afirma. Entra a la cola y una persona la confirma contra el papel.

### Lo que todavía no existe

- **La Fase 3 (Despacho / Clientes / scoping por usuario)** sigue sin empezar, y
  es a propósito: se espera a que un contador real diga que usaría esto.
- **No hay multi-tenancy.** El modelo de uso es una máquina y un contador, por diseño
  (`docs/contrato-producto.md` §12).
- **El OCR no extrae líneas**, así que el inventario por foto no tiene entrada
  (`docs/known-issues.md` §0.c). El PDF de proveedor sí.
- **No hay empaquetado de escritorio.** Corre en Docker con un presupuesto de 7.7 GB.
  Un contador no instala Docker, y es el bloqueo de adopción número uno — **no está
  empezado**.

### Cómo se monetiza — y por qué eso no está decidido

**Esta es la parte menos certaine de todo el README, y es a propósito.**

El modelo es **alto coste por cliente, pocos clientes, alto valor**: modelo dedicado en local,
muestreo del 5%, firma humana. El SaaS de volumen obligaría a bajar el modelo y el muestreo, es
decir, a destruir el producto (§12).

**Lo que NO está validado es si el contador mexicano paga por esto.** Está escrito como riesgo
número uno en `docs/contrato-producto.md` §14, y ningún código lo arregla.

La hipótesis a probar: **licencia única + suscripción anual**, para contadores que llevan varios
clientes. **Se valida enseñándole el informe a cinco contadores y preguntándoles si se lo
entregarían a un cliente** — antes de construir la Fase 3, que es la más cara y la más fácil de
posponer. Ninguna cantidad de trabajo sustituye esa respuesta.

---

## Stack Tecnológico

- **API**: FastAPI (Python 3.11+)
- **Base de datos**: PostgreSQL 16 + pgvector
- **ORM**: SQLAlchemy 2.0 (async/asyncpg)
- **Validación**: Pydantic v2
- **Procesamiento**: pandas (CSV), pdfplumber (PDF), openpyxl (Excel)
- **Contenedores**: Docker Compose
- **Tests**: pytest + pytest-asyncio + httpx

---

## Estructura del Proyecto

```
expense-reconciler-mvp/
├── app/
│   ├── main.py                 # FastAPI app + routers
│   ├── core/
│   │   ├── config.py           # Settings (pydantic-settings)
│   │   ├── database.py         # Async engine + session
│   │   ├── security.py         # JWT HS256 + scrypt (stdlib only)
│   │   ├── rate_limit.py       # Login: 5 intentos/60s por (cuenta, IP)
│   │   ├── deps.py             # get_current_user (re-consulta BD)
│   │   ├── subida.py           # Límite subida: ticket 10MB / CSV 25MB
│   │   └── texto.py            # Defensa fórmula XLSX/CSV (forzar texto)
│   ├── models/                 # SQLAlchemy ORM models
│   │   ├── company.py
│   │   ├── ticket.py
│   │   ├── bank_transaction.py
│   │   ├── reconciliation.py
│   │   ├── accounting_mapping.py
│   │   └── user.py
│   ├── schemas/                # Pydantic v2 schemas
│   ├── services/               # Business logic
│   │   ├── parser_service.py   # CSV/PDF parsing (allowlist encoding)
│   │   ├── reconciliation_service.py  # Matching greedy + criterio
│   │   ├── export_service.py   # Excel/CONTPAQI (forzar_texto)
│   │   ├── accuracy_service.py # Exactitud 96% Wilson + muestreo
│   │   └── capture.py          # Pipeline extract → confidence → gate
│   └── api/                    # REST endpoints
│       ├── auth.py             # POST /login, GET /me
│       ├── companies.py
│       ├── tickets.py
│       ├── bank_transactions.py
│       ├── reconciliations.py
│       └── dashboard.py        # GET /dashboard (landing page)
├── db/
│   └── init.sql                # Schema + indexes (incl. users, lower(email))
├── tests/
│   ├── unit/                   # 453 tests
│   └── integration/            # 202 tests
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
├── pytest.ini
├── AGENTS.md                   # Contexto operativo para agentes (se carga solo)
├── memory.md                   # Project memory
├── skill.md                    # Reusable patterns
└── README.md                   # This file
```

---

## Quick Start

### Con Docker (Recomendado)
```bash
make up
```

`make up` reconstruye las imágenes antes de levantar. Sin ese paso, `docker compose up` reutiliza la
imagen anterior aunque `requirements.txt` haya cambiado, y la API arranca con imports rotos.

Otros objetivos: `make logs`, `make ps`, `make stats` (RAM/CPU vs cuota), `make disk`,
`make prune` (limpia imágenes/cache sin tocar datos), `make down`, `make clean` (⚠️ borra volúmenes).

La API estará en: `http://localhost:8000`
- Swagger UI: `http://localhost:8000/docs`
- Health: `http://localhost:8000/health`
- Frontend: `http://localhost:3000`

### Recursos en una laptop

El presupuesto está pensado para la VM de Docker de 7.7 GB (host de 18 GB / 11 CPUs).
Cada servicio tiene `mem_limit` y `cpus` en `docker-compose.yml`: si uno se pasa, Docker lo mata
en vez de dejar que la máquina entre en swap.

| Servicio | Cuota RAM | CPUs | En reposo |
|---|---|---|---|
| `expense-api` | 1.75 GB | 4 | ~430 MB |
| `ollama` | 4 GB | 4 | ~2.4 GB con ambos modelos cargados |
| `postgres-reconciler` | 768 MB | 1 | ~25 MB |
| `expense-front` | 256 MB | 0.5 | ~7 MB |

**Torch es CPU-only a propósito.** El `Dockerfile` lo instala desde
`https://download.pytorch.org/whl/cpu` *antes* que el resto de dependencias. Sin eso, pip baja
~4.1 GB de paquetes `nvidia-*` y `triton` que son inservibles en linux/arm64 y que nunca se usan:
`app/services/ai_client.py` ya resuelve el device con `torch.cuda.is_available()`. La imagen de la
API queda en **1.86 GB** en vez de 6.76 GB.

**Modelos de Ollama** (ligeros a propósito, y por qué):

| Modelo | Tamaño | Rol |
|---|---|---|
| `qwen2.5:3b` | 1.9 GB | Texto: extracción de datos de facturas |
| `moondream` | 1.7 GB | Visión: lectura de tickets |

Los dos suman 3.6 GB y caben juntos en la cuota de 4 GB. Si cambias alguno por uno más grande,
ajusta `mem_limit` de `ollama` y el de `expense-api` en `docker-compose.yml` para que el total
siga cabiendo en la VM.

> Si configuras un modelo en `.env` que no esté descargado, Ollama devuelve 404 y el pipeline
> degrada en silencio a "guarda lo parcial" — ves tickets guardados con importes en `0.00` y sin
> error visible. Después de cambiar un modelo: `make up` y verifica con
> `docker compose exec ollama ollama list`.

### Archivos de entorno

Hay **tres** archivos y solo uno se versiona. La configuración se comparte; los secretos no.
`.env.example` es la plantilla **completa**: nombra las 57 variables que consume el proyecto,
incluidos los secretos como comentario sin valor. `.env` y `.env.local` no tienen que copiarla
entera: llevan solo lo que esta máquina necesita.

| Archivo | Versionado | Qué lleva | Quién lo lee |
|---|---|---|---|
| `.env.example` | **sí** | plantilla completa, sin valores de secreto | `make env-check` y tú |
| `.env` | no | solo configuración local: IA, rutas, OCR, CORS, `email` | `docker compose --env-file .env ...` y `app/core/config.py` |
| `.env.local` | no, `chmod 600` | exactamente `SECRET_KEY` y `POSTGRES_PASSWORD` | los mismos dos, y **gana** sobre `.env` |

```bash
make env-check   # solo lee: faltantes, duplicados, secretos mal puestos. No modifica nada.
make env-init    # crea .env y .env.local SOLO si no existen; nunca sobrescribe.
```

`env-init` usa `open("x")`: si tus archivos ya existen, los deja intactos y dice
`ya existe; no tocado`. Si quieres generar la clave a mano:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

**`env_file:` no interpola `${...}`**: Compose solo lo hace desde `--env-file`. Por eso todas
las recetas que abren el proyecto pasan los dos archivos, incluido el segundo paso de
`make up` (el que espera con `--wait`). Pero `env_file:` **sí** inyecta variables dentro del
contenedor: quitar `.env.local` de ahí deja a la API sin `SECRET_KEY` y cada `--reload` cierra
las sesiones. Los dos mecanismos son distintos y los dos hacen falta. Las variables exportadas
en el shell ganan sobre ambos archivos. `make` ya hace `unexport SECRET_KEY
POSTGRES_PASSWORD password_inicial`, así que esas tres no pueden venir del shell: si llamas a
`docker compose` directamente, haz `unset` primero o verás una clave distinta de la del archivo.

`docker-compose.yml` es el único sitio donde se arma una URL con contraseña:
`${POSTGRES_PASSWORD:?...}`. Ese `:?` es el chequeo de arranque: si falta `.env.local`,
Compose falla antes de crear contenedores con un mensaje que nombra la variable. La misma
contraseña se inyecta a la API como `password_inicial` —un alias en el contenedor para el
usuario inicial de `app/main.py`—, no una segunda línea escrita en disco.

> **`SECRET_KEY` no tiene valor por defecto.** Sin ella, `config.py` genera una clave efímera y
> avisa: molesto (con `--reload`, cada cambio en un `.py` cierra las sesiones) pero no roto.
> Genera una real con el comando de arriba y ponla en `.env.local`. Con ella se pueden firmar
> tokens válidos sin pasar por el login, así que si crees que salió del equipo, **rotarla** es
> lo único que sirve.

> **`DATABASE_URL` va sin contraseña, aunque `POSTGRES_PASSWORD` esté en `.env.local`.**
> Dentro de Docker la sobrescribe `docker-compose.yml` en su `environment:` con la que arma
> desde `${POSTGRES_PASSWORD}`, así que la del archivo no se usa para el contenedor. Esa línea
> es el **único** lugar del proyecto donde existe una URL con contraseña; duplicarla sería el
> mismo secreto en dos sitios. Fuera de Docker sí se usa la del archivo: ahí apunta a una base
> que exista de verdad y rellenas la contraseña tú (o exportas `DATABASE_URL` antes de
> levantar `uvicorn`).

> **`CORS_ORIGINS` no admite `"*"`.** La app se sirve con `allow_credentials=True`, y esa
> combinación hace que cualquier sitio web pueda leer la API con la sesión del navegador de
> quien la tiene abierta. El arranque falla si aparece un comodín, en vez de dejarlo pasar.

### Escaner de carpeta (OCR local, sin APIs de pago)

El escáner lee los comprobantes de una carpeta local y los extrae **sin llamar a
ninguna API de pago**. Las fotos pasan por Tesseract antes de por el modelo, y las
que Tesseract lee bien no cuestan nada.

La ruta se configura por variable de entorno y **no** se pide por API: no hay endpoint
ni parámetro que acepte una carpeta, a propósito, porque eso sería lectura arbitraria
del disco del servidor.

```env
TICKETS_INPUT_DIR=/Users/carloslott/Documents/Tickets/Tickets_app
OCR_ENABLED=true
```

La carpeta se crea sola si no existe. En Docker el host la monta en solo lectura y
`TICKETS_HOST_DIR` dice cuál es:

```yaml
volumes:
  - ${TICKETS_HOST_DIR}:/tickets:ro
```

Dentro del contenedor la ruta es siempre `/tickets`: la del host no existe ahí, y sin el
override `docker-compose.yml` crearía `/Users/carloslott/...` como root dentro del contenedor.

> **El puerto publicado de Ollama es 11435, no 11434.** En esta máquina hay un Ollama nativo en
> `127.0.0.1:11434` y publicar el mismo puerto en loopback no arranca. La app habla con Ollama
> por la red interna (`OLLAMA_BASE_URL=http://ollama:11434`); ese mapeo es solo para mirar el
> contenedor desde la máquina.

#### Qué sale de leer una foto, medido en las tres de esta máquina

Las tres JPEG de `Tickets/Tickets_app` se leen, pero ninguna auto-aprueba. Lo que decide el gate es
el mismo en las tres: a un comprobante leído por OCR le falta RFC **y** subtotal **y** fecha, y
sin las tres no se afirma que la lectura sea buena.

| Archivo | Origen | Qué se leyó bien | Qué falta |
|---|---|---|---|
| `IMG_4220.jpeg` | OCR | proveedor, total 97.56, **fecha 28/09/26** | RFC y subtotal → `REQUIERE_REVISION` |
| `1C2C52A2…jpeg` | OCR | proveedor | fecha (el OCR la perdió) → `PENDIENTE` |
| `IMG_4222.jpeg` | modelo | nada útil | foto arrugada y a contraluz; 90 s de moondream para un total en 0 |

> **El OCR cambia cifras sin avisar.** En la foto de Oxxo el papel dice `51.50` y Tesseract leyó
> `31.50` con **confianza 93**: un importe que pasa todos los checks del gate y es un error
> financiero. Medido sobre las tres fotos con `scripts/medir_precision_ocr.py`: **33.3% del
> total**, contra el 98.5% que se necesita. No es un problema de resolución ni de preprocesado
> —cuatro caminos se probaron y se descartaron con medición en `docs/known-issues.md` §21—, sino
> que **un lector único no es estable en cifras**. Hoy nada se afirma de las fotos: la regla
> del gate manda todo a la cola y una persona confirma el importe. Lo que falta es poder
> **medirlo**: por eso existe el script de medición.

El `Dockerfile` instala el binario de Tesseract con el paquete de español y falla el
build si falta. Para correrlo fuera de Docker en macOS:

```bash
brew install tesseract tesseract-lang
```

Verifica antes de escanear:

```bash
curl localhost:8000/api/v1/scan/ocr     # ¿qué motores funcionan y por qué no los otros?
curl localhost:8000/api/v1/scan/config  # ¿de qué carpeta va a leer?
```

| Método | Ruta | Qué hace |
|---|---|---|
| `POST` | `/api/v1/scan/` | Escanea. `company_id` es opcional: sin él inventaría y **no** crea tickets |
| `GET` | `/api/v1/scan/stats` | Conteos por estado, por motor de lectura y antigüedad |
| `GET` | `/api/v1/scan/files` | El registro de archivos, filtrable y paginado |
| `GET` | `/api/v1/scan/files/{id}` | Un archivo con todo su historial de cambios |
| `POST` | `/api/v1/scan/files/{id}/reprocess` | Relee un archivo; el único camino que pisa correcciones humanas |
| `GET` | `/api/v1/scan/config` | La configuración efectiva (carpeta, topes) |
| `GET` | `/api/v1/scan/ocr` | Qué motores de OCR funcionan y por qué no los otros |

Tres cosas que conviene saber antes de usarlo:

- **Escanear dos veces no crea dos tickets.** El registro por archivo (`scan_files`)
  compara el SHA-256 y salta lo que no cambió. Es lo que evita gastar OCR en los
  mismos 400 comprobantes en cada corrida.
- **Un ticket corregido a mano no se sobreescribe.** Aunque el archivo cambie, ni con
  `reprocesar=true`. Perder trabajo humano en silencio es peor que no reprocesar; el
  único camino que lo hace es `/reprocess`, que es explícito.
- **Un ticket leído por OCR se auto-aprueba solo con la evidencia completa** (RFC,
  subtotal y fecha) y si `subtotal + IVA == total` cuadra. Es más conservador que un
  PDF con texto, y a propósito: el OCR cambia caracteres sin avisar.

---

## Flujo de Trabajo Principal

### 1. Crear Empresa
```bash
POST /api/v1/companies/
{"name": "Mi Taquería", "tax_id": "MTA123456789"}
```

Una empresa tiene `estado`: `activo`, `inactivo` o `eliminado`.
`POST /companies/{id}/desactivar` la **anula** (en pantalla `inactivo` se llama
*Anulada*): admite una nota opcional con el motivo, se puede revertir con
`/activar` y permite **consultar** sus datos, pero no digitalizar, aprobar,
conciliar, cerrar ni exportar (403 `SIN_EMPRESA_ANULADA`). El formulario de
digitalización muestra el motivo declarado para que se entienda por qué no se
puede usar esa empresa. `/eliminar` (y `DELETE /companies/{id}`) es un borrado
lógico que solo se permite si la empresa está vacía: **ninguna ruta borra la
evidencia**. El botón dice *Anular* o *Eliminar* según lo que decida el servidor,
no según un conteo en el navegador. Sin empresa activa para procesar, el front
muestra un aviso y permite seguir listando, creando o activando empresas para
salir de ese estado.

### 2. Registrar Tickets (manual o extracción automática)
```bash
# Manual
POST /api/v1/tickets/
{"company_id": "...", "provider_name": "PROVEEDOR", "total_amount": "150.00", "expense_date": "2025-01-15"}

# Extraer de PDF/imagen + crear
POST /api/v1/tickets/extract-and-create
multipart: file=@ticket.pdf, file_type=pdf, company_id=...
```

### 3. Importar Movimientos Bancarios (CSV)
```bash
POST /api/v1/bank-transactions/import-csv-and-create
multipart: file=@banco.csv, company_id=..., date_column=fecha, amount_column=importe, description_column=concepto
```

### 4. Ejecutar Conciliación Automática
```bash
POST /api/v1/reconciliations/run
{"company_id": "...", "amount_tolerance": "0.01", "date_tolerance_days": 3}
```

**Estados de match:**
- **PERFECT**: Monto exacto + fecha dentro de tolerancia
- **MANUAL**: Monto OK pero fecha fuera (o viceversa) - requiere revisión
- **DISCREPANCY**: Diferencia de monto > tolerancia

### 5. Exportar para Contabilidad
```bash
# Excel estándar
GET /api/v1/reconciliations/export/excel?company_id=...

# CONTPAQI (México)
GET /api/v1/reconciliations/export/contpaqi?company_id=...

# Personalizado
GET /api/v1/reconciliations/export/generic?company_id=...&columns=Fecha,Proveedor,Total,Estatus%20Conciliacion
```

---

## API Endpoints Summary

| Módulo | Prefijo | Endpoints |
|--------|---------|-----------|
| **Auth** | `/api/v1/auth` | `POST /login`, `GET /me` |
| **Dashboard** | `/api/v1/dashboard` | `GET /` — **Landing page**: KPIs por período (hoy, mes actual/anterior, año actual/anterior), cola de revisión, exactitud SLO 96% |
| **Companies** | `/api/v1/companies` | CRUD completo |
| **Tickets** | `/api/v1/tickets` | CRUD + `/extract` + `/extract-and-create` + `/review-queue` + `/spot-check` + `/accuracy` |
| **Bank Transactions** | `/api/v1/bank-transactions` | CRUD + `/import-csv` + `/import-csv-and-create` |
| **Reconciliations** | `/api/v1/reconciliations` | `/run`, CRUD, `/export/*`, `/mappings` |
| **Reports** | `/api/v1/reports` | `/cierre-mensual` (JSON) · `/cierre-mensual.pdf` |
| **Scan** | `/api/v1/scan` | `POST /` (carpeta del servidor) · `GET /config` · `/ocr` · `/ia` · `/runs` · `/files/{id}` |
| **Expenses** | `/api/v1/expenses` | `POST /upload-batch` (archivos) · `POST /digitalizar-directorio` (ruta permitida) |

### Probar la lectura de una carpeta mezclada

En la pantalla **Escanear** hay una sola acción, *Digitalizar desde esta máquina*:
acepta varios archivos PDF, imagen o XML a la vez, o una ruta del servidor. Los
archivos con extensión no permitida se nombran uno por uno en el panel, no se
mezclan con los tickets. La ruta solo puede estar dentro de las que devuelve
`GET /api/v1/scan/config`; los bytes deciden el lector, no la extensión.

```bash
# Set de ideal / borde / fallido, generado por script (no a mano)
docker compose exec expense-api python scripts/generar_set_pruebas_digitalizacion.py
docker compose exec expense-api python scripts/inspeccionar_set_pruebas.py --con-ocr
# Especificación y resultados medidos:
cat test-files/set-digitalizacion/README.md

# Front: la puerta que sirve es esta, no `npm run verify`
cd front && npm run build && npm run verify:lote
```

Para subir el set por HTTP, usar `POST /api/v1/expenses/digitalizar-directorio` con
`company_id` y `carpeta=/app/test-files/set-digitalizacion` (dentro del contenedor),
o el archivo `expense-reconciler-insomnia.json`, que ya trae los dos endpoints con
autenticación y el campo `files` como archivo.

### 6. Cerrar el mes y entregar el informe

Este es el entregable. Es la Fase 1 de `docs/contrato-producto.md` §5, y el eslabón
que cierra la cadena de custodia.

```bash
# El JSON es el preview: se revisa ANTES de firmar nada
GET /api/v1/reports/cierre-mensual?company_id=...&periodo=2026-01

# El PDF es lo que se lleva. El nombre sale con el RFC y el periodo.
GET /api/v1/reports/cierre-mensual.pdf?company_id=...&periodo=2026-01
```

| Cómo se comporta | Por qué |
|---|---|
| El JSON y el PDF salen del **mismo objeto** | Si no, el contador ve dos números distintos en la misma pantalla |
| El PDF es **byte-idéntico** para el mismo periodo y la misma base | Un documento cuyos bytes cambian no sirve como evidencia |
| El firmante sale del **token**, nunca del body | Un informe firmado por quien no lo revisó es peor que ningún informe |
| Sin evidencia de exactitud dice `SIN_EVIDENCIA` y avisa **en la primera página** | Un `0%` afirmaría que el sistema falló en todo el mes, que es otra cosa |
| El periodo **no se declara cerrado** si hay tickets sin categoría, sin conciliar o con discrepancias | Es la regla R3 del contrato |
| Si el periodo ya está cerrado y aparecen pendientes, dice `CERRADO_CON_PENDIENTES` | Alguien escribió en un periodo ya cerrado, y eso hay que verlo |

> **Lo que el informe todavía NO hace:** cerrar el periodo. `cierres_periodo` registra
> qué periodo se cerró, quién lo marcó (`user_id` desde el token), qué había
> pendiente en ese momento y la huella del informe que vio — pero **el endpoint que
> marca el cierre no existe**. El informe *dice* si el periodo puede cerrarse
> (`puede_cerrarse`, `estado_periodo`); cerrarlo es una decisión y sigue siendo de
> una persona. Es el paso siguiente de la Fase 4 del contrato.

---

## Dashboard (Página Principal)

El endpoint `GET /api/v1/dashboard` es la **vista de aterrizaje** del frontend. Devuelve un resumen ejecutivo por períodos:

### Períodos calculados
| Período | Qué mide |
|---------|----------|
| `hoy` | Tickets creados hoy, monto, pendientes, movimientos bancarios, conciliaciones |
| `mes_actual` | Actividad del mes en curso |
| `mes_anterior` | Comparativa mes anterior (tendencia) |
| `ano_actual` | Visión anual |
| `ano_anterior` | Comparativa año anterior |
| `totales_acumulados` | Desde el inicio (epoch) |

### Métricas por período
```json
{
  "tickets_total": 42,
  "tickets_pendientes": 7,
  "tickets_aprobados": 30,
  "tickets_rechazados": 2,
  "tickets_auto_aprobados": 3,
  "monto_total": "125000.00",
  "monto_pendiente": "18500.00",
  "bank_transactions": 58,
  "reconciliations_perfect": 22,
  "reconciliations_manual": 8,
  "reconciliations_discrepancy": 3
}
```

### Cola de revisión (tiempo real)
```json
{ "PENDIENTE": 7, "RECHAZADO": 2 }
```

### Exactitud (SLO 96%) — solo si hay `company_id`
```json
{
  "objetivo": 0.96,
  "veredicto_global": "CUMPLE|NO_CUMPLE|INCONCLUYENTE|SIN_EVIDENCIA",
  "explicacion": "La evidencia alcanza para afirmar que el automatismo está por encima de 96% en cada vía de lectura.",
  "por_origen": [
    { "origen": "llm", "aciertos": 18, "incorrectos": 1, "pendientes": 3, "exactitud": 0.947, "intervalo_inferior": 0.74, "intervalo_superior": 0.99, "veredicto": "INCONCLUYENTE", "motivo_faltante": "Faltan 7 revisiones...", "campo_mas_fallido": "expense_date" }
  ]
}
```

### Frontend (React + Vite + Tailwind)
- **Página por defecto**: Dashboard (selector de empresa global/filtrado)
- Navegación lateral: Dashboard → Empresas → Tickets → Cola revisión → Muestreo → Banco → Conciliación
- Acciones rápidas: Nuevo ticket, Subir extracto, Conciliar, Revisar cola
- Build: `cd front && npm run build` (TypeScript + Vite)

### Tests de seguridad (nuevos)
- **Inyección fórmula** XLSX/CSV: `tests/integration/test_export_injection.py` (10 tests, mutación verificada)
- **DoS subida** archivos: `tests/unit/test_subida.py` (12 tests, 413 Payload Too Large)
- **Abuso codecs** (utf-7, zlib): `tests/unit/test_csv_security.py` (19 tests, allowlist + no reflection)
- **Forjar veredicto** (rompe SLO): `tests/integration/test_veredicto_forjado.py` (6 tests, extra='ignore' + orden gate)

---

## Tests

```bash
# Todos (1818 recolectados; 1815 passed, 3 skipped con git instalado)
python3 -m pytest tests/ -q

# Unitarios
python3 -m pytest tests/unit/ -q

# Integración
python3 -m pytest tests/integration/ -q

# Solo seguridad (inyección fórmula, DoS subida, codecs, forjar veredicto)
python3 -m pytest tests/unit/test_subida.py tests/unit/test_csv_security.py tests/integration/test_export_injection.py tests/integration/test_veredicto_forjado.py -v

# El comprobante original (guardar, servir, y el content-type del cliente)
python3 -m pytest tests/integration/test_documentos.py tests/integration/test_documento_api.py -v

# El informe de cierre (105 tests: los 10 criterios del contrato + las 7 reglas)
python3 -m pytest tests/unit/test_reporte_cierre.py tests/integration/test_reporte_cierre.py -v
```

### Verificación por mutación (cada defensa tiene test que muere si se quita)
```bash
python3 scripts/verify_capture_mutations.py    # 26 mutaciones, la ruta de captura
python3 scripts/verify_export_mutations.py    # inyección de fórmulas
python3 scripts/verify_auth_mutations.py      # auth y forja de veredictos
python3 scripts/verify_reporte_mutations.py   # 15 mutaciones, el informe de cierre
```

> `test_reporte_cierre.py` existe **dos veces**, en `unit/` y en `integration/`: es lo
> que fija `docs/contrato-producto.md` §5.3. Por eso `pytest.ini` lleva
> `--import-mode=importlib`; con el modo de python por defecto los dos módulos
> homónimos abortan el collection entero. No quites esa opción sin renombrar primero.

### Verificación contra Postgres real
SQLite no es Postgres en tres cosas que importan: ignora las llaves foráneas
por omisión (un `ON DELETE CASCADE` no se ejecuta), acepta un `BYTEA` de 12 MB
sin quejarse (el TOAST de Postgres sí), e ignora los índices `postgresql_where`
del modelo. Un test en verde sobre SQLite no dice nada sobre esas tres.

```bash
python3 scripts/verify_postgres_capture.py     # idempotencia por empresa, tope de raw_text
python3 scripts/verify_postgres_documentos.py  # bytes intactos, CASCADE, UNIQUE
```

---

## Documentación Técnica

- **agent.md**: Definición del rol/agent
- **memory.md**: Decisiones técnicas, estructura, próximos pasos
- **skill.md**: Patrones reutilizables (10 patrones con código)

---

## Próximos Pasos

1. **Alembic** para migraciones de BD
2. ✅ **Auth/JWT** (HS256 + scrypt, sin deps nuevas, rate limit)
3. ✅ **Comprobante original guardado** (0006) — sin esto el muestreo de
   exactitud se hacía a ciegas: se contrastaba la transcripción del modelo
   contra sí misma
4. **OCR real** (AWS Textract, Azure Form Recognizer)
5. ✅ **Frontend** (React + Vite + Tailwind, hash router pendiente, Dashboard landing)
6. **Empaquetado** como app de escritorio (PyInstaller/Tauri)

### Lo que sigue faltando en la captura

Lo que está pendiente y **no** está resuelto por lo de arriba (el detalle medido
vive en `docs/known-issues.md`):

- **PDF cifrado con contraseña**: cae a visión y sale como "ilegible", sin decir
  que el problema es la contraseña.
- **La foto sigue siendo el techo.** Sobre 7 fotos rotuladas el total acierta
  71.4%, la fecha 33.3% y el proveedor/RFC 0%. El OCR no es determinista entre
  corridas: mide con `scripts/medir_precision_ocr.py`, no con `raw_text` guardado.
- **La fecha impresa en formato estadounidense es ambigua.** `10/01/26` puede ser
  10 de enero o 1 de octubre; dos lectores distintos la leyeron mal de forma
  distinta. Arreglar el regex no la desambigua: hace falta evidencia del papel.
- **`easyocr` no se puede usar con el límite de memoria actual.** Ya está en
  `requirements.txt` y la conversión a numpy está corregida, pero el segundo
  motor más la API no caben en `mem_limit`. Su confianza además no está
  normalizada a `[0, 1]`; no afecta al gate, solo a un campo informativo.
- **Campos del CFDI que se extraen y se tiran** (`invoice_number`,
  `invoice_series`, `currency`, `exchange_rate`, `payment_method`, `items`,
  `tax_breakdown`). El export de CONTPAQI ya **no inventa** un tipo de cambio:
  esas columnas salen vacías. Falta que el dato leído llegue al archivo.
- **La normalización de proveedor no existe.** `VendorNormalizer` se borró junto
  con el módulo muerto que lo llamaba; tres formas de escribir el mismo comercio
  siguen siendo tres proveedores en el dashboard. Si se decide agruparlos, hay
  que hacerlo en la ruta viva con su test, no resucitar código muerto.

Ya resueltos y que antes figuraban aquí: HEIC (decodificado por bytes, con aviso
honesto cuando no se puede), carga por lote y directorio
(`/expenses/upload-batch` y `/expenses/digitalizar-directorio`) y el tipo de
cambio inventado en CONTPAQI.
