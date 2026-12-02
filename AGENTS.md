# AGENTS.md — Contexto operativo para agentes

Este archivo se carga automáticamente. Es la fuente de verdad sobre **cómo está el proyecto hoy**.
Si algo aquí contradice al código, el código gana: avisa y actualiza este archivo.

Documentos hermanos: `README.md` es para humanos, `docs/known-issues.md` es el backlog de
defectos verificados, `docs/captura.md` explica la ruta de lectura de comprobantes y
`docs/testing.md` cómo se verifica el código. `docs/buenas-practicas.md` recoge las
buenas prácticas operativas. `agent.md` se eliminó: su contenido vive aquí.

---

## Qué es

Expense Reconciler MVP. Herramienta **local y privada** para Freelancers y pequeños comercios
mexicanos: se suben comprobantes (PDF/foto), se extraen los datos, se concilian contra el
extracto bancario y se exporta a Excel/CONTPAQI.

No es una plataforma corporativa ni un producto de IA genérico. El valor está en
**que el automatismo no afirme más de lo que puede sostener** (ver *Gate de confianza*).

---

## Estado real (verificado contra el código)

| Capa | Ubicación |
|---|---|
| API | `app/api/` — 15 routers bajo `/api/v1` (incluidos `caja_chica.py` y `duplicados.py`), más `app/routers/expenses.py` (carga por lote y directorio) |
| Captura | `app/services/capture.py` → cascada de 5 escalones |
| OCR local | `app/services/ocr.py` → Tesseract, lazy |
| Escáner | `app/services/scan_service.py` → recorre `TICKETS_INPUT_DIR` |
| Veredicto | `app/services/confidence_gate.py` → checks + umbrales |
| Persistencia | `app/services/ticket_persistence.py` (la llama `app/api/tickets.py:_persist_extracted`) + `document_service.py` |
| IA | `app/services/ai_client.py` (Ollama / OpenAI / Azure / local) + `app/services/ia_asistida.py` (explicador de solo lectura) |
| Auth | `app/core/security.py` (scrypt N=2\*\*17 + JWT HS256 escritos a mano, **sin PyJWT**) |
| Esquema | `db/init.sql` + migraciones numeradas en `db/migrations/` |
| Inventario | `app/services/inventario_service.py` → compras, kardex y stock |
| Informe | `app/services/reporte_cierre.py` → cierre mensual (JSON + PDF) |
| Caja chica | `app/services/caja_chica_service.py` + `app/services/duplicados_service.py` → saldo atómico y huella fiscal |
| Front | `front/src/` — React 18 + Vite + TS + Tailwind, 13 archivos de página (los nuevos son `CajaChica.tsx` y `Mantenimiento.tsx`) |
| Tests | **2262**: **2261 passed, 1 skip** esperado en local (medido en el contenedor: **2250 passed, 1 skip, 11 fallos de entorno** — sin `git`, con las variables del shell y la `.env` con el reset encendido; los 11 pasan al corregir el entorno). Nuevas: 91 de CFDI, deducibilidad, SAT y copiloto. Comando local: `env -u SECRET_KEY -u POSTGRES_PASSWORD -u password_inicial TICKETS_SCAN_RESET_HABILITADO=false PYTHONPATH=. pytest tests/ -q` |

### Rutas que existen
Las rutas del front son hashes y las decide `renderPage` en `App.tsx`: `#/dashboard` ·
`#/companies` · `#/tickets` · `#/scan` · `#/review` · `#/spotcheck` · `#/bank` ·
`#/reconciliations` · `#/cierre` · `#/cajachica` · `#/auditoria` · `#/mantenimiento`, además
de la pantalla de acceso. Las páginas `categorias`, `expenses`, `inventario`, `usuarios`,
`reports`, `sistema` y `duplicados` que se listaban aquí ya no se montan en `App.tsx`: sus
datos se alcanzan desde otras pantallas o desde la API. Sin auth: solo `GET /health` y
`POST /api/v1/auth/login`. `/health` **consulta la base**
(ver *La app no levanta antes de que sus dependencias estén arriba*).

## Modo agente y uso de Ollama local (Mac M3 · 16 GB RAM)

- **Respuesta directa sin herramientas:** En saludos, preguntas de estado (`¿estás activo?`), dudas conceptuales o explicaciones donde no se pida leer/editar archivos ni ejecutar comandos, responde **directamente en texto normal** sin llamar a `shell`, `question` ni otras herramientas.
- **Actuar antes de preguntar:** Si el objetivo, el archivo o el módulo están claros, lee lo mínimo necesario, aplica el cambio acotado y verifica. Usa `question` solo cuando haya ambigüedad real o dos caminos incompatibles con impacto en contrato/esquema.
- **Un modelo pesado a la vez y contexto acotado:** En 16 GB de RAM unificada, evita tener varios modelos cargados en paralelo (`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_KEEP_ALIVE=5m`) y mantén un contexto controlado (`num_ctx` 8192–16384 según la tarea) para evitar *swap* y esperas largas.
- **Alcance quirúrgico por turno:** Trabaja por archivo, endpoint, esquema o componente a la vez. Evita pedir refactorizaciones masivas de todo el repo en un solo turno.
- **Verificación acotada antes de la suite completa:** Tras editar un área, corre primero el test puntual o el `scripts/verify_*_mutations.py` / `npm run build` correspondiente antes de lanzar `pytest tests/ -q` completo.
- **Sesión limpia al cambiar de tarea:** Abre sesión nueva en OpenCode al cambiar de módulo o cuando el historial acumule salidas largas para no saturar la ventana de contexto.


### Las dos puertas de digitalización (ambas autenticadas)

`POST /api/v1/expenses/upload-batch` (archivos del navegador) y
`POST /api/v1/expenses/digitalizar-directorio` (ruta del servidor) son adaptadores
sobre `procesar_archivo`: **no hay segundo lector**. Responden `ScanItemResponse` y
`DigitalizacionDirectorioResponse`, con los datos del papel **junto** al veredicto
del gate, no separados. `app/routers/expenses.py` era un router muerto con
`folder_path` del cliente y dos TODO; arreglado y documentado en
`docs/known-issues.md` §45.

- Dedup por SHA-256 (`<sha>.<ext>`) en las dos puertas, no por nombre de archivo.
- `SourceType.BULK` distingue la carga explícita del escaneo de carpeta.
- El periodo cerrado se valida **dentro** del pipeline, tras leer la fecha y antes de
  guardar; evento `OMITIDO` con `PERIODO_CERRADO: ...`. Quien firma el override sale
  del token (`usuario.email`).
- La ruta manual solo puede caer dentro de `TICKETS_INPUT_DIR` o
  `TICKETS_SCAN_RUTAS_PERMITIDAS` (separadas por `os.pathsep`); `resolve()` antes de
  `is_relative_to`, symlinks rechazados. `GET /scan/config` expone las raíces y las
  extensiones para que el front no copie la lista.
- `formatos` (bytes: `pdf`/`image`/`xml`) ≠ `origen` (quién leyó) ≠ `modelo_ia`.
  Lo rechazado vuelve en `archivos_no_permitidos` con **nombre**, extensión y motivo.
- Pantalla: `CargaPorLote` en `Scan.tsx`, una sola acción para archivos o directorio.
  Front: `npm run build` y `npm run verify:lote` (18 comprobaciones sobre el HTML).

**Sin empresa activa no se digitaliza, ni por curl.** El cerrojo vive en
`guardia_de_permisos` (`app/core/deps.py`) y cubre `POST /scan/`,
`POST /expenses/upload-batch`, `POST /expenses/digitalizar-directorio`,
`POST /scan/files/{id}/reprocess` y `POST /tickets/extract-and-create`. Mira la
**tabla** `companies`: una cuenta anterior a `0022` no tiene membresías y aun así
no puede leer papel si no existe ninguna empresa activa. Medido: antes `POST
/scan/` devolvía 200 con la carpeta vacía y sin crear tickets, que es peor que un
error —el operador cree que digitalizó y el comprobante queda sin dueño. `GET
/scan/config`, `/ocr`, `/ia` y `/stats` siguen contestando para poder decir qué
falta. `POST /tickets/extract` es vista previa sin escritura y no se bloquea.
Verificación: `tests/integration/test_digitalizacion_sin_empresa.py` (7) y
`scripts/verify_digitalizacion_sin_empresa_mutations.py` (3 mutaciones, 3 mueren).



### Dos máquinas de estado — no las confundas

El ticket pasa por **dos** máquinas de estado independientes. Los nombres se parecen
y no tienen nada que ver: una juzga **cómo se leyó el papel**, la otra **si cuadra con el banco**.

**1. `ExtractionStatus` — el veredicto de la captura** (`app/core/enums.py:11`)
`AUTO_APROBADO` · `REQUIERE_REVISION` · `PENDIENTE` · `APROBADO` · `RECHAZADO`
Lo decide el *confidence gate* leyendo el archivo. `AUTO_APROBADO` significa que el
automatismo se responsabiliza de la lectura y no hace falta revisarla a mano; por eso
esas lecturas entran al muestreo del 5%, que es lo que permite **medir** la exactitud
en vez de afirmarla.

**2. `MatchStatus` — el veredicto de la conciliación** (`app/core/enums.py:100`)
`PERFECT` · `MANUAL` · `DISCREPANCY`
Lo decide el *matching engine*, comparando contra el banco:
- `PERFECT` — monto dentro de tolerancia **y** fecha dentro de tolerancia
- `MANUAL` — uno de los dos cuadra, el otro no
- `DISCREPANCY` — hay movimiento en la fecha correcta pero con otro monto

Solo se exporta lo que está en `SETTLED_STATUSES` (`enums.py:94-97`) = `AUTO_APROBADO`,
`APROBADO`. Un ticket en `PENDIENTE` no se concilia ni se exporta.
`DISCREPANCY` no cuenta como conciliado, a propósito.

---

## Comandos

```bash
make up          # reconstruye, aplica migraciones pendientes y levanta (SIEMPRE usa este, no `docker compose up`)
make logs        # seguir logs
make stats       # RAM/CPU vs cuota por contenedor
make clean       # ⚠️ borra volúmenes (BD y modelos)
make prune       # limpia imágenes/cache, conserva datos

python3 -m pytest tests/ -q           # 2261 passed, 1 skip (ver nota de entorno en la tabla de arriba)
python3 -m pytest tests/unit -q
python3 -m pytest tests/integration -q

cd front && npm run build             # tsc + vite: la puerta que sí sirve
cd front && npm run verify:caja       # 16 comprobaciones sobre el HTML de CajaChica
cd front && npm run verify:menu       # orden del menú y roles por empresa
cd front && npm run verify:permisos   # HTML: viewer ve datos, no ve botones de firma
cd front && npm run verify:mantenimiento # HTML de Mantenimiento y orden de headers
cd front && npm run verify:categorias  # HTML: Editar ámbar y Dar de baja rojo, no `ghost`
cd front && npm run verify:acciones    # un color por clase de acción en TODO el front
cd front && npm run verify:fecha      # la fecha no se corre un día
```

> `npm run verify` **sí** es puerta fiable: la etapa contra la API real es opt-in
> y solo corre con `LOGIN_EMAIL` y `LOGIN_PASSWORD` (`docs/known-issues.md` §33).
> Sin credenciales imprime `Contra la API real: OMITIDA` y pasa. `npm run lint` y
> `npm run build` siguen siendo las dos puertas de compilación.

> **`--import-mode=importlib` en `pytest.ini`, y por qué está.** Hay dos archivos
> llamados `test_reporte_cierre.py`, uno en `unit/` y otro en `integration/`: los
> dos nombres los fija `docs/contrato-producto.md` §5.3, así que no se pueden
> renombrar. Con el modo `prepend` de python dos módulos con el mismo nombre base
> colisionan y pytest aborta el collection entero. La alternativa clásica
> (`__init__.py` en cada carpeta) cambiaría el layout de todo el árbol de tests por
> un problema de un solo par de archivos.

### Caja chica: el saldo es una decisión, y la huella fiscal es otra
Antes de este trabajo existía **solo** `db/migrations/0021_caja_chica_y_huella_fiscal.sql`.
La migración creaba las tablas y el índice, pero no había modelo, schema, servicio,
router, pantalla ni un solo test: una base con tablas y un API que no sabía de ellas.
Ahora el recorrido está completo: `schemas/caja_chica.py` → `caja_chica_service.py` →
`api/caja_chica.py` → `front/src/pages/CajaChica.tsx`, con el espejo en `init.sql`
para que una base nueva no nazca rota.

**`saldo_actual` se mueve con `UPDATE ... WHERE saldo_actual + delta >= 0` en la
misma transacción que el movimiento.** Dos gastos que leen el mismo saldo no pueden
escribir dos filas y dejar la caja en negativo: si la fila no se actualizó, no se
escribe el movimiento y se devuelve 409. En Postgres se toma `FOR UPDATE`; en SQLite
(la suite) decide la condición del `WHERE`. La comprobación en Python no sustituye a
la condición atómica: la acompaña para que el 409 diga qué pasó.

**Los estados son `abierta` → `en_revision` → `cerrada`, y solo `en_revision` puede
cerrarse.** `CierreCajaRequest.closed_at` es opcional: si no llega, el servicio
estampa `utcnow()`; el formulario lo pide igual para que la persona vea qué instante
declara. Una caja cerrada no acepta movimientos ni cambios. Los tipos son
`apertura` · `reposicion` · `gasto_ticket` · `ajuste` · `cierre`. Un `ajuste` no
tiene signo propio: `resta=true` es la única forma de restar. Una `reposicion` debe
decir `origen_fondo`; con `banco`, `banco_nombre` es obligatorio desde el schema
(`extra="forbid"`), no desde la buena intención del front. Quien **firma** cada
movimiento (`created_by`) sale del token, nunca del cuerpo (regla 23);
`responsable_id` no es una firma sino la persona a cuyo cargo queda la caja, y el
front la toma de la sesión en vez de dejar que se escriba a mano.

**`saldo_bajo_umbral` es `@computed_field` y usa `<=`.** Lo calcula el servidor y
viaja en el JSON. El front lo lee; si lo calculara, dos clientes podrían defender
umbrales distintos con el mismo saldo. Los importes son `Decimal` cuantizados con
`ROUND_HALF_UP` y llegan al navegador como **texto**: `dinero()` los formatea, pero
el navegador no suma ni redondea.

**Dos huellas, dos preguntas.** `source_hash` / `sha256` responden «¿son los mismos
bytes?»; la huella fiscal responde «¿es el mismo gasto?» (RFC + fecha + folio +
total, normalizados). Dos fotos del mismo papel tienen bytes distintos. El índice
`ix_tickets_company_fiscal_huella` incluye la empresa porque el mismo comprobante
en dos empresas es legítimo. `buscar_duplicados_fiscales` consulta los **campos** del
índice, no solo `hash_duplicado`: los tickets antiguos no lo traen y un falso
negativo dejaría contar dos veces el papel sin aviso. Sin fecha o sin total no se
afirma duplicado: un falso positivo que bloquea la carga cuesta más que un falso
negativo que se reporta.

**`total_conciliado_sin_duplicados` cuenta una unidad por huella**, y solo si esa
unidad está conciliada; los tickets sin huella se cuentan por separado. Sumar todas
las filas del resumen en el front duplicaría los reenvíos y además contaría tickets
pendientes como gasto confirmado. El aviso y el total salen del servidor.

`front/scripts/verificar_caja_en_pantalla.tsx` monta la pantalla con el JSON real y
mira **el HTML**, no el retorno de las funciones: `tsc` pasa con un `undefined` en
pantalla. Las tres defensas que verificó (aviso de umbral, total del backend y
pestaña de duplicados) mueren al quitarlas. `pestanaInicial` existe solo para que
`renderToStaticMarkup` pueda entrar en la pestaña sin simular un clic.

### Multi-empresa y roles: la empresa activa se decide en la BD
`db/migrations/0022_roles_y_empresa_activa.sql` crea `usuarios_empresas`
(`user_id`, `company_id`, `rol`, `activo`) con PK compuesta y backfill de **admin en
todas las empresas** para que aplicar la migración no deje a nadie sin acceso.
No se reutilizan `perfil` ni `grupo`: son texto libre y no saben *en qué empresa*
valen. Los roles son `owner` · `admin` · `accountant` · `operator`; el ámbito de
`operator` se resuelve en el servicio (`cajas_chicas.responsable_id == usuario.id`),
no en el router.

**El rol no va en el JWT.** `GET /api/v1/auth/empresas` devuelve las membresías
activas con su rol, leídas de la BD en cada petición; cambiar un rol surte efecto
sin nuevo token, igual que `is_active` (regla 9). `GET /companies` sigue listando
**todas** las empresas y por eso el front dejó de usarlo para decidir acceso.

**El acceso se da en Mantenimiento → Roles por empresa**, no en la pantalla de
empresas: `POST /usuarios/membresias` crea la fila en `usuarios_empresas` dentro de
la empresa activa y `PATCH .../membresias/{id}` cambia el rol. Una cuenta puede
tener membresías en **varias** empresas y `/auth/empresas` devuelve todas las
suyas. Quien **crea** una empresa recibe membresía `owner` automáticamente en
`create_company`: sin eso la empresa nueva no aparece en el selector de nadie,
porque el front decide acceso con las membresías, no con `/companies`.

**`X-Company-ID` es la empresa activa, y la valida el servidor.**
`app/core/deps.py:empresa_activa` la comprueba contra las membresías: UUID inválido
→ 400, sin membresía o empresa ajena → 403, sin header con varias empresas → 409,
y un recurso de otra empresa → 404 (no 403: no se filtra la existencia ajena). Un
`company_id` en el cuerpo o en la query distinto del activo → 409. El parámetro
`company_id` se conserva como alias por compatibilidad, pero se compara, no se
confía en él. Los routers de caja y duplicados llevan `Depends(empresa_activa)` a
nivel de router.

`front/src/contextos/Empresa.tsx` es el único sitio que elige. `api.ts` inyecta la
cabecera **después** de los headers sueltos para que una pantalla no pueda
sobrescribirla; Escáner, Tickets y Caja Chica muestran el mismo `AvisoSinEmpresa`
cuando no hay elección. `App.tsx` usa el rol por empresa para no ofrecer Caja Chica
a quien no puede entrar, pero esa es una comodidad: la autoridad sigue siendo el
servicio. `npm run verify:empresa` monta el aviso en HTML y comprueba el orden de
inyección y que ninguna pantalla vuelva a decidir `companyId` por su cuenta.

**El tablero, la cola y el muestreo tampoco pueden elegir empresa por su cuenta.**
Tres pantallas tenían su propio `useState('')` con el listado viejo de empresas y
mandaban `?company_id=` aparte de la cabecera: al elegir la segunda empresa el
servidor veía dos verdades y respondía 409 `El company_id no coincide con la
empresa activa (X-Company-ID)`. Ahora las tres leen `empresaActiva` del contexto,
llaman a `elegirEmpresa` y piden los datos sin `company_id` en la query; si no hay
empresa, muestran `AvisoSinEmpresa` con cero datos en vez de un error. El
verificador incluye las tres en la misma comprobación que Escáner, Tickets y
Caja Chica. `bank_transactions` sigue la misma regla: solo se suben movimientos
(fecha/concepto/importe); el banco **no** produce tickets ni datos de comprobantes,
y la conciliación cruza los tickets contra esos movimientos por monto y fecha.

**El tablero también necesitaba la empresa en el servidor (MEDIDO 2026-11-27).**
Quitar el `?company_id=` del front dejó al `GET /dashboard/` leyendo solo la
query: con `company_id=None` sumaba **las dos empresas**, y al cambiar de empresa
en Inicio las cifras y el nombre no se movían. El front ya mandaba `X-Company-ID`;
ahora el endpoint pide `EmpresaVisible` y hace `company_id = empresa or company_id`
(compatibilidad con clientes viejos, sin ampliar el alcance). La respuesta lleva
`company_id` y `company_name` **de la fila que mandó la cabecera**, y el tablero
muestra el UUID con `title="Empresa dueña de estas cifras"`: el dato registrado
dice a qué empresa pertenecen esos números, no solo el nombre elegido. El ID no
se suplanta con la query: distinto da 409 en la guardia.

**Y al recargar no se pierde la elección (MEDIDO 2026-11-27).** El efecto que
sincroniza `fijarEmpresaActiva` corría en el primer render, cuando `empresas`
todavía era `[]`: llamaba con `null` y **borraba el `localStorage`** donde estaba
la empresa elegida. Después llegaba `/auth/empresas`, el tablero veía una empresa
derived y pedía los datos, pero `fetchApi` ya no tenía cabecera: 409
`Elija la empresa activa con la cabecera X-Company-ID` al refrescar. El proveedor
arranca ahora con `cargando = Boolean(userId)` y no sincroniza hasta que la lista
cargó; el `localStorage` sobrevive al recorrido. Cinco mutaciones, cinco mueren.
Verificación: `tests/integration/test_dashboard_por_empresa.py` (2),
`npm run verify:empresa` y `scripts/verify_dashboard_empresa_mutations.py` (5
mutaciones; entra en `verificar_todas_las_mutaciones.py` por glob).

**La corrida se atribuye a una entidad fiscal, y se dice antes de pulsar.**
`CartelEmpresaEnDigitalizacion` aparece en las dos puertas de `Scan.tsx` (escáner
de carpeta y `CargaPorLote`) con «Digitalizando en: X» y el RFC. Con más de una
empresa activa ofrece un `<select>` que llama al **mismo** `elegirEmpresa` del
contexto: no es un segundo sitio que decide, así que no puede pelearse con
`X-Company-ID`. Sin empresa, o con la elegida anulada, no se pinta: el
`AvisoSinEmpresa` ya dice el motivo y los botones de carga quedan deshabilitados,
incluso si una lista de permisos vieja dijera que se puede crear. **Una sucursal no es una empresa**: la empresa
es el RFC y sus sucursales comparten cierres, dedup e inventario. Si algún día hay
que distinguirlas, se agrega un campo `sucursal` al ticket y se filtra en reportes;
crear un `company_id` por sucursal partiría el kardex y dejaría contar dos veces el
mismo comprobante. `npm run verify:empresa` monta el formulario con dos empresas
y con una anulada, mira el HTML y comprueba que el cartel sigue a la elección y
que la anulada no ofrece carga.

### Bajar una empresa no es borrarla, y cerrar la última no es truco de interfaz

`companies.estado` sustituye al booleano `activo`: **`activo` · `inactivo` ·
`eliminado`**, con CHECK en `db/init.sql` y en `db/migrations/0029_estado_empresa.sql`.
Un booleano no puede decir "pausa reversible" y "borrado lógico" a la vez. Las tres
transiciones son rutas distintas (`POST /companies/{id}/desactivar`, `/activar`,
`/eliminar`), y `DELETE /companies/{id}` es **alias del soft delete**, nunca un borrado
de filas: las FK de Postgres son `ON DELETE CASCADE` y un `DELETE` se llevaba por delante
tickets, banco, caja, inventario y cierres.

**En pantalla `inactivo` se llama Anulada y la acción es Anular.** El valor de la BD no se
renombró (no vale una migración para cambiar una etiqueta). Anular es la decisión
correcta cuando la empresa tiene datos: conserva la evidencia, permite consultarla y se
puede revertir. Eliminar es solo para la empresa vacía, y aun así es borrado lógico. La
regla es del servidor: con datos, 409 que dice "Anule la empresa para conservar su
evidencia"; el front no decide contando filas.

**Anular pide una nota opcional.** `DesactivarEmpresaRequest.motivo` (máximo 500) se guarda
en `companies.motivo_baja` junto con `bajada_en` y `bajada_por` (migración `0030`). Al
reactivar se limpian las tres columnas; la auditoría conserva el motivo porque es un
hecho, no un campo editable. `/auth/empresas` devuelve las anuladas con su `motivo_baja`
y `permisos: ["leer"]`: el formulario de digitalización puede decir **por qué** no se
puede usar esa empresa, en vez de un aviso genérico.

**Los cerrojos viven en `app/services/empresas_service.py`, no solo en la base.**
`datos_de_la_empresa()` cuenta las filas de trabajo (`TABLAS_DE_TRABAJO`); no cuentan
`ticket_documents`, `compra_items`, `reconciliations` —son hijos— ni la auditoría suelta
ni el catálogo sembrado al crear una empresa, porque entonces ninguna empresa podría
eliminarse nunca. Con datos: **no se elimina, se anula**. Sin datos, si es la única
activa y hay trabajo en el sistema, tampoco se desactiva: el sistema no se queda sin
empresa donde trabajar. Una eliminada no se reactiva (`verificar_activar`).
`empresas_con_datos()` y `puede_eliminarse()` exponen la misma decisión al listado: el
botón dice **Anular** o **Eliminar** según lo que el servidor permita, no según un conteo
en el navegador.

**Una empresa anulada solo se consulta; no procesa ni se exporta.** La guardia global
(`guardia_de_permisos`) y `empresa_activa` en `deps.py` distinguen la petición por ruta,
no por verbo: una lectura acepta membresías `activo` o `inactivo`; una escritura,
conciliación, cierre o exportación exige `activo` y responde 403
`SIN_EMPRESA_ANULADA`. `POST /duplicados/buscar` es lectura aunque sea POST. Las
cuentas **sin membresías** siguen viendo todo por compatibilidad con las anteriores
a `0022`. La excepción es la recuperación —login, `GET /auth/empresas`, listar/crear/
activar empresas— y existe `_es_recuperacion` en `deps.py`: sin esa lista el propio
cerrojo dejaría encerrado a quien tiene que activar la empresa. El front lo dice con
`AvisoSinEmpresa` —también dentro del formulario de digitalización— y muestra el
`motivo_baja` declarado; la autoridad sigue siendo el servidor.

**Las dos puertas se prueban aisladas.** Por HTTP la guardia y `empresa_activa` se
tapan: si quitas una, la otra sigue devolviendo el 403 y el test da verde. Por eso
`test_baja_de_empresas.py` las llama directamente con un `Request` de Starlette para
que cada mutación muera por su motivo. La recuperación se prueba con la única empresa
**eliminada**, no con la anulada: con una anulada hay membresía consultable y la guardia
ni entra en la rama de recuperación.

`GET /companies` muestra **solo activas** por omisión; `?incluir_inactivas=true` existe
para reactivar. El front `(Companies.tsx)` muestra el `estado` que manda el servidor,
tiene un check "Mostrar inactivas" y llama a `recargar()` del contexto de empresa tras
cada cambio, para que la barra lateral vuelva a preguntar al servidor.

Verificación: `tests/unit/test_empresas_service.py` y
`tests/integration/test_baja_de_empresas.py` (30 entre los dos, con los cuatro
endpoints, el bloqueo de lote/directorio/conciliación/PDF, la nota, los permisos
reducidos y la recuperación), `scripts/verify_baja_empresas_mutations.py` (19
mutaciones, las 19 mueren) y `npm run verify:empresa` (mira el HTML del aviso, incluso
el del formulario de digitalización, y el cliente de API).
La migración se aplicó con `env -u POSTGRES_PASSWORD -u SECRET_KEY make migrar MIGRAR_SI=1`:
**el shell exporta esos secretos y Compose interpolated el valor del shell en vez del
de `.env.local`**, así que sin `env -u` el `psql` del servicio dice "password
authentication failed" aunque la contraseña del archivo sea la correcta. Es la misma
trampa documentada para `OLLAMA_MODEL`, pero con secretos. Ver `known-issues.md` §54.

### Mantenimiento: crear una cuenta y darle acceso son dos decisiones
Antes no había pantalla para administrar cuentas: `Login.tsx` decía que las creaba quien
tenía la base de datos, y `perfil` —texto libre— decidía qué se ofrecía en el menú. Ahora
`front/src/pages/Mantenimiento.tsx` tiene dos pestañas, **Usuarios** y **Roles por empresa**,
y solo la ofrece `owner`/`admin` de la empresa activa. La etiqueta del rol del pie de la barra
lateral sigue siendo la existente (`Rol en esta empresa: ${rol}`): no se creó otra.

`front/src/permisos.ts` es la única matriz `Page` × rol. `ORDEN_PAGINAS` sigue el flujo
Inicio → Escáner → Tickets → Categorías → Cola → Muestreo → Banco → Conciliación → Caja chica →
Cierre → Empresas → Auditoría → **Mantenimiento**. `App.tsx` filtra el menú con `paginasPermitidas(rol)`
y la guardia de ruta alcanza también el hash escrito a mano; no hay un `rolPuedeCaja` suelto.
`accountant` no ve Mantenimiento ni Caja chica; `operator` ve Inicio, Escáner, Tickets y su
Caja chica. El menú es una comodidad: la autoridad la vuelve a leer el servidor en cada
petición.

El backend nuevo son cuatro rutas en `app/api/usuarios.py`: `GET/POST /usuarios/membresias`,
`PATCH /usuarios/membresias/{id}` y `POST /usuarios/{id}/contrasena-admin`. Van **antes** de
`/{usuario_id}` para que `membresias` no caiga en el placeholder UUID. Las escrituras piden
`UsuarioVerificado` **y** `requiere_rol(owner, admin)`; `company_id` sale de `X-Company-ID`,
nunca del cuerpo (`extra="forbid"`). `membresias_service` bloquea con 409 quitar o degradar al
último `owner`/`admin` activo, y audita con `usuario_id` del token, `rol` de la empresa y
`registro_afectado`. No hizo falta migración: `0022` ya crea `usuarios_empresas`.

**El reset administrativo no es el cambio propio.** `POST /{id}/contrasena` sigue exigiendo la
clave de la cuenta objetivo; un administrador no la conoce y no debe pedirla. La ruta nueva
exige solo la clave del administrador (`X-Contrasena-Actual`) más su rol, y no guarda ni
audita la clave nueva. En el front, `api.ts` inyecta ese header **después** de los headers
sueltos y antes de la empresa, por el mismo motivo que `X-Company-ID`: una pantalla no puede
decir por su cuenta que ya está verificada. La firma se pide en cada operación y no se guarda
en `localStorage`. El reset revoca las sesiones **conocidas** (las que ya hicieron una petición y
tienen fila en `sesiones_activas`); un token emitido antes del `jti` no se puede nombrar y sigue
vivo hasta `exp`. El mensaje de la pantalla lo dice en vez de prometer una revocación total.

Los endpoints antiguos de `/usuarios` se conservaron como estaban: ponerles `requiere_rol`
rompía su contrato y sus pruebas. La autoridad nueva está en las rutas de Mantenimiento.
`tests/integration/test_mantenimiento_roles.py` (16 pruebas) cubre el recorrido HTTP;
`npm run verify:menu` y `npm run verify:mantenimiento` miran el HTML montado y el orden de
cabeceras, no el retorno de una función. La colección de Insomnia se regeneró con las cuatro
rutas (118 peticiones, 19 carpetas) y `RUTAS_CON_CONTRASENA` se amplió a mano: es una
dependencia, y FastAPI no la declara en el OpenAPI.

### Permisos por acción: `viewer` es de solo lectura también por curl
Antes el rol decidía qué **pantalla** se veía, pero una pantalla oculta no es una ruta
cerrada: con un token válido se podía aprobar, exportar o administrar con `curl`. Ahora
`app/core/permisos.py` traduce el rol de la fila de `usuarios_empresas` a diez acciones
(`leer`, `crear`, `editar`, `borrar`, `aprobar`, `conciliar`, `exportar`, `cerrar`,
`administrar`, `auditar`), y `guardia_de_permisos()` en `app/core/deps.py` se instala en
`PROTEGIDOS` a nivel de `api_router`: **un endpoint nuevo nace protegido**. `auth` queda
fuera porque es la puerta que todavía no tiene token.

**La acción no la decide el verbo HTTP.** `_permiso_de_la_peticion()` clasifica primero
por ruta: un `POST /reconciliations/run` concilia, un `PATCH /tickets/{id}/review` firma,
un `GET .../cierre-mensual.pdf` exporta, `POST /duplicados/buscar` **consulta** aunque
sea POST. Si la guardia mirara solo el método, `operator` podría aprobar y exportar con
las acciones que ya tiene de crear. El `X-Company-ID` basura da **400** en la guardia: sin
eso, una cabecera inválida saltaba la comprobación en routers que no piden empresa activa.

**Ningún rol existente pierde una acción.** `owner`/`admin` tienen todo; `accountant`
todo menos `administrar`; `operator` `leer`/`crear`/`editar`/`cerrar`; el nuevo `viewer`
solo `leer`. Un rol desconocido en la BD no se convierte en admin: `a_rol_de_empresa()` y
`roles_validos()` lo descartan. Las cuentas **sin membresías** siguen sin bloquearse por
compatibilidad con las anteriores a `0022`, igual que el backfill de admin. `GET
/auth/empresas` devuelve los permisos calculados en el servidor y el front los usa
**antes** que su matriz local: un `owner` con `permisos: ['leer']` no ve botones de
escritura, aunque el rol diga otra cosa.

`db/migrations/0024_rol_viewer_y_permisos.sql` amplía el `CHECK` y se refleja en
`init.sql` (que además registro hasta `0023` que faltaba en el seed). El menú de
`viewer` son solo consultas —Inicio, Tickets, Cola, Muestreo, Banco, Conciliación,
Cierre y Auditoría— sin botones de aprobar/ejecutar/descargar; `cajachica` se añadió a
`ORDEN_PAGINAS`, que antes la omitía. La autoridad sigue siendo el servidor: el front
oculta por comodidad.

Verificación: `tests/unit/test_permisos_por_accion.py` (38), `tests/integration/
test_permisos_http.py` (12, con contraprueba de que `admin` sí entra), `npm run
verify:menu`, `npm run verify:permisos` (HTML montado con contexto `viewer` real) y tres
scripts de mutaciones: `verify_permisos_mutations.py` (12),
`verify_permisos_http_mutations.py` (5) y `verify_permisos_front_mutations.py` (3).
El alcance por RECURSO se mide aparte: `tests/integration/test_alcance_por_empresa.py`
(9) y `scripts/verify_alcance_por_empresa_mutations.py` (14).
Si al desplegar aparece un 500 con `relation ... does not exist`, la base está sin migrar:
`bash scripts/migrar.sh --estado` y `make migrar MIGRAR_SI=1`. No se arregla relajando la
guardia, porque entonces una escritura se aceptaría sin saber qué rol la firma.
Ver `docs/known-issues.md` §50.

### El informe de cierre mensual — el documento que faltaba
`app/services/reporte_cierre.py` + `app/api/reports.py` (`/api/v1/reports`).
**Es la Fase 1 del contrato** y es el eslabón que cierra la cadena de custodia
(«hoy existe entera salvo el último eslabón: el papel»).

**Un objeto, dos salidas.** `construir_reporte()` devuelve un
`ReporteCierreMensual`; el JSON y el PDF salen de ÉL. Si el PDF calculara su
propia exactitud, un día diría 94% y el tablero 92%, y el contador vería dos
números en la misma pantalla. En el PDF **no se recalcula nada**.

**El informe NO tiene `emitido_en`.** Tiene `fecha_referencia`, derivado del
periodo. Es lo que hace posible **R4** (mismo periodo + misma base → PDF
byte-idéntico): `fpdf2` sella `datetime.now()` en cada archivo, y sin
`set_creation_date` dos descargas del mismo mes difieren SIEMPRE. Un documento
cuyos bytes cambian no sirve como evidencia de nada.

**`puede_cerrarse` es un `@computed_field`, no un campo.** Se deriva de
`pendientes.hay_pendientes` porque era un campo aparte y se desincronizaba: el PDF
imprimía literalmente `El periodo NO se puede declarar cerrado: None.` Esa fila es
un dato inventado en un documento firmado. Un campo derivado no puede mentir
sobre sus propias entradas.

**El cuarto estado del periodo: `CERRADO_CON_PENDIENTES`.** `cerrado` (el hecho,
de `cierres_periodo`) y `puede_cerrarse` (lo que R3 permite afirmar hoy) pueden
discrepar: alguien cerró enero y después se metió un ticket de enero. Con tres
estados eso se reportaba como `NO_CIERRA`, que es **falso** —enero sí está
cerrado en el registro— y tapaba el hallazgo más útil del informe.

**`DISCREPANCY` y el ticket nunca conciliado bloquean el cierre.** Un gasto del
mes sin fila en `reconciliations` está *sin conciliar* aunque tenga categoría: si
nadie lo cruzó contra el banco no se sabe que el dinero salió.

**El «sin categoría» del informe cuenta SÓLO el periodo**, y es lo contrario de
`analitica.pendientes_de_clasificar`, que cuenta todo el histórico porque su
pregunta es «cuánto trabajo tengo pendiente». Aquí la pregunta es «puedo declarar
cerrado ESTE mes»: si no, ningún periodo cerraría nunca. Los pendientes de enero
salen en el informe de enero.

**Un comparativo contra un mes en curso NO es concluyente, y lo dice.** Con el
corte al mismo día (`contrato-producto.md` §5.1) comparar 6 días contra 31
produce una caída que no existe. `ComparativoMes.conclusivo=False` + `nota` en la
primera página.

**Las fuentes core de PDF son latin-1.** `fpdf2` con Helvetica — sin fuente
Unicode embebida, para que R4 no dependa de la versión del `.ttf` que haya en
cada máquina. El precio es `_latin1()`: una razón social con un guion largo tumba
la generación con `FPDFUnicodeEncodingException`. Un `?` es preferible a un 500.

**Y `pdf.output()` devuelve `bytearray` en fpdf2 2.8**, no `bytes`:
`bytes(pdf.output())` o starlette revienta al codificar, en una ruta cuyo JSON sí
funciona.

**El `hoy` del informe es local, no UTC (P0 cerrado).** El router pasa
`hoy=date.today()` a `construir_reporte`; antes la construccion caia en
`analitica.utcnow().date()`, y entre las 18:00 y las 24:00 de Mexico (UTC-6) el
informe se fechaba un dia distinto que el que fijan los tests con `date.today()`.
Lo arreglo en el P0 del plan de desarrollo (`docs/prompts-desarrollo-plus.md`):
`TestA2ElTotalCuadra` (integracion) era el que lo ponia en rojo, y ahora pasa de
forma determinista con `hoy` explicito.

### Verificación por mutación — correr tras tocar defensa
Cada defensa de seguridad tiene un test que **muere si quitas la defensa**. Si tocas una,
corre su verificador:

```bash
python3 scripts/verify_scan_mutations.py            # 17 mutaciones: escaner de carpeta
python3 scripts/verify_capture_mutations.py         # 26 mutaciones: ruta de captura
python3 scripts/verify_export_mutations.py          # 5 mutaciones: fórmulas
python3 scripts/verify_auth_mutations.py            # 42 mutaciones: auth y coste del hash
python3 scripts/verify_documentos_mutations.py      # 11 mutaciones: el papel no se altera
python3 scripts/verify_reconciliation_mutations.py  # 18 mutaciones
python3 scripts/verify_spot_check_mutations.py      # 20 mutaciones: muestreo
python3 scripts/verify_reporte_mutations.py          # 17 mutaciones: informe de cierre + DDL
python3 scripts/verify_vscode_mutations.py          # 18 mutaciones: superficie de confianza
python3 scripts/verify_expenses_batch_mutations.py     # 7: lote autenticado + periodo + dedup
python3 scripts/verify_expenses_directorio_mutations.py # 10: ruta, allowlist, nombres, formatos
python3 scripts/verify_digitalizacion_sin_empresa_mutations.py # 3: cinco puertas cerradas sin empresa
python3 scripts/verify_ocr_mutations.py             # 16 mutaciones: binarización + modelo de línea
python3 scripts/verify_fecha_mutations.py           # 8 mutaciones: las reglas de fecha del parser
python3 scripts/verify_proveedor_marca_mutations.py # 4: logo roto, articulo y encabezado como proveedor
python3 scripts/verify_permisos_mutations.py        # 12: mapa y clasificacion por accion
python3 scripts/verify_permisos_http_mutations.py   # 5: guardia HTTP, PDF, header, company_id declarado
python3 scripts/verify_permisos_front_mutations.py  # 3: menu y botones del front
python3 scripts/verify_alcance_por_empresa_mutations.py # 14: un id ajeno no cruza la empresa
python3 scripts/verify_revocacion_mutations.py      # 10: esquema de revocacion y auditoria por empresa
python3 scripts/verify_sesion_y_revocacion_mutations.py # 9: jti, revocacion HTTP, reloj deslizante
python3 scripts/verify_sesion_front_mutations.py    # 4: logout real, borrado, 401 propio, token muerto
python3 scripts/verify_modal_salida_mutations.py   # 4: confirmar, corrida viva, error de red, barra
python3 scripts/verify_dashboard_empresa_mutations.py # 5: cabecera, dependencia, cliente, recarga y ID
python3 scripts/verify_ia_asistida_mutations.py       # 6: numeros, flag, evidence, error, empresa y ruta
python3 scripts/verify_registro_de_migraciones_mutations.py # 3: el seed nombra cada .sql
python3 scripts/verify_postgres_inventario.py       # 17 defensas: kardex, firma, índices, signo
```

Y los verificadores del front, que sí corren con `npm run verify` (la etapa de red
es opt-in desde §33):

```bash
cd front
npm run build                      # corre `tsc`: es la puerta que sí sirve
npm run verify:aviso               # el aviso de formato, que salía en 8 de 8
npm run verify:fecha               # la fecha corrida un día, en 3 pantallas
npm run verify:sesion              # el logout llama al servidor con el token antes de borrarlo
npm run verify:salida              # el boton Salir pregunta y no cierra con digitalizacion en curso
```

> Las 3 del signo se pueden romper a proposito: revirtiendo `IF NEW.tipo = 'SALIDA'`
> a `IF NEW.tipo = 'ENTRADA'` en `db/migrations/0013_compras_rechazables.sql`, el
> script tiene que salir con 1. Se comprobó. Ver `docs/known-issues.md` §26.

### El techo del total: un comprobante NO se pierde por un importe absurdo

**MEDIDO el 2026-10-12.** El OCR devolvió `Decimal('750047801456')` (750 mil
millones) para un comprobante real. `NUMERIC(12,2)` no lo admite: el `INSERT`
revienta, la transacción **entera** hace rollback —con ella la fila de
`scan_files`— y `POST /scan/` responde **200 OK**. El comprobante desaparece sin
rastro y quien digitalizó ve que todo salió bien.

Tres capas, porque **una sola no arregla nada**:

1. `confidence_gate.MAX_TOTAL_PLAUSIBLE = 50 millones` — marca
   `total_out_of_range(<numero>)` y **no lo aprueba solo**. El techo es de
   *credibilidad*, no de capacidad: la columna admite ~10 mil millones y el
   filtro está muy por debajo, porque un total de 9 mil millones también es basura.
2. `ticket_persistence._al_rango_de_la_columna` — acota el importe a lo que la
   columna aguanta, para que el `INSERT` no reviente. Sin esto, (1) rechaza el
   total pero la excepción siguematando el comprobante.
3. El total acaba en `0.00` con el motivo visible. **No se inventa un total
   cercano**: un número inventado es peor que un hueco. Y `0.00` no pasa
   `total_not_positive`, así que no hay forma de aprobarlo sin escribir el
   importe de verdad.

`tests/unit/test_techo_del_total.py`, 13 tests, 4 mutaciones verificadas a mano.

### La fecha de un comprobante NO se puede correr un día

**MEDIDO el 2026-10-12.** `new Date('2026-10-01')` es medianoche **UTC**;
`toLocaleDateString` lo pasa a hora local, y en México (UTC-6) el 1 de octubre se
mostraba **30 de septiembre**. En una conciliación esa fecha es la que cruza el
gasto con el banco; en el cierre, la que decide el periodo.

`utils/format.ts:fecha()` parte el texto en vez de pasar la cadena por `Date`.
`fechaHora()` es otra función a propósito: para un `created_at` (un instante) la
zona local sí es lo correcto.

> **Una defensa en un archivo no protege el proyecto.** El bug ya estaba escrito
> y corregido en `ScanProgreso.tsx`, y seguía en `Tickets.tsx`,
> `BankTransactions.tsx` y `Reconciliations.tsx` — `new Date(x).toLocaleDateString()`
> es lo que todo el mundo escribe. Por eso la función vive en `format.ts` y
> `front/scripts/verificar_fecha.ts` falla si **cualquiera** de las tres vuelve a
> la forma cruda.

### El CSV del banco tiene la forma que le da el banco

**MEDIDO el 2026-10-12.** Cuatro CSVs que un banco mexicano exporta de verdad:

```
Fecha;Descripcion;Importe / 05/10/2026;FARMACIA;-89.50   -> 400
fecha,descripcion,importe / 2026-10-05,PANADERIA,-250.00 -> 400
Fecha,Descripcion,Importe / 2026-10-05,PANADERIA,-250.00 -> 400
Fecha,Importe,Concepto / 05/10/2026,-250.00,PANADERIA    -> 200
```

**Uno de cuatro**, y los tres que fallaban son el mismo archivo con distinta
forma. El mensaje era además **engañoso**: un CSV de `;` reportaba "faltan las
columnas importe, fecha y concepto" cuando lo que pasaba es que se leía como
**una** columna. El error describía la consecuencia, no la causa.

Tres arreglos, en `parse_bank_csv`:

1. **Separador**: `csv.Sniffer` sobre el texto crudo, **antes** del primer
   `read_csv` (leer con `,` un archivo de `;` devuelve una columna).
2. **Encabezados por sinónimo**: `Descripcion`→concepto, `Amount`→importe,
   `Date`→fecha. Si el **cliente** especifica un nombre, se respeta — elegir
   entre dos columnas parecidas es adivinar.
3. **Formato de fecha**: se prueba sobre las filas reales. El orden mexicano
   (`%d/%m/%Y`) va antes que el americano: `01/02/2026` es ambiguo y a un
   contador en México le llega en orden mexicano.

> **Lo que NO se adivina**: los separadores de **decimal** y de **miles**. Se
> dejan como los manda el cliente a propósito. Un banco reporta `890.00` y la
> conciliación guarda `89,000.00` no producen un 400: producen una conciliación
> "correcta" con todos los tickets en discrepancia y ningún indicio de por qué —
> cien veces el importe real, sin error ni aviso.

`tests/unit/test_csv_detecta_forma.py`, 17 tests, 3 mutaciones verificadas.

### El aviso de formato que salía en 8 de 8

**MEDIDO el 2026-10-12.** El aviso "el archivo se llama X pero sus bytes son Y"
salía en **los 8 de 8** archivos, porque comparaba `'.jpeg'.includes('image')`:
una **extensión** contra una **categoría**, que como cadenas nunca coinciden.

`utils/scan.ts:hayDiscrepanciaDeFormato()` mapea extensión → categoría y solo
avisa cuando se contradicen de verdad (un `.pdf` que es imagen). Un `.heic` que
por sus bytes es JPEG **no avisa**: los dos son imágenes y el sistema leyó bien.

> Un aviso que sale siempre no informa: entrena al operador a ignorarlo, y el día
> que salga uno de verdad nadie lo va a leer.

`front/scripts/verificar_aviso_formato.ts`, 20 comprobaciones, 3 mutaciones.

### Las cifras del tablero SON botones, y antes tres estaban muertos

**MEDIDO el 2026-10-12.** `Tickets`, `Por revisar` y `Banco conciliado` salían
como `<button disabled>`: la misma forma que `Sin clasificar`, que sí es botón,
y sin acción. Tres cifras grises con apariencia de algo roto. Un botón
deshabilitado es una promesa, y la pantalla la hacía sin poder cumplirla.

Las tres tienen destino: la lista, la cola, la conciliación. `disabled` **no**
desaparece —una cifra sin destino es un dato, no un botón roto—, pero cada una
lleva su `title` diciendo a dónde lleva.

### El modal de conciliación tenía el resultado detrás

**MEDIDO el 2026-10-12.** Al pulsar "Ejecutar" el motor corría (200), las cifras
se actualizaban… y el modal **se quedaba abierto con el mismo formulario**.
`runResult` se pintaba en una tarjeta de la página, **debajo** del overlay
`z-50`. El único síntoma de que la conciliación corrió era que las cifras de
atrás cambiaban, y solo si se cerraba el modal a mano.

El modal tiene ahora **dos estados**: formulario antes, resultado después. El
título cambia (`"Ejecutar"` cuando ya se ejecutó invita a pulsar otra vez), y el
resultado va **dentro** del modal, no detrás.

### Inventario: la compra que suma stock exige una persona
Cuatro tablas nuevas (`0010`): `productos`, `compras`, `compra_items`, `movimientos_inventario`.

**Los cuatro estados son `EstadoCompra`, NO `ExtractionStatus`.** Son dos máquinas distintas:
`ExtractionStatus` responde *"cómo se leyó el papel"*; `EstadoCompra` responde *"el inventario ya
contó esto"*. Un ticket puede estar `AUTO_APROBADO` y su compra en `EN_REVISION`, porque que la
lectura del encabezado sea buena no dice nada de las líneas. **El gate nunca midió la confianza
de una línea** — `confianza_por_campos` solo mira los campos del encabezado.

```
PROCESAR  → EN_REVISION  → PROCESADO   ← solo este suma stock
                 ↓
            RECHAZADO  ← "esto no es una compra", y se puede deshacer
```

### La compra se puede rechazar, y `PROCESADO` no se puede deshacer
Cuatro reglas con test que muere si las quitas:

1. **`RECHAZADO` es un estado, no un borrado.** `compras.ticket_id` es UNIQUE: borrar
   deja el ticket libre y el próximo reescaneo vuelve a crear la compra desde
   `registrar_compra`. El rechazo se deshacía solo cada vez que se tocaba el comprobante.
2. **`confirmar_compra` respeta RECHAZADO.** Escribir el estado no basta: lo que lo hace
   una decisión es que la única operación que mueve stock lo mire. Sin ese `if`, el
   rechazo se deshacía llamando a `confirmar`.
3. **Una compra PROCESADA no se rechaza ni se reabre.** Ya sumó stock y el kardex es
   append-only por trigger: `UPDATE` nunca, `DELETE` nunca. El 409 dice que la vía es el
   `AJUSTE`, porque sin ese camino en el mensaje quien lo lea busca una pantalla que no
   existe.
4. **`rechazar` es idempotente.** Dos veces no es error: es la misma operación, y un
   cliente que reintenta tras un timeout debe poder hacerlo sin recibir un 409 que no
   sabe leer.

**Por qué el movimiento es humano, y no prudencia genérica.** Todo esto está medido:
- El OCR sobre fotos reales acierta el **60% de los totales** (medido sobre 5 comprobantes
  rotulados a mano; los cuatro caminos para mejorarlo están descartados con medición en
  `docs/known-issues.md` §21). Y lo que falla es peor que un importe mal puesto: un `9` sale
  `3`, y eso se parece a un total plausible.
- Una línea es un tiro más que el total. En 15 líneas, que las 15 estén bien **no** tiene la
  misma probabilidad que el total esté bien: se multiplican.
- **La conciliación bancaria valida el MONTO, nunca la COMPOSICIÓN.** Un ticket puede dar
  `PERFECT` contra el banco y tener las líneas equivocadas.
- La deriva es **monotona**: una cantidad de más infla el stock para siempre, y las ventas las
  cuentas tú. La diferencia entre lo contado y lo que dice el sistema crece sin techo.

Cuatro reglas con test que muere si la quitas:

1. **`compras.ticket_id` es UNIQUE.** Es lo único que impide contar dos veces el mismo
   comprobante. `registrar_compra` también es idempotente, para que la segunda llamada devuelva
   la compra existente en vez de reventar.
2. **`ck_compras_confirmacion`: `PROCESADO` exige `confirmada_por` y `confirmada_at`; los demás
   estados los prohíben.** Sin ella, un `UPDATE` basta para que el inventario parezca autorizado.
3. **No se confirma con líneas sin producto.** Es un bloqueo, no un aviso: si se autorizara,
   esas líneas no entrarían al inventario y el stock quedaría incompleto sin rastro.
4. **`movimientos_inventario` es append-only por trigger**, no por convención: `UPDATE` nunca,
   `DELETE` nunca mientras el producto exista. Corregir es agregar un `AJUSTE`. Es lo que hace
   que `SELECT SUM(cantidad)` sea la definición del stock y no una opinión.

**El stock NO es una columna.** Es `SUM(movimientos_inventario)`; `stock_de()` lo calcula. Una
columna `stock` es una copia, y una copia se desincroniza siempre sin que nadie lo note.

### El signo del kardex es una sola pregunta, y el SQL tiene que decir lo mismo
`TipoMovimiento.suma_stock` es la fuente de verdad: **`SALIDA` resta, todo lo demás suma.**
`stock_de()` la consulta y el trigger de Postgres la replica en SQL con
`CASE WHEN tipo = 'SALIDA' THEN -cantidad ELSE cantidad END`.

Antes **no coincidían**, y era el defecto más caro que quedaba en pie:
- el trigger hacía `IF tipo = 'ENTRADA' THEN suma ELSE resta`, o sea que **`AJUSTE` restaba**
  mientras `stock_de()` lo sumaba;
- y su `SUM` de filas previas ignoraba el signo, así que con `ENTRADA 10` y `SALIDA 4`
  creía que había 14 en vez de 6.

**Consecuencia medida:** con 6 de stock, una `SALIDA` de 7 (que deja **-1**) pasaba el
trigger. La defensa contra el stock negativo **no defendía**. Era inerte porque la única
vía que escribía en el kardex era `confirmar_compra`, y esa solo produce `ENTRADA`: el
`ELSE` del trigger no se ejecutaba nunca. `POST /inventario/movimientos` es el camino que
lo volvió vivo. Arreglado en `0013`.

**`AJUSTE` no tiene signo, y no se le da.** "Se contó de más" y "se contó de menos" son el
mismo `AJUSTE` para quien lee y signos opuestos para el stock, y `cantidad` es positiva por
`ck_movimientos_cantidad_positiva`. Por eso un ajuste se escribe **como `ENTRADA` o `SALIDA`
con `referencia_tipo='AJUSTE'`**, y el enum conserva `AJUSTE` solo como nombre de
`referencia_tipo`: de dónde viene la fila y qué le hace al stock son dos preguntas
distintas.

### `ENTRADA` sin compra se rechaza con 409, no con 422
`registrar_movimiento` no acepta una `ENTRADA` cuya `referencia_tipo` no sea `'AJUSTE'`.
Si existiera un camino que suma stock sin compra, sin línea y sin que nadie mirara el
papel, **`compras.ticket_id` UNIQUE dejaría de ser la garantía de que el inventario solo
refleja compras de verdad.** Con `es_ajuste=true` sí se acepta, y es lo que hace posible
una corrección que *suma*.

El stock insuficiente se comprueba **en Python, no solo en el trigger**, porque los tests
corren sobre SQLite y SQLite no tiene triggers: si la comprobación viviera solo en la
base, la suite pasaría y el fallo aparecería en producción como un `IntegrityError` sin
traducir. El 409 lleva los dos números —"hay 6 y pediste restar 10"— porque sin ellos no
se puede decidir si la cantidad estaba mal o el stock.

### `productos` se corrige, se da de baja, y **no se borra**
`PATCH /inventario/productos/{id}` es lo que hace falta para que la cola
(`?solo_sin_verificar=true`) se pueda **vaciar**: verificar, renombrar, precio, dar de baja.

Con test que muere si se quita:
- **Renombrar recalcula `nombre_normalizado`** por el `@validates` del modelo. Sin eso,
  limpiar la cola fusiona dos filas hoy y el siguiente reescaneo crea un tercero.
- **No hay `DELETE`.** `movimientos_inventario.producto_id` tiene `ON DELETE CASCADE`:
  borrar el producto borra su historial y `stock_de` deja de poder responder por él. Se
  da de baja con `activo=false`.
- **`company_id` y `origen` no son editables.** Mover un producto de empresa sacaría su
  kardex con él (el stock se contaría en las dos); y declarar `origen=MANUAL` sacaría un
  producto de OCR de la cola sin que nadie lo mirara.
- **`verificado=true` en un OCR sin código se rechaza.** Un código de barras es una
  identidad; una descripción leída es una opinión. Con código sí se puede.

`ProductoUpdate` usa `exclude_unset` en el router, no `exclude_none`: la diferencia entre
"no lo mandaron" y "lo mandaron en `null`". Con `exclude_none`, un `PATCH {"nombre": "x"}`
borraría el precio y el 200 llegaría igual.

**Las líneas sin producto NO crean un producto automáticamente.** Con OCR al 33%, un catálogo
armado solo se llena de variantes (`Reginen de` / `Regin de`) que el sistema contaría como tres
y entre las que el stock se repartiría. La cola es `compra_items WHERE producto_id IS NULL` — no
hay tabla de "pendientes", y por eso no se puede desincronizar.

### El impuesto es de la partida, y el gate lo tiene que saber
El gate comprobaba `subtotal + IVA == total`, lo que asume que un comprobante tiene **una**
tasa de impuesto. En México es falso, y medido sobre el ticket real de esta máquina:

```
SUBTOTAL       217.27
IVA 16.0%        8.14
IEPS 8.0%        8.59   <- no tenía dónde meterse
TOTAL          234.00    y 217.27 + 8.14 + 8.59 = 234.00 EXACTO
```

Con `MONEY_TOLERANCE` de un centimo, ese comprobante **no podía pasar** aunque los tres
números se leyeran perfecto. Y un gate que rechaza lecturas correctas es peor que un gate
flojo: hace que `subtotal_plus_tax_mismatch` deje de significar "leíste mal".

**El IVA NO es una tasa del subtotal, y por eso no se puede "detectar la tasa que falta".**
En ese Walmart el IVA es 8.14 sobre un subtotal de 217.27, o sea 3.7%, no 16%: solo una parte
de las partidas está a 16% y el resto a 0% (el papel lo marca con una letra al final de cada
línea: T, C, A). El IEPS de 8.59 es 4.0% del subtotal, tampoco 8%.

Se probó un heurístico —"si `subtotal + IVA` no da el total, busca una tasa fiscal conocida que
explique la diferencia"— y **se descartó porque es falso**: en la práctica marcaba como "un
impuesto raro" a cualquier total mal leído que se desviara alrededor del 4%, que es justo el
caso que tiene que seguir fallando (la foto de DSW, donde el OCR leyó el precio ya
descontado). Un clasificador que hace pasar errores de lectura es peor que no clasificar. El
test que lo fija está en `test_impuestos.py:TestElHeuristicoQueSeDescarto`, y comprueba que el
comportamiento descartado no se reintroduzca por accidente.

Lo que quedó es el dato exacto: **`ieps_amount`**, en pesos, y la suma de los tres números que
el papel imprime. No adivina nada. Y `ValidationOutcome` sigue teniendo **dos** cubos, no
tres: se intentó agregar `warnings` para el caso "no me square pero no es error de lectura" y se
quitó junto con el heurístico, porque sin él nadie lo llenaba.

**`tax_amount` es el IVA, y el prompt pedía "total de impuestos".** Eso no era cosmético:
`export_service` manda `tax_amount` bajo el encabezado **"IVA"** del archivo que ve el contador,
así que un comprobante con IVA 8.14 e IEPS 8.59 llegaba como **IVA 16.73**, sin marca de error.
El prompt ahora pide los dos separados y explica por qué (en `ai_extractor`, bloque "REGLAS DE
LOS IMPUESTOS"). El IEPS sale a **columna propia** en el Excel y en el CONTPAQI.

**El `Subtotal` del Excel dejó de ser un cálculo.** Era `total - IVA`, que con IEPS da 225.86
en vez de 217.27: la cuenta del archivo cuadraba (225.86 + 8.14 = 234.00) y el error quedaba
invisible. Ahora sale `tickets.subtotal`, y si no hay subtotal leído se deriva **solo cuando
sabemos que no hay IEPS**; con IEPS sin subtotal la celda queda vacía, que es lo que el resto
del archivo ya hace con `TipoCambio` y `MetodoPago`.

**El IEPS del comprobante NO va a `CAMPOS_VERIFICABLES`.** El muestreo pregunta "se leyó bien
este campo", y `ieps_amount` es `NULL` en la mayoría de los tickets porque casi nadie trae
IEPS: el que lo trae es un supermercado, y el resto del papeleo no lo tiene. Meterlo ahí
haría que el revisor marcara "incorrecto" en cada comprobante sin IEPS, y la exactitud medida
bajaría por la ausencia del campo y no por la calidad del
automatismo. Si algún día se agrega, hace falta primero una forma de decir "NULL era la
respuesta correcta".

**`TicketExtractionResult` NO está en `app/schemas/ticket.py`.** Está en `parser_service.py:427`,
que es donde uno lo busca por el nombre y no lo encuentra. Por eso el campo se agregó dos
veces a `TicketResponse` y ninguna a la clase que el escaner consume: el error seuprofen
manifestó como `AttributeError` en el escaner, tres capas más abajo y sin ninguna pista de
dónde venía. **Un test por capa habría pasado en los tres casos.**

**Cuatro vías, cuatro schemas.** `TicketUpdate` (el `PATCH /{id}`), `TicketReviewRequest` (la
cola de revisión), `TicketResponse` y `DatosTicketResponse` (el `datos` del escaneo). El campo
tenía que estar en **las cuatro** y en los dos sitios donde el gate se **vuelve a correr**
(`review_ticket` y `update_ticket`), porque en esos dos se releen los datos **guardados**: si
no, un ticket corregido no se puede aprobar nunca. `TicketReviewRequest` no aceptaba ni
`subtotal` ni `ieps_amount`; eso hacía que aprobar un ticket con IVA+IEPS desde la cola fuera
imposible, con un `422` que no decía qué número faltaba.

La defensa está en `tests/integration/test_ieps_extremo_a_extremo.py`, que prueba la
**recorrida** —del `ExtractedInvoice` del modelo hasta el JSON que ve el cliente— y no una
función. Tres mutaciones verificadas a mano y todas mueren:

| Mutación | Test que muere |
|---|---|
| `capture` no copia el `ieps_amount` | 4 de 6 |
| `ticket_persistence` no lo guarda en la tabla | 2 de 6 |
| `review_ticket` no lo relee al aprobar | el de aprobar |

### `items` se extraía y se tiraba (arreglado en `0010`)
El modelo ya pedía las líneas (`ai_extractor.ExtractedInvoice.items`) desde antes de que
existiera el inventario, y `capture.py:invoice_to_result` no las copiaba al
`TicketExtractionResult`: **la línea desaparecía antes de llegar al gate**. Ahora se persisten en
`tickets.items` como JSON crudo, y `compra_items` es la versión normalizada y revisada.

**Un `Decimal` en `items` no es JSON, y el ticket se perdía (arreglado).**
`ai_extractor.py:346-348` convierte a `Decimal` cantidad, precio e importe de cada línea —que es lo
correcto para dinero— y `tickets.items` es una columna JSON, así que `json.dumps` reventaba:
`TypeError: Object of type Decimal is not JSON serializable`. El INSERT del ticket moría y
`procesar_archivo` lo reportaba como `accion=ERROR` con el comprobante perdido.

Lo que lo hace caro es que **solo pasaba con facturas que tienen detalle de partidas**. Las que
no, se guardan bien, así que el camino del LLM se podía dar por bueno entero mientras no se le
pasara una con `items`. Se midió con un `ticket_mercado_simple.pdf` de 4 líneas.

La columna es `JSONConDecimal` (`app/core/json_decimal.py`), no `JSON` pelado: un `TypeDecorator`
que convierte `Decimal` a **texto**, recursivo, porque las líneas son `list[dict]` y un `Decimal`
vive dos niveles dentro. Y es texto y no `float` a propósito: `0.1 + 0.2` en binario no es `0.3`, y
aquí la aritmética decide si una compra cuadra con su total. Convertir a `float` "por
compatibilidad" se comería centavos en silencio.

No se define un `json_encoder` global: cambiaría el comportamiento de **todas** las columnas JSON
de la app sin que nadie lo pidiera, y el bug reaparecería en cualquier sitio nuevo sin que nadie lo
mirara. El arreglo es local a la columna que lo tiene.

**La ruta OCR no extrae líneas.** Solo el LLM lo hace. Un ticket leído con Tesseract llega con
`items = NULL`, y por eso `registrar_compra` devuelve `None` sin error: es el caso normal, no un
fallo. Para inventario por foto hay que resolverlo antes —ver la advertencia del punto 2.

### Las fotos no se veían: `content_type` NULL y el `<object>` fijo en PDF
Dos bugs juntos, y los dos hacen falta para que una foto no se pinte. **Medido: 7 de 9 documentos
guardados tenían `content_type=NULL`** y se servían como `application/octet-stream`, que el
navegador **descarga** en vez de pintar. Los otros 2 sí lo traían porque entraron por una subida
HTTP; ninguno de los dos había pasado por el escáner, que es el que no declara nada.

**El tipo se deduce de los BYTES, y se deduce al SERVIR.** `media_type_real()` en
`app/core/archivo_real.py` devuelve el medio real del archivo, y
`TicketDocumentModel.content_type_servible` lo usa cuando la columna viene en `NULL`.

Que sea al servir y no al guardar **no es un detalle de implementación, es que no se puede de otra
forma**: `ticket_documents` es append-only por trigger, y backfillear la columna pide un `UPDATE`
que Postgres rechaza a propósito. Medido:

```
ERROR:  ticket_documents es append-only: un documento no se actualiza, se agrega una version nueva
```

Un backfill habría necesitado un `ALTER` o apagar el trigger, es decir, saltarse la regla de que el
papel no se altera — y escribir sobre una columna que es un hecho del papel. El tipo que se **sirve**
es una decisión de ahora, no un atributo de lo que se subió en marzo.

Y es lo que arregla las fotos de verdad: **un backfill habría dejado las 7 viejas sirviendo como
descarga para siempre**, con el bug visible solo en las nuevas. Así se esconden estos fallos.
`guardar_documento` también deduce el tipo al escribir, pero eso es una mejora para lo que se suba
de aquí en adelante, **no la defensa**: si se quita, lo único que se pierde es la columna.

**El nombre del archivo tampoco decide, y hay el caso que lo prueba.** `IMG_4253 2.HEIC` está
guardado y **por sus bytes es un JPEG** — la cámara del teléfono lo nominó así. Keyear por extensión
lo habría servido como HEIC. La foto es la misma; lo que falla es la etiqueta.

**La lista cerrada sigue mandando.** Lo deducido no es lo que se sirve: un HEIC deduce
`image/heic`, cae fuera de `CONTENT_TYPES_SERVIBLES` y sale como `application/octet-stream`, que es
lo correcto porque ningún navegador de escritorio lo pinta. Las dos mitades están separadas a
propósito: `media_type_real` dice **qué es**, el allowlist decide **si se puede pintar**.

**En el front, `<object type="application/pdf">` estaba fijo para todos los documentos.**
`TicketDocumento.tsx` declaraba PDF a cualquier cosa, así que un JPEG nunca se pintaba aunque
llegara con el tipo correcto. Ahora el tipo sale del `Blob` (`blob.type`, que viene del
`Content-Type` de la respuesta) y una imagen va en `<img>`. `<img>` y no `<object>` porque
`<object>` vuelve a pedir el recurso **sin la cabecera `Authorization`** y sale 401: el `Blob` ya
viene autenticado.

### `POST /scan` devuelve los datos de cada ticket, no solo el metadata
Cada elemento de `detalles[]` trae un `datos` con lo que el lector afirmo que dice el papel:
proveedor, RFC, total, subtotal, IVA, fecha, categoría y líneas, **más el veredicto** del gate
(`confidence`, `confidence_source`, `extraction_status`, `validation_errors`, `reviewed_by/at`).

Tres decisiones, y las tres importan:

- **Los datos vienen de la fila de `tickets`, no de la lectura cruda.** Es la diferencia que hace
  que la respuesta sea citable: si el gate mandó la lectura a revisión, ahí `extraction_status` lo
  dice **al lado** de los números. Un JSON con los datos pero sin el veredicto deja a quien lo
  consume creyendo que el sistema respondió por ellos, que es justo lo que el gate se negó a
  afirmar. Por eso van en el MISMO objeto y no en campos sueltos que se puedan leer por separado.
- **`datos` se resuelve DESPUÉS del bucle** (`_resolver_datos_de_tickets`), en una sola consulta,
  y no dentro de `procesar_archivo`. Esa función tiene trece salidas y el dato depende de una fila
  que a veces todavía no existe: el DUPLICADO no crea ticket y apunta al de otro archivo, el
  OMITIDO por `company_id` no creó ninguno, y el ACTUALIZADO pudo encontrar el ticket ya borrado.
  Resolverlo al final, desde el `ticket_id` que cada rama ya dejó escrito, es lo único que cubre
  las trece sin trece copias de la misma asignación.
- **`datos=null` cuando no hay ticket, y no un objeto de campos vacíos.** Un objeto lleno de `None`
  es *peor* que un `null`: parece que el sistema leyó el comprobante y no encontró nada, cuando lo
  que pasó es que no hay ticket del que sacar datos. Son dos cosas que piden acciones distintas.

**`raw_text` no va en la respuesta.** Son hasta 20 000 caracteres por ticket y no es un dato: es la
evidencia. Quien la necesite la pide con `GET /tickets/{id}`, que además la sirve con el documento al
lado. Y `items` sale como `list[dict]` **crudo**, sin un modelo de línea tipado: las líneas se
persisten sin normalizar, e inventar `descripcion`/`cantidad`/`precio_unitario` afirmaría una
estructura que el sistema nunca verificó — con OCR al 33% esa afirmación sería falsa seguido. Lo
que normaliza es `inventario_service.interpretar_items`.

### El comprobante se mueve a `Ticket_Scan`, y el montaje ya no es `:ro`
`TICKETS_SCAN_OUTPUT_DIR` es una **carpeta hermana**, montada aparte, y no una subcarpeta de la
que se escanea: con `TICKETS_SCAN_RECURSIVO=True`, una subcarpeta haría que cada archivo movido
se volviera a leer en cada corrida (su `relative_path` cambia, el ledger no lo reconoce).

**Las dos carpetas son HERMANAS bajo `~/Documents/Tickets/`** (`medido` al reorganizar):
`Tickets/Tickets_app` es la entrada y `Tickets/Tickets_Scan` la de los ya digitalizados. Esa
hermandad es lo que hace que el archivado funcione **sin configurarlo**:
`archivado_service.carpeta_de_escaneados()` resuelve `entrada.parent / "Tickets_Scan"` cuando la
salida está vacía.

El padre común es para que las dos carpetas se arrastren juntas y no se confundan con otra
carpeta de papel de `Documents`. **Lo que no se puede es anidarlas**: `Tickets_Scan` colgando de
`Tickets_app` hace que el escaneo recursivo vuelva a leer lo archivado cada corrida.
`test_entrada_y_escaneados_son_hermanas` fija esa relación: si alguien cambia el default de la
entrada a una ruta que no termina en `Tickets_app`, el archivado deja de caer donde se espera.

Moviendo las carpetas enteras **no se rompió el ledger**: los 8 archivos siguieron saliendo
`SIN_CAMBIOS` con los mismos totales. Eso es porque `relative_path` es relativo a la entrada, no
absoluto, y cambiar la carpeta de la máquina no lo cambia. Lo que **sí** lo rompería es mover los
archivos *dentro* de la entrada.

Se mueve **solo cuando la compra está `PROCESADO`**, nunca por veredicto de lectura — con 60%
de exactitud en los totales, mover también lo `PENDIENTE` habría enterrado dos de cada cinco
comprobantes en una carpeta que dice "escaneados", sin que nadie los hubiera revisado.
`archivado_service` **nunca sobreescribe**: si el destino existe, agrega sufijo.

El `:ro` → `:rw` de `docker-compose.yml` es un cambio consciente, y el motivo está escrito en el
propio archivo. Lo que se necesita es **mover**, no borrar: los bytes no cambian.

**El movimiento es configurable en DOS ejes, y son decisiones distintas:**

| ajuste | qué hace |
|---|---|
| `TICKETS_SCAN_ARCHIVAR_AL_ESCANEAR` | mueve en cuanto el sistema digitaliza (por omisión `true`) |
| `TICKETS_SCAN_ARCHIVAR_AL_CONFIRMAR` | mueve cuando alguien confirma la compra |

Con los dos en `true`, el segundo casi nunca dispara: el archivo ya se movió al escanear.
**La carpeta de escaneados NO significa "esto se leyó bien"** —significa "el sistema ya lo
intentó"— y por eso `POST /scan` devuelve `archivados_pendientes`, el número de los que se movieron
sin leerse bien. Con OCR al 60% de los totales ese número es alto y es **visible**, que es la
diferencia entre una decisión y un silencio.

**Usa `simular: true` antes de la primera corrida real.** La primera deja la carpeta de entrada
vacía, y conviene ver eso antes de que ocurra. Devuelve la ruta de destino de cada archivo y si su
lectura quedó pendiente.

**`simular` NO es un borrador en seco, y el repo lo decía mal hasta que un test lo medió.** Este
documento decía "no crea ni mueve nada". La mitad de "no crea" era **falsa**: `simular` apaga el
**archivado del disco**, pero el ticket **se escribe igual**. No hay debate posible sobre cuál de
los dos es el código: la función que borra se llama con `simular` (`_borrar_o_archivar`,
`scan_service.py:1654`), y la que persiste el ticket no lo consulta en ninguna parte.

**La consecuencia es práctica y es la que importa:** hacer una corrida de prueba con `simular`
**deja los tickets en la base**, mezclados con los de verdad, y se reconcilian por igual. Para ver
qué hay en la carpeta sin dejar rastro hay que apuntar a una **empresa de prueba**, o borrar
después. Un campo que se llama "simular" y que sí escribe no es una trampa de la documentación:
es el nombre, y por eso `test_simular_no_es_lo_que_dice_la_documentacion` fija el comportamiento
real. Si algún día se decide que `simular` no escriba nada, ese test es el que tiene que cambiar
con la decisión — no al revés.

**`TICKETS_SCAN_OUTPUT_DIR` vacía significa "hermano de la carpeta de entrada"**, no una ruta fija.
Es lo que hace que la omisión funcione fuera de Docker: una ruta de contenedor (`/tickets_scan`)
da `Read-only file system` en macOS. Y `docker-compose.yml` la fija en el `environment:` del
servicio — igual que `TICKETS_INPUT_DIR` — porque sin eso el archivado resuelve `/Tickets_Scan`
dentro del contenedor y los comprobantes desaparecen de la máquina. **Medido: pasó, y los
archivos hubo que devolverlos a mano.**

**No se archiva lo que no produjo ticket**, y eso incluye `ERROR`, `DUPLICADO` y `NO_SOPORTADO`: un
archivo que el sistema no pudo leer es justo el que alguien tiene que mirar. Y un ticket ya
atribuido a otra empresa **no se mueve**.

### La colección de Insomnia es un artefacto generado, no escrita a mano
`expense-reconciler-insomnia.json` sale de `scripts/generar_insomnia.py`, que lee el OpenAPI
**de la API viva**. No lo edites a mano: se pierde en la siguiente regeneración.

```bash
make insomnia         # regenerar (118 peticiones, 19 carpetas)
make insomnia-check   # sale 1 si está desfasado — para cuando añades una ruta
```

Por qué importa: la versión anterior estaba exportada del **2025-01-21** con 25 peticiones de
las que hoy expone la API, y —esto es lo que la hacía inútil— **sin un solo header
`Authorization`**. Como `api_router.py` pone el token obligatorio a nivel de router, casi todas
respondían 401. Un archivo que no sabe que hay rutas nuevas no avisa; por eso es generado.

Cuatro cosas que el generador respeta y que no hay que romper al tocarlo:
- **`password` y `contrasena_actual` salen vacías.** El archivo está versionado con remoto en
  GitHub; una contraseña escrita ahí queda publicada. Mismo criterio que `.env` (regla de
  *Reglas que no se rompen*), extendido al cliente de API.
- **`base_url` ya trae `/api/v1` y las rutas del spec también.** Sumar las dos da
  `/api/v1/api/v1/...`, que es un 404 limpio, no un error de sintaxis. Es la misma trampa que
  documenta `api_router.py` vista desde el cliente, y salió al verificar, no al leer.
- **`RUTAS_CON_CONTRASENA` es `(método, ruta)`, no solo la ruta.** `GET /usuarios/{id}` va con
  `UsuarioActual` a propósito —ver una cuenta no compromete a nadie— y ponerle la cabecera
  sería aplicar la regla de más, que es como una defensa se vuelve decorativa. La lista está
  escrita a mano porque el header es un parámetro de **dependencia**, y FastAPI no lo declara
  en la operación: aparece en la cadena de dependencias, que el spec no expone. **Consecuencia
  concreta: anadir una ruta ahí es manual, y si se olvida, la petición sale sin la cabecera.**
- **`usuario_id` no es la cuenta propia.** La última cuenta activa no se puede dar de baja
  (409), así que probar `PATCH /usuarios/{id}` sobre la única cuenta real no probaría nada.
  Hay que crear una cuenta de prueba y pegar su id.

### Medir la exactitud de las fotos
El muestreo del 5% entra **solo** sobre tickets `AUTO_APROBADO`, y un ticket de OCR nunca
llega ahí, así que `GET /tickets/accuracy` no puede decir nada sobre las fotos (medido: las
filas `confidence_source='ocr'` tienen `spot_check_status = NULL`). Para eso está:

```bash
# La verdad se rotula a mano mirando el papel, y vive FUERA del repo.
python3 scripts/medir_precision_ocr.py --init ~/Documents/Tickets/Tickets_app
python3 scripts/medir_precision_ocr.py /tickets --min-exactitud-total 0.985
```

Corre **dentro del contenedor** (necesita Tesseract), y **el `verdad.json` va aparte**,
porque un `.json` dentro de la carpeta de entrada lo ve el escáner y lo reporta
`NO_SOPORTADO` en cada corrida:

```bash
docker compose exec expense-api python scripts/medir_precision_ocr.py \
  /tickets --verdad /verdad/verdad.json
```

**El estado medido es 60% del total, no 80%.** Verificado el **2026-10-09** con
`medir_precision_ocr.py` sobre las 5 fotos que hoy se pueden medir:

| Campo | Exactitud | medido antes (no reproducible) |
|---|---|---|
| `total_amount` | **60%** (3 de 5) | 80% |
| `subtotal` | 60% (3 de 5) | 60% |
| `tax_amount` | 60% (3 de 5) | 60% |
| `expense_date` | **25%** (1 de 4) | — |
| `provider_name` | 0% | 0% |
| `provider_tax_id` | 0% | 0% |

> **POR QUÉ EL 80% DE ESTA TABLA NO ES REPRODUCIBLE, Y POR QUÉ ESO IMPORTA**
> ===================================================================
>
> El 80% se calculó sobre un conjunto de archivos que **ya no existe**. De las 7
> fotos rotuladas en `verdad.json`, dos no están en la carpeta:
>
> ```
> rotuladas pero YA NO en la carpeta:  1C2C52A2-648D-….jpeg, IMG_4220.jpeg
> en la carpeta SIN rotular:           CremeriaHermanosCoronel.heic, IMG_4316.HEIC
> medibles hoy:                        5
> ```
>
> Con esas 5, el total da **60% (3 de 5)**, igual que el `subtotal` y el `tax_amount`.
> Los dos fallos son del mismo tipo: el sistema leyó un **número suelto** en vez del
> total — `97.56 → 2.00` y `48.00 → 1.00`.
>
> **La lección es más importante que el número.** Una cifra de exactitud que no se
> puede reproducir es peor que no tener cifra: no avisa cuando deja de ser cierta.
> Si cambias las fotos de la carpeta, **vuelve a correr el script y actualiza esta
> tabla en el mismo commit**, aunque el número haya subido.
>
> Con 5 fotos esto **no es una medida, es una anécdota**, y el propio script lo
> avisa. Para afirmar 98.5% con intervalo de confianza hacen falta cientos.

> **Dos fotos sin rotular son las de mayor ganancia inmediata:** `CremeriaHermanosCoronel.heic`
> y `IMG_4316.HEIC`. Rotularlas lleva de 5 a 7, que sigue siendo anécdota pero cierra
> el hueco de las que se fueron. **La verdad la escribe una persona mirando el
> papel**, nunca el sistema: si la verdad la produce el OCR, el script mide que el OCR
> coincide consigo mismo.

> **Mide SIEMPRE con el script, no con el `raw_text` guardado.** El texto que hay
> en `tickets.raw_text` es de la corrida que escaneó ese archivo, y **el OCR no es
> determinista entre corridas**: la misma foto de DSW dio `SUBTOTAL 279.33` en la
> corrida guardada y `SUBTOTAL 279.93` en una nueva. Medir sobre lo guardado mezcla
> el estado del parser con el de una lectura vieja, y salen cifras que no
> reproducen. Es el mismo error que medir el parser contra su propia salida.

### El estado medido de las fotos, y por qué el parser NO es el cuello de botella
Medido el **2026-10-10** sobre las **7** fotos rotuladas (las 5 de antes más 2 del
respaldo), con `scripts/medir_precision_ocr_ab.py`:

| Campo | Exactitud |
|---|---|
| `total_amount` | **71.4%** (5 de 7) |
| `tax_amount` | 71.4% |
| `subtotal` | 42.9% |
| `expense_date` | 33.3% |
| `provider_name` | 0% |
| `provider_tax_id` | 0% |

**El `0%` del proveedor es una cota pesimista: 3 de 7 son el mismo comercio con el OCR
encima** (`Cadena Comercial) Uxxo,` por `CADENA COMERCIAL OXXO`, `A ~ NERCASTAR |` por
`MERCASTAR`, `GRUPO COMERCIAL DS!` por `GRUPO COMERCIAL DSW S.A. DE C.V.`). La comparación
del script es de **cadena exacta**, y una cadena exacta no sobrevive al ruido de un logo.
**No cambies la yardstick para subir ese número**: es la forma limpia de fabricar una
expectativa falsa. Los otros 4 sí fallan — 2 dan el nombre de la sucursal
(`CMT QUERETARO REVOLUCION` en vez de `CARNE MART`, que no está en el texto) y 2 toman
ruido de caja (`AAA AI`, `Pog ae — TAPA`).

**El `0%` del RFC sí es real y es un límite del motor**: los cinco RFC no están en el
texto que devolvió el OCR. Ninguna regla los recupera.

**El `subtotal` se le pide a papeles que no lo traen.** El ticket de OXXO imprime
`IVA INCLUIDO: $ 0.00` — el IVA va **dentro** del total. 4 de 7 fallos no son fallos.

### Un A/B sin OCR cacheado NO mide el parser, mide el ruido
El OCR no es determinista entre corridas (§ arriba). Dos corridas del script de medición
comparan **dos motores y no dos parsers**, y con 7 fotos el ruido es del mismo orden que
el efecto. `scripts/medir_precision_ocr_ab.py` existe por eso: lee cada foto **una vez**,
cachea el texto en `/tmp` del contenedor y deja evaluar N versiones del parser contra ese
mismo texto.

**Medido, y hay que saberlo antes de citar cualquier cambio de parser:** las correcciones
de fecha de abajo dan **CERO** sobre esas 7 fotos. Los seis campos dan el mismo número
antes y después. La razón está escrita en el test que las acompaña: en esas 7 la fecha
**no está en el texto OCR**, y ahí ningún parser la recupera. El arreglo no se equivocó;
no tenía dónde ganar. Ver `docs/known-issues.md` §38.

### Tres reglas de fecha, y una defensa que se quitó por ser código muerto
Había **dos** rutas de fecha y las dos botaban fechas que el papel sí traía.

| texto real del OCR | qué pasaba |
|---|---|
| `06/10/2026 11:30:21 211.36 36 30` | la fecha de la compra, sin marca al lado → `date_missing` |
| `o 02 Fecha: 08/10/202¢ iH tap i` | el OCR comió el `6` → `date(202,10,8)` → **`0202-10-08`** |

Lo segundo era lo grave: no era un dato que faltaba, era **un año inventado con forma de
leído**. Sale hacia la cola de revisión y solo lo marca `date_too_old` después.

1. **La hora pegada cuenta como marca** (`HORA_EN_LA_LINEA_RE`). El veto de la regla 19
   es contra el vencimiento de un cupón, y eso es un **plazo** que se imprime sin hora;
   una fecha con hora de caja es un **momento**. La hora no relaja la regla: la separa de
   lo único contra lo que existe.
2. **El año son 2 o 4 dígitos, nunca 3.** `202¢` con `\d{2,4}` da tres dígitos y
   `_a_fecha` devolvía `date(202,10,8)`. Y el `(?!\d)` de cola faltaba en la ruta
   **etiquetada** — sin él se comía `08/10/20` del `202¢`. Sin ese guard, un año de dos
   dígitos inventado es peor que ninguno: pasa todos los checks del gate, porque una
   fecha creíble no es una fecha futura ni una vieja.
3. **La ruta etiquetada usa `_a_fecha`, no `pd.to_datetime(dayfirst=True)`.** MEDIDO:
   `Fecha: 01/13/2026` da `2026-01-13` en pandas — **día y mes cambiados, sin avisar** —
   y `None` en `_a_fecha`. Se prefirió `None`: entre adivinar una fecha e ir a revisión,
   se va a revisión. `dayfirst` además **avisa en vez de fallar**, y 400 avisos en un
   escaneo son 400 avisos que nadie lee.

> **`fecha` NO está en `MARCA_DEL_COMPROBANTE_RE`, y parece que debería.** Se probó
> meterla y resultó **código muerto**: `_fecha_del_comprobante` solo corre cuando el
> bucle principal no encontró nada, y una línea `Fecha:` ya la agarra el patrón
> etiquetado. Una defensa que nunca decide nada se lee como una garantía y no está
> protegiendo nada. Lo que faltaba de verdad era la hora.

`scripts/verify_fecha_mutations.py`: **8 mutaciones, 8 mueren.** Dos sobrevivieron a la
primera ronda — una **no se aplicaba** (buscaba texto que ya no estaba; un verificador que
no se aplica y sigue contando es peor que uno que no existe, porque el conteo dice 8 y
son 6), y la de `pd.to_datetime` **sobrevivió** hasta que se buscó el caso donde de
verdad difieren.

Los cuatro caminos que se probaron para subir el total (resolución, preprocesado,
voto entre lecturas, re-OCR del recorte) están **descartados con medición** en
`docs/known-issues.md` §21: no los vuelvas a intentar sin una razón nueva. Lo que
queda es un segundo motor (EasyOCR, ya soportado en el código y no instalado) y
muchas más fotos rotuladas.

### La imagen que va al modelo: el LADO LARGO, no el ancho

**MEDIDO el 2026-10-13.** `_a_jpeg` limitaba el **ancho** a 1600 px y nada más.
Una foto de comprobante es **vertical**, así que la salida era `1600×3422`:
el modelo de visión paga tokens por píxel y esa imagen daba **~7000 tokens de los
cuales el papel ocupa menos del 12%**. El resto es fondo de mesa, que se lee
igual de caro. Una llamada: **249 s de `prompt_eval`** — y el usuario reportó que
la laptop se calentaba.

Medido sobre los 7 HEIC reales de la máquina, acotando el lado largo a 2000 px:

| archivo | antes | ahora | tokens | KB |
|---|---|---|---|---|
| `IMG_4407` | 1395×4032 | 692×2000 | 7056→**1704** | 811→**296** |
| `IMG_4415` | 1567×3783 | 828×2000 | 7425→**2059** | 869→**347** |
| `IMG_4409` | 1600×3422 | 935×2000 | 6954→**2343** | 726→**330** |

Entre **65% y 75% menos tokens** en los tres peores, y menos de la mitad del peso.

> **El test viejo daba verde con el bug puesto, y por qué importa.**
> `test_reescala_a_1600` afirmaba `width == 1600` sobre una imagen **4000×3000**
> — horizontal. Con el bug, esa imagen salía `1600×1200`: el ancho **sí** bajaba,
> y el test pasaba sin ver el problema. Un caso horizontal no puede ver un bug
> que es del vertical. Ahora el test usa **3000×6000** y afirma las **dos**
> dimensiones. Verificado: revirtiendo el arreglo a "solo ancho", muere con
> `alto 3200 sin acotar`.

`thumbnail` y no `resize` porque **acotar es un techo, no un objetivo**: una foto
que ya viene pequeña (un reenvío de WhatsApp) sale como vino. `resize` a 2000 sí
la agranda e inventa píxeles que no existen.

**Y `exif_transpose` antes de medir.** Una foto de iPhone con orientación EXIF
guardada sale girada: el ancho y el alto que ve `thumbnail` no son los que ve
nadie. Sin el transpose, la cota se aplica a la dimensión equivocada.

### 2000 px no cabía: el 500 que se veía como "el modelo no lee" (MEDIDO 2026-10-16)

El usuario escaneó `IMG_4409` y el sistema guardó **219.93** cuando el papel
imprime **279.93**. Con la verdad del papel a la vista, el camino se ve entero:

```
papel:      SUBTOTAL 279.93 / TOTAL 279.93 / PANTALON GAB 279.93
OCR:        SUBTOTAL 279.93 / TOTAL. 219.93 / PANTALON SAB 279.93
```

**El OCR no se equivocó de número: se comió un glifo.** Leyó `7` como `1` en la
línea `TOTAL` y las otras dos las leyó bien. El parser hizo lo correcto —se
fija de la línea que dice `TOTAL`—, así que **aquí no hay bug de parser**, y
conviene decirlo porque el reflejo es culpar al regex.

Lo que sí pasó es que la cascada hizo lo que debe:

1. `_aritmetica_se_sostiene` = **−1** (trae desglose y no suma) → `_necesita_relectura` **sí** →
   se escaló a visión.
2. La llamada a visión **murió**: `500 Internal Server Error` de Ollama a los
   **2m42s**, con `srv stop: cancel task` en medio de la generación. No fue un
   error de contexto (eso responde 400 al instante) ni del prompt: la tarea
   murió **corriendo**.
3. `_vision_de_imagen` laenvuelve en `_ilegible`, y `_mejor_de(por_ocr, ilegible)`
   se queda con la lectura que sí respondió: **219.93**.

O sea: **el 500 no perdió el comprobante, perdió la corrección.** El sistema
degradó como debe y el gate marcó `subtotal_plus_tax_mismatch`, que es
justo lo que tiene que hacer. Lo que no hay es forma de que se entienda que
falto el escalón que arregla el número.

**MEDIDO el arreglo: `MAX_LADO_VISION=1400`.** Antes 2000.

| | antes | ahora |
|---|---|---|
| tiempo | 2m42s → **500** | **100 s** |
| total | (nada: se guardaba el OCR) | **279.93** ✓ |
| comercio | `GRUPO COMERCIAL DSW'S.A.*0E.C3U. o` | `GRUPO COMERCIAL DSW S.A. DE C.V.` ✓ |
| lineas | 0 | 1 ✓ |

Los tres mejoran a la vez, y el tiempo **baja a menos de la mitad** de lo que
tardaba el intento que fallaba. La foto son ~4700 tokens de imagen a 2000 px
contra una ventana de 8192, y con `OLLAMA_KEEP_ALIVE=0` hay que recargar 3 GB
de pesos en cada llamada: la memoria del encoder de visión es lo que no cabía
en un host con **86 MB libres y 12.2 GB de swap**.

> **La verdad es que el `MAX_LADO_VISION=2000` de `config.py` sigue siendo el
> default.** El 1400 vive en el `.env` de esta máquina porque la restricción es
> de **esta** máquina, no del software. Subirlo sin medir es volver a provocar
> el 500; bajarlo es lo medido aquí.

### La fecha del papel es el campo más débil, y los dos lectores la fallan distinto

Con la foto de DSW a la vista, `10/01/26` (con `AM` pegado, o sea formato
estadounidense) es el **1 de octubre de 2026**. Lo que se guardó:

| lector | qué devolvió | qué tan lejos |
|---|---|---|
| OCR + reglas | `2026-01-10` | **9 meses** al lado equivocado |
| visión (`qwen2.5vl:3b`) | `2020-01-26` | año **6 años** antes y mes equivocado |

Dos lectores, dos equivocaciones distintas, y **ninguno de los dos acierta**. El
motivo es que `10/01/26` es **ambigua por construcción**: las dos lecturas
(10 de enero / 1 de octubre) son fechas que existen. `FECHA_SIN_ETIQUETA_RE`
fija `(dia, mes, anio)` y `_a_fecha` las une, sin ninguna señal del documento
que decida el orden.

Eso importa más que el acierto, porque **la fecha decide el periodo**: un gasto
de octubre fechado en enero descuadra el cierre de dos meses, y el error no
sale en ninguna revisión de monto.

### El documento dice la respuesta: dos reglas y el contrato que cambió (2026-10-16)

Arreglar el 500 hizo que la visión ganara, y eso destapó dos cosas que con el
OCR solo no se veían. Las dos son **el modelo habitantes la aritmética del
papel**, que es justo lo que este proyecto no permite.

**1. El modelo INVENTA un impuesto en tickets que no lo tienen.** MEDIDO:

| ticket | total | subtotal | **IVA devuelto** | IVA real |
|---|---|---|---|---|
| `IMG_4398` | 193.65 | 193.65 | **19.36** | ninguno |
| `IMG_4409` | 279.93 | 279.93 | **27.93** | ninguno |

Con eso el gate marcaba `subtotal_plus_tax_mismatch(leido=193.65,esperado=
213.01)`: **un check falso, por un número que nadie leyó**. Y peor: `IMG_4398`
estaba `AUTO_APROBADO` y el modelo lo dejó en `REQUIERE_REVISION`. O sea que
arreglar el total se pagó con romper otro ticket.

`parser_service._impuesto_incoherente` lo resuelve: **`total == subtotal`
significa impuesto cero**, porque un papel que imprime la misma cifra como
subtotal y como total está diciendo que no sumó nada encima. Se aplica en las
**dos** rutas (`_parse_receipt_text` y `invoice_to_result`): corregirlo solo en
el parser habría sido una defensa que protege al lector que menos falla.

**2. El OCR se come un glifo y el papel ya lo decia dos veces.** Con el texto
real a la vista:

```
papel:  PANTALON GAB 279.93 / SUBTOTAL 279.93 / TOTAL 279.93
OCR:    PANTALON SAB 279.93 / SUBTOTAL 279.93 / TOTAL. 219.93
```

`_total_mas_corroborado` toma el total que **el documento sostiene**, y hay tres
condiciones, cada una con su contraprue:

| condición | por qué |
|---|---|
| el papel **no** imprime impuesto | con IVA, `subtotal != total` es lo normal y tomar el subtotal perdería el impuesto (`217.27 + 8.14 + 8.59 = 234.00`) |
| la diferencia **no aparece** en el papel | si aparece, el papel la explicó: es un cupón (`279.93 − 159.96 = 119.97`, y `119.97` es el ahorro que imprime) |
| el otro número sale **≥2 veces** y este **1** | exige una segunda fuente independiente |

> **La versión con "≥2 impresiones" sola ROMPÍA el cupón, y el test de contraste
> lo cazó antes de producción.** En el cupón el subtotal también sale dos veces
> (línea de partida y `SUBTOTAL`): los dos casos tienen la misma forma. Lo que
> los separa es que el papel explica la diferencia. Y al añadir esa condición
> salió el segundo defecto: el filtro `AHORRO_EN_LINEA_RE` tapaba la línea que
> **explicaba** el descuento, así que había que contar con dos filtros
> distintos (`incluir_ahorro`) porque son dos preguntas opuestas.

**El contrato de la relectura cambió, y hay que saberlo.** Antes: *"el OCR se
contradice → se le pregunta al modelo"*. Ahora: **primero se resuelve con lo que
el papel demuestra; solo se pregunta cuando el papel no lo explica.** El caso
de DSW ya no escala (el parser lo resuelve en 0 s en vez de 100 s), y para que
`_necesita_relectura` no quede como código muerto se le dio el caso que le
toca: un documento **con** línea de impuesto cuyos números no cuadran, que es
la única contradicción que el parser no puede tocar sin perder impuestos.

### La presión de memoria era `keep_alive`, no el modelo

`ai_client.py:218` tenía `"keep_alive": "30m"` **hardcodeado**, sin forma de
cambiarlo desde `.env`. Con un modelo de 3.2 GB eso lo dejaba ocupando RAM
**media hora después del último escaneo** — y en una máquina de **18 GB** con el
swap al **94%** (11 de 12 GB), medido.

Ahora sale de `settings.OLLAMA_KEEP_ALIVE` (default `5m`). No es que el modelo
fuera el problema: es que seguía **cargado cuando ya no hacía falta**. `5m` cubre
una tanda sin recargar entre fotos, y `"0"` descarga tras cada llamada — que
cuesta los ~15 s de `load` en cada una.

`docker-compose.yml` también baja `cpus` de Ollama de `4.0` a `2.0`: una sola
inferencia llevaba el contenedor al **100% de CPU** con cuatro núcleos. Es el
mismo intercambio que `nice`, pero con techo en vez de prioridad.

### El JSON truncado se RESCATA, y el campo que lo rompe es `raw_text`

**MEDIDO el 2026-10-13** con `qwen2.5vl:3b` sobre `IMG_4409.heic` (verdad: `279.93`).
El modelo **lee bien**: `provider_name = "GRUPO COMERCIAL DSW S.A. DE C.V."` — exacto,
incluido el RFC `GCD170101GS6` — y `"total": 279.93`, que es la verdad. Y sin embargo
la extracción **fallaba**.

La respuesta cruda, línea por línea:

```
 23 |     "total": 279.93,          <- el dato que decide la conciliacion, CORRECTO
 26 |     "items": [ ...
 36 |   "raw_text": "GRUPO COMERCIAL DSW S.A. DE C.V. PADRE HIER PTE 167 MT
     ^ se corta aqui, sin cerrar
```

`done_reason=length`, `eval_count=714` de 1200. **El corte cae en `raw_text`, el ÚLTIMO
campo del JSON** — es decir, después de todos los que importan.

> **Por qué esto ya no es un problema, y por qué vale la pena saberlo.**
> `ai_extractor.py:430-456` tiene el rescate por regex: si `json.loads` falla, recupera
> `provider_name`, `provider_tax_id`, `invoice_date`, `subtotal`, `tax_amount`, `ieps_amount`
> y `total` de la respuesta truncada. Probado con la respuesta real: recupera los 6
> campos y **`total = 279.93`**. La cascada funcionaba; yo medí mal al principio y
> concluí que "el modelo no lee comprobantes".

**El modo de fallo caro que sí existe** es otro, y no es que el campo falte: el volcado
de `raw_text` traía el folio `114348-202000-901102-6113534`, que **parece un total**.
Sin marca de error. Un folio filtrado a un campo de dinero es justo el tipo de dato que
el gate no puede cuestionar. Por eso `raw_text` ahora se pide acotado ("máximo 3
líneas"): no por precisión — el rescate ya la cubría — sino por **costo**
(`eval_count` 714→**351**, la mitad) y por quitar esa vía de contaminación.

### La lectura que se guarda: gana la que **cuadra**, no la que llegó primero

**MEDIDO el 2026-10-13.** `POST /tickets/extract` sobre los 3 HEIC rotulados:

| archivo | verdad | lo que devolvió el API | quién ganó |
|---|---|---|---|
| `IMG_4398` | 193.65 | `5` | OCR ✗ |
| `IMG_4409` | 279.93 | `219.93` | OCR ✗ |
| `IMG_4407` | 234.00 | `234.0` + subtotal 217.27 | visión ✓ |

**Visión 3 de 3. OCR 1 de 3.** Y el fallo no es "el número está mal": el gate lo
contuvo (`REQUIERE_REVISION`, no `AUTO_APROBADO`). El fallo es que **el operador
recibe el dato equivocado** y su revisión se pierde.

La causa: `_puntaje_de_extraccion` preguntaba *"`total > 0`?"*. Los dos lo son, y
el docstring dice *"el empate va al primero"* — que es el OCR.

**El criterio nuevo es la aritmética del comprobante, y va TERCER**, después de
`items`. No segundo, y esa posición se pagó con un test roto:

> **La primera versión rompió un requisito de producto.** Puso la aritmética
> segundo, antes de las líneas. `test_por_omision_una_foto_sin_lineas_si_va_al_
> modelo` documenta que una foto sin líneas tiene que escalar al modelo, porque
> **sin líneas no hay compra que confirmar** (`registrar_compra` devuelve `None`
> y el inventario no se entera). El OCR traía `948.28 + 151.72 = 1100.00` exacto
> y el modelo no traía subtotal, así que el criterio empujaba al OCR y se
> saltaba las líneas — que es lo único que el modelo aporta.

Y por eso devuelve **tres valores, no un bool**:

| condición | valor | por qué |
|---|---|---|
| los números cuadran | `+1` | es lo único que dice si el total es **correcto** |
| trae desglose y no suma | `-1` | se contradice a sí mismo: defecto de la lectura |
| no trae desglose | `0` | **"no comprobable" NO es "incorrecto"** |

El `0` es el que faltaba. Con un bool, la ausencia de subtotal contaba como error,
y el criterio empujaba hacia el lector que llena más campos en vez del que lee
mejor.

> **El `-1` tiene una trampa que costó un test.** El check se registra **con los
> números**: `"subtotal_plus_tax_mismatch(leido=279.93,esperado=225.41)"`. Una
> comparación exacta con el nombre limpio nunca encuentra nada, y el `-1` no se
> aplica nunca — un criterio que parece existir y no hace nada. Se compara por
> prefijo.

**Lo que este criterio NO puede ver, y hay que decirlo:** un desglose **repartido
para que cuadre**. MEDIDO: el modelo devolvió `subtotal 241.41 + IVA 38.52` para
un total de `279.93`, y `241.41 + 38.52 = 279.93` **exacto**. Es un reparto, no
una lectura — el otro comprobante del mismo comercio (`IMG_4253 2.HEIC`) trae IVA
incluido, `subtotal == total == 279.93` con `tax 0.00`. Un desglose inventado que
cuadra es indistinguible de uno impreso. Lo que frena el dato inventado **no es
este criterio**: es que el ticket no se auto-aprueba.

Por qué la aritmética y no "que gane la visión": porque una defensa tiene que morir
si se quita, y para eso tiene que ser una **propiedad del documento**. "Que gane la
visión" es una constante aprendida de tres archivos.

### La binarización adaptativa: es una VARIANTE, no un reemplazo
`ocr.py:_binarizar` es un umbral adaptativo gaussiano de OpenCV (`ADAPTIVE_THRESH_GAUSSIAN_C`),
y **no se midió nunca**. §21 descartó unsharp, mediana y **umbrales GLOBALES** (110, 165),
que son otra pregunta: en vez de «este píxel es más claro que 165», el adaptativo
pregunta «es más claro que la media de SU ventana» — y esa es la pregunta correcta
para una foto con la sombra de una mano cruzando el papel. Por eso entra, y por eso
**no se afirma que sirva**: §21 sigue siendo la medición vigente.

**Entra como variante puntuada, y esa es la decisión de diseño.** `_leer_tesseract`
ya puntúa cada lectura con evidencia del comprobante (`_puntuar`: total + RFC +
aritmética) y se queda con la mejor. La binarización compite ahí y **solo gana si el
documento sale mejor leído**, así que la ruta de hoy no puede empeorar — solo empatar.
Eso es lo que permite ponerla antes de tener la medición: la garantía es pequeña y
cierta, «no puede empeorar», y no la grande y desconocida, «mejora el total».

Tres reglas con test que muere si las quitas (`scripts/verify_ocr_mutations.py`, 16
mutaciones):

1. **El zoom es CONDICIONAL y con tope.** x2 `INTER_CUBIC` solo si la imagen es
   menor de 1200 px, y nunca por encima de 2000. Aplicado «tal cual» no hace nada:
   `_preparar` acaba de **bajarla** a 2000, y una interpolación no recupera los
   píxeles que el reescalado a la baja destruyó — §21 punto 1 ya lo midió a
   resolución nativa. Lo que sí aporta píxeles es el caso inverso: una foto que
   **vino** pequeña (WhatsApp reenviado, escaner de 600 px).
2. **`--oem 3` se dice a mano**, aunque sea el default. Tesseract 3 usaba el motor
   heredado (`--oem 0`) y el 4 pasó a LSTM: un día que se actualice la imagen de
   Docker, las fotos cambian de exactitud sin que nadie haya tocado este repo.
3. **OpenCV es opcional y degradado, y es `opencv-python-HEADLESS`.** Sin el
   paquete, `_cv2()` devuelve `None`, `_binarizar` devuelve `None` y **el número de
   lecturas es el de antes: 12**. El flavor headless es el que no necesita `libGL`,
   y el `Dockerfile` documenta que en `python:3.11-slim` `libgl1` NO está instalado a
   propósito: con `opencv-python` (con ventana), `import cv2` revienta con
   `libGL.so.1: cannot open shared object file` y parece un bug del paquete.
   `GET /api/v1/scan/ocr` responde con la clave `opencv` — **no** dentro de `motores`,
   porque no es un motor: no produce texto, hace más legible lo que otro lee.

> **LO QUE SE MEDIÓ: nada. La etapa es inofensiva, no útil.**
>
> A/B con `medir_precision_ocr.py` sobre las 5 fotos medibles, **2026-10-09**:
>
> | | `total_amount` |
> |---|---|
> | sin binarización | **60.0%** |
> | con binarización | **60.0%** |
>
> **Empate exacto.** Que no haya empeorado es exactamente lo prometido — la variante
> compite y solo gana si lee mejor — pero **no se puede recomendar por ganancia de
> exactitud, porque la ganancia es cero**. Si prefieres el código mínimo, borrar
> `_binarizar` y su etapa es defendible; lo que no se puede es inventar un beneficio.
> Lo que se sostiene es otra cosa, y conviene decirlo sin adornos: no rompe nada,
> y está verificado con 17 mutaciones.
>
> En una imagen sintética con sombra, la etapa leyó 8 líneas con dígitos estables y
> el **umbral global** 165 (el descartado en §21) leyó las 8 con los dígitos
> cambiados (`1.23456` → `1.23458`, `…68Z`). Eso demuestra que el adaptativo no
> tiene el modo de fallo de §21 —que *desplaza* el error— y **nada más**. No es una
> medición de exactitud: el caso de §21 es un glifo ambiguo, y un umbral adaptativo
> no arregla glifos.

### `LineaDeTicket`: la puerta entre el OCR y el inventario
Pydantic en `parser_lineas.py`, entre `leer_lineas` y `tickets.items`.

**El `float` que se quitó de `como_items` no fallaba en ningún test**, porque
`float(1.15) == 1.15` es verdad y un `assert` sobre el número lo daba por bueno. Lo
que estaba mal era el **tipo** que viajaba a la columna JSON: `1.028` en binario es
`1.0279999999999`, y `Decimal("1.028")` son mil veintiocho milésimas **o** 1.028 según
quién lea — y esa duda la resuelve `_elegir_por_aritmetica` probando las dos. Un
`float` no puede cargarla: la tira al convertir. Ahora `model_dump(mode="json")` deja
el `Decimal` como texto, y `interpretar_items` ya sabía recibir texto.

Lo que el modelo hace, y cada regla tiene su test:

- **`extra="forbid"`** — un `importe` en vez de `total` da 422 ruidoso en vez de una
  línea sin importe que llega al kardex.
- **cantidad, precio e importe `> 0`** — `ck_movimientos_cantidad_positiva` ya lo exige
  en Postgres, pero el trigger no corre bajo SQLite. Y `cantidad 1 × precio 0.00 =
  importe 0.00` **cuadra a la perfección** y no es una compra: cuadrar no es lo mismo
  que ser un número de dinero.
- **`unit_price` ausente es `None`, no un error** — descartar la línea dejaría el
  producto fuera del inventario por un campo opcional.
- **lo descartado se dice en el log y se cuenta** — «se leyó bien pero no entró nada» es
  indistinguible de «no tenía líneas», y son dos fallas distintas: del lector y del papel.

> **No hay `is_finite` propio, y es a propósito.** Se escribió y resultó **inalcanzable**:
> Pydantic v2 rechaza `Decimal("NaN")` y `Decimal("Infinity")` al construir el campo, con
> el error `finite_number`, **antes** de correr cualquier `field_validator`. Un
> validador que nunca se ejecuta nunca puede morir con él. La defensa existe, pero vive
> en la biblioteca: `Decimal("Infinity") > 0` es `True`, así que si Pydantic no lo
> rechazara, el filtro de signo —que sí corre— dejaría pasar el infinito al kardex.
> `test_infinito_pasaria_el_signo` deja eso escrito con un número, no con un comentario.

### La app no levanta antes de que sus dependencias estén arriba
`make up` reconstruye las imágenes y levanta los contenedores. Lo que **NO** hacía antes: esperar a que estuvieran **sirviendo**. Tres healthchecks mentían, y los tres se midieron antes de arreglarlos.

| Healthcheck | Antes | Ahora | Por qué importa |
|---|---|---|---|
| Postgres | `pg_isready` | + `to_regclass('public.tickets')`, conectando como `$$POSTGRES_USER` | durante el init la conexión responde **antes** de que existan las tablas; y el usuario tiene que ser el que creó el entrypoint |
| API | `curl /health` | `curl -fsS --max-time 5 /health`, y `/health` consulta la base | `-f` sin él: curl sale 0 ante un 503 y el healthcheck acepta la caída |
| Front | **no tenía** | `wget -q -O /dev/null /` | sin él `--wait` no tiene nada que esperar en el front |

**Medido, con un `sleep 20` inyectado en el init** (`db/init.sql` va rápido, pero la ventana existe): `pg_isready` respondió *acepting connections* en **t=1.3 s** y la tabla `tickets` no existió hasta **t=21 s**. Con el healthcheck viejo, `expense-api` levantaba en t=1.3 y su primera consulta decía `relation "tickets" does not exist`.

**`/health` devolvía 200 con la base parada.** MEDIDO: `docker stop expense_pgvector` y el endpoint siguió respondiendo `{"status":"healthy"}`. Eso no era cosmético: ese healthcheck es la condición de `depends_on: service_healthy` del front, así que la mentira **decía** cuándo podía levantarse el front. Ahora devuelve 503 con `Connection: close` (sin él, un proxy cachea el 503 y sigue reportando caído un servicio que volvió) y `Cache-Control: no-store`.

**`/health` NO comprueba el esquema.** `SELECT 1` pregunta *hay conexión*, no *está la base completa*. Una base sin `tickets` lo pasa y falla en todos los endpoints: por eso hay **dos** healthchecks y cada uno contesta una pregunta. `por_categoria` en el PDF lee `categoria`, que no existe en el JSON → ver `known-issues.md` §0.h.

**El orden completo es `front → api → migraciones → postgres`, y `make up` usa `--wait --wait-timeout 120`.** Sin `--wait`, `docker compose up -d` devuelve en cuanto los contenedores **existen**, y quien lo corre abre `localhost:3000` al segundo 2.

**MEDIDO el 2026-11-04: el healthcheck de Postgres conectaba como `postgres` y el rol se llama `admin`.** `make up` moría en `Container expense_pgvector Error dependency postgres-reconciler failed to start`, con `expense_pgvector` en `Up (unhealthy)` y la API en `Created` sin llegar a arrancar. En el log, `FATAL: role "postgres" does not exist` cada 5 segundos.

Lo introdujo `4a5954e` (2026-10-17) al añadir la mitad del `to_regclass`: el `pg_isready -U postgres` que ya estaba **no autentica** —devuelve 0 aunque el rol no exista—, así que el healthcheck parecía correcto hasta que se le puso al lado un `psql`, que es el primero que autentica. Y `psql -U postgres` contra una base cuyo superusuario es `admin` no puede funcionar nunca.

Las dos mitades usan ahora `"$$POSTGRES_USER"` y `"$$POSTGRES_DB"`. El `$$` es el escape de Compose: la variable la expande el shell **dentro** del contenedor, así que el healthcheck lee el mismo `environment:` que creó la base en vez de repetir el usuario en un segundo sitio que puede dejar de coincidir. `test_conecta_con_el_usuario_que_existe` lo fija y falla si alguien vuelve a escribir el rol a mano, si una sola de las dos mitades lo escribe distinto, o si el servicio deja de declarar `POSTGRES_USER`.

**Y el healthcheck de la API había perdido `-fsS --max-time 5`** —estaba en `curl -f http://127.0.0.1:8000/health || exit 1`—, con `test_tiene_timeout_para_no_colgarse` rojo desde entonces mientras la tabla de arriba decía lo contrario. Restaurado: un test rojo que nadie mira es la forma más silenciosa de que la documentación y el código dejen de decir lo mismo.

> **Un test que mira el archivo entero no prueba el comando.** La primera versión de `test_up_usa_wait` hacía `"--wait" in makefile` y daba **verde con el arreglo quitado**: la palabra estaba en los comentarios de arriba, que sobreviven a la mutación. El test lee ahora la **receta** (`_lineas_de_receta`). MEDIDO: quitando `--wait` de la línea de comando, muere.
>
> `test_arranque_por_healthcheck.py` parsea el YAML con `pyyaml` (declarado en `requirements.txt`, no dejado a la transitive de `huggingface_hub`).

> **MEDIDO el 2026-10-15: estas tres defensas funcionaron, y hubo que restaurarlas.** El commit `c2f11b2` ("feat: check and valid scan document") quitó el `to_regclass` del healthcheck de Postgres —dejando solo `pg_isready`— **sin decirlo en el mensaje y sin tocar el comentario de arriba**, que sigue describiendo el `to_regclass` como si estuviera. Con eso los tests se pusieron rojos y **el comentario y el código dejaron de decir lo mismo**, que es exactamente el estado que este archivo prohíbe.
>
> Las otras dos no eran defensas rotas sino **tests que dejaron de ver la defensa**:
> - `make up` creció `$(COMPOSE_FILES)` (multi-entorno) y `test_up_usa_wait` buscaba la cadena `"docker compose up"`, que ya no aparece nunca. La defensa (`--wait`) estaba puesta. El arreglo **no** fue relajar la comprobación a `"--wait" in linea` —eso daría verde con un `--wait` en un comentario— sino quitar `$(...)` de la línea antes de compararla (`_sin_variables`), y se comprobó que sigue muriendo si se quita el `--wait`.
> - `test_init_sql_espeja_los_modelos` acusaba a `auditoria` de "tabla huerfana" cuando **el modelo existía** (`app/models/auditoria.py`, migración `0017_auditoria.sql`): la lista de tablas del test es una constante escrita a mano y nadie la actualizó. El síntoma era el inverso del que el archivo critica —una tabla si declarada y con el DDL presente, tratada como si no tuviera modelo— y un test que acusa de huérfana lo que tiene modelo hace lo que este archivo critica: **mentir sobre el esquema para que quien lo lea busque un problema que no está**.

### Las migraciones se aplican al arrancar, no a mano (2026-11-20)

`init.sql` corre **solo con el volumen vacío**. Una base existente se quedaba sin las columnas de una migración nueva: la base en vivo tenía `0019_lotes.sql`, `0020` y `0021` registradas pero no `0019_extraccion_multipaís_y_controles.sql`, y `GET /scan/files` moría con `column tickets.pais does not exist`. El Escáner mostraba `Error desconocido`. Aplicarlo con `psql` a mano arreglaba el contenedor, **no el proyecto**.

La defensa es el servicio `migraciones` en `docker-compose.yml`: corre `scripts/migrar_auto.sh` contra Postgres y la API lo espera con `depends_on: service_completed_successfully` — el mismo patrón de `modelos`. Funciona con `make up` y con `docker compose up` directo. El script crea `schema_migrations` si no existe y aplica los `.sql` pendientes en orden; todas las migraciones son aditivas e idempotentes (`IF NOT EXISTS`, `ON CONFLICT DO NOTHING`). **El registro se escribe después del `psql -f`**: si falla, `set -e` sale con 1, la API no arranca y `make up` lo reporta.

`scripts/migrar.sh` del host ya no aplica por su cuenta: para `--estado` consulta con el usuario de `.env` (antes decía `USUARIO="postgres"`, un rol inexistente) y para aplicar delega en el mismo servicio con `docker compose run --rm --no-deps migraciones`. **Una sola implementación del bucle**; dos copias divergen y la del arranque es la que nadie mira.

> La validación del nombre de migración permite acentos a propósito: el archivo real se llama `0019_extraccion_multipaís_y_controles.sql`. Una validación ASCII la rechazó en la primera corrida, el servicio salió con 1 y `make up` no levantó. Sí se prohíben comillas y punto y coma, porque el nombre se pega al `INSERT`. Ver `tests/unit/test_arranque_por_healthcheck.py::TestLasMigracionesSeAplicanAlArrancar`.

**El seed de `init.sql` nombra los archivos exactos, con `.sql`.** Medido el 2026-11-26: registraba `0020_auditoria_segura` sin sufijo y no registraba `0027_costo_del_kardex.sql`. Como las dos son idempotentes, el arranque seguía bien y el servicio las volvía a aplicar: el libro decía que se aplicó algo que no existe y callaba un archivo que sí existe. `test_el_seed_registra_cada_archivo_con_su_nombre_exacto` compara nombres, no números, y `scripts/verify_registro_de_migraciones_mutations.py` (3 mutaciones) comprueba que recortar o quitar un nombre muere.

### Revocación y caducidad por inactividad: la sesión se cierra en el servidor

`crear_token` emite `jti` y `get_current_user` lo comprueba **en cada petición**:
consulta `tokens_revocados`, consulta o crea la fila de `sesiones_activas`, guarda
el `jti` en `request.state.jti` para que el logout sepa qué token cerrar y hace
`commit` de la actividad. Un token revocado da 401 en todos los routers
protegidos, no solo en el que cerró la sesión. `logout` ya no es un aviso al
navegador: `app/api/auth.py` revoca el token actual y el front `salir()` llama a
`POST /auth/logout` **antes** de borrar el local storage. Un fallo de red no
impide que la interfaz se cierre, pero tampoco puede fingir que el servidor revocó.

La caducidad es **deslizante** y la mide el servidor desde `ultima_actividad`, no
desde `emitida_at`: con `SESSION_IDLE_MINUTES=30` (0 la desactiva), una petición
reciente renueva la ventana. Al vencer, la fila **no se borra ni se actualiza**:
borrarla permitiría que la petición siguiente la creara de nuevo y el token
volvería a servir sin que nadie hubiera entrado. Un token que ya caducó
localmente ni se manda. Las operaciones largas no se cortan a mitad: la guardia
autentica la petición al empezar y la deja terminar; el `catch` del front no
apaga el canal de progreso. Un 401 del propio logout no dispara el aviso de
"no se guardó nada": es el resultado que se buscaba.

Los tokens firmados **antes del `jti` siguen valiendo hasta `exp`**. No se
revocan ni tienen ventana deslizante porque no hay valor que nombrar; forzar su
caducidad habría dejado sin token a quien estaba trabajando durante el despliegue.
Es compatibilidad consciente, no descuido, y la pantalla de reset lo dice.

`0025_tokens_revocados.sql` es **append-only por trigger**, igual que `auditoria`:
borrar una fila reviviría un token robado. La FK es `ON DELETE RESTRICT`, no
`CASCADE`: una revocación no se lleva por delante aunque la cuenta se dé de baja.
Los motivos son `logout`, `cambio_contrasena`, `reset_administrativo` y
`baja_cuenta`, repetidos en `MOTIVOS_REVOCACION` y en un `CHECK` de la base.
`revocar_sesiones_de_usuario` cubre solo las sesiones **conocidas**: un token
emitido pero nunca usado no tiene fila y no se puede nombrar.

`0026_auditoria_company_id.sql` deja `company_id` nullable y **sin backfill**: la
tabla es append-only desde `0020`, y rellenar el histórico con `UPDATE` revienta.
`NULL` en una fila antigua significa **"no se registró"**, no "todas las
empresas". La exportación futura tiene que decir cuántas filas se omitieron.

`0028_sesiones_activas.sql` guarda `jti`, `user_id`, `emitida_at`, `expira_at` y
`ultima_actividad`. `init.sql` espeja las tres migraciones (DDL, índices,
triggers y registro en `schema_migrations`). Verificación:
`tests/integration/test_sesion_y_revocacion.py`,
`scripts/verify_sesion_y_revocacion_mutations.py` (9),
`scripts/verify_sesion_front_mutations.py` (4), `npm run verify:sesion` y
`scripts/verify_revocacion_mutations.py` (10). Ver `docs/known-issues.md` §51.

**Salir pregunta, y no se puede salir durante una digitalización.** El botón de
la barra abre `ModalSalir`: `cerrarSesion()` no se llama hasta que la persona
confirma. Antes de habilitar el botón se pregunta `GET /scan/runs`, porque el
trabajo sigue en el servidor aunque el navegador se cierre (el caso del 504 de
nginx). `en_curso` no se adivina de un spinner local: otra pestaña puede estar
escaneando. Si hay corrida viva, si la comprobación falla o si aún está en curso
la petición, **Salir queda deshabilitado** y se ofrece «Volver a comprobar»;
«Cancelar» sigue funcionando siempre. `salir()` no se tocó: al confirmar revoca
el token en el servidor y borra el local en `finally`. Ver
`docs/known-issues.md` §59.

### La foto que se contradice a sí misma se relee (MEDIDO 2026-10-15)
`IMAGENES_VISION_PRIMERO=false` y `ESCALAR_A_IA_SIN_LINEAS=false` en el `.env`
—los dos por omisión son `True`—, así que una foto la lee **solo Tesseract** si
su lectura parece plausible. `_necesita_relectura` (`capture.py`) es la regla
que hace que eso no baste:

```python
if resultado.total_amount <= 0: return True
return _aritmetica_se_sostiene(resultado) < 0     # -1, NO 0
```

MEDIDO con `qwen2.5vl:3b` sobre las 3 fotos rotuladas, misma verdad:

| foto | papel | OCR | visión | desglose del OCR | escala | seg |
|---|---|---|---|---|---|---|
| `IMG_4398` | 193.65 | 193.65 | 193.65 | no | **no** | ~81 |
| `IMG_4407` | 234.00 | 234 | 234.0 | no | **no** | ~81 |
| `IMG_4409` | 279.93 | **219.93** | 279.93 | **sí, y no suma** | **sí** | 260-490 |

El motivo es concreto: **el OCR leyó bien el subtotal** de la tercera
(`279.93`, la verdad) **y mal el total** (`219.93`). O sea que el documento se
desmentía a sí mismo y el sistema tenía la contradicción a la vista. Antes se
guardaba `219.93` sin marca de error: un número que la propia lectura del
comprobante rechazaba.

**El `< 0` es `< 0` y no `<= 0` a propósito.** `_aritmetica_se_sostiene` tiene
tres valores (+1 comprobada, −1 contradicha, **0 no comprobable**) y `0` no es
"incorrecto": es "no hay desglose que comprobar", que es cada ticket de
supermercado, donde el OCR nunca lee el subtotal y **sí** lee bien el total.
Escalar ahí sería pagar 300 s por cada ticket de supermercado — y es
exactamente el caso que mide el segundo test de la clase
`TestLaFotoQueSeContradiceSeRelee`.

> **Los tests de esta regla tardaron dos intentos en probar algo.** El primero
> corría con `ESCALAR_A_IA_SIN_LINEAS=True` (el default de `config.py`, no lo
> que dice el `.env`), y entonces la cascada escalaba **siempre** y la regla no
> decidía nada: la mutación de quitarla pasaba. El segundo usaba un proveedor
> inventado que disparaba `_nombre_parece_basura`, y entonces la lectura se
> declaraba "no útil" por otro motivo. Ambos tests pasaban **por el motivo
> equivocado**, que es la forma más caro de tener un test. Ahora los tests
> fijan el ajuste real del `.env` y usan **el texto OCR medido** de las fotos,
> y la mutación de quitar la regla muere.

### El CFDI ya no se lee por foto: la firma XML entra en la cascada (P1, sub-paso 1)

**MEDIDO el 2026-11-02, P1 sub-paso 1.** Antes de este cambio, un CFDI que llegaba como
XML se trataba como un documento cualquiera: con `file_type=image` entraba a visión (un
PDF declarado como imagen), y en la carpeta el sniffing solo conocía PDF e imagen, asi que
un `.xml` se quedaba en `NO_SOPORTADO` sin procesar.

**Arreglo:** la firma XML (`<?xml` o `<!DOCTYPE` en el byte 0) se reconoce en
`app/core/archivo_real.py` (`_FIRMA_XML`); el tipo detectado es `xml`. La cascada de
`capture_ticket` y la del diagnóstico (`lectura_diagnostico`) tienen la rama `xml`, que
decodifica el XML y le pasa el texto a la cascada de texto con `ConfidenceSource.XML` —
las reglas leen el XML y, si no alcanzan, se pregunta al modelo; `exigir_items=True`
porque un comprobante en texto digital tambien puede tener conceptos.

**Sub-paso 2 (2026-12-01): el CFDI 4.0 tiene parser propio.** `app/services/cfdi_parser.py`
usa `defusedxml`, no `xml.etree` pelado: un CFDI es un archivo que llega de fuera y
`ElementTree` expande entidades externas (XXE) y acepta bombas de expansion (Billion
Laughs). `defusedxml` rechaza las dos antes de que el arbol exista. El parser extrae
`uuid`, `rfc_emisor`, `rfc_receptor`, `regimen_fiscal`, `uso_cfdi`, `metodo_pago`,
`forma_pago`, `fecha`, `subtotal`, `iva`, `ieps`, `retenciones`, `total` y `conceptos`
(incluido `ClaveProdServ`, que es lo que distingue una gasolina de un articulo cuando la
descripcion viene abreviada). Los importes son `Decimal` cuantizados `ROUND_HALF_UP`;
no hay un solo `float`.

**El XML no pasa por OCR ni por el modelo, y se nota en el origen.** `capture._desde_cfdi`
mapea el `CFDI` a `TicketExtractionResult` con `confidence=1.0` y
`confidence_source=ConfidenceSource.XML`. La pregunta "¿este ticket tiene CFDI?" se
responde con `uuid_fiscal is not None`, **no** con `confidence_source`: un XML que no es
CFDI cae a la cascada de texto y conserva `origen=xml`, pero no tiene UUID y no puede
contar como factura.

**La deducibilidad es una decision determinista y vive fuera del gate**
(`app/services/deducibilidad_mx.py`). Tres reglas, y ninguna la decide un modelo:
un pago en efectivo (`forma_pago == "01"`) con total **estrictamente mayor** a
`$2,000.00` no es deducible; una gasolina pagada en efectivo no lo es a ningun monto
(primero `ClaveProdServ` con prefijo `151015`, y solo si falta, palabras de combustible en
la descripcion); un ticket sin XML/CFDI queda en `PENDIENTE_FACTURA`, que no es "no
deducible" sino "todavia no se puede afirmar". El borde es exacto: `2000.00` si deduce,
`2000.01` no. Una `forma_pago` ausente **no** se asume efectivo: se dice lo que el papel
sostiene.

**La persistencia y el reporte cierran la cadena.** `ticket_persistence` calcula
`evaluar_deducibilidad(...)` y escribe `uuid_fiscal`, `uso_cfdi`, `metodo_pago_sat`,
`forma_pago_sat` y `estado_deducibilidad` (migracion `0032_cfdi_y_deducibilidad.sql` y su
espejo en `init.sql`, con `CHECK` de estados y dos indices:
`ix_tickets_pendientes_factura`, `ix_tickets_uuid_fiscal`).
`GET /api/v1/reports/pendientes-facturar?periodo=YYYY-MM` devuelve los tickets del periodo
sin XML, con monto e IVA en riesgo, filtrados por `X-Company-ID`; el periodo invalido es
422, no una lista vacia. `TicketResponse` expone los cinco campos para que el front no
tenga que adivinar.

### El escudo del SAT: dos preguntas, dos velocidades, y el gate no hace red
`app/services/sat_validator.py` separa **hechos** de **decision**. Hechos: ¿el RFC del
emisor esta en la lista 69-B (EFOS)? ¿el CFDI sigue vigente? Decision: el gate recibe
`sat_errors` ya calculados y los trata como fallos de validacion. El gate **no** llama a
la red: un timeout dentro de `decide_status` convertiria una caida del SAT en un escaneo
colgado.

- La lista 69-B es local y determinista. `SAT_EFOS_PATH` vacio significa **lista vacia**,
  no "todos son EFOS": un archivo ausente no puede inventar acusaciones.
- El estado del CFDI se consulta con `SAT_CFDI_STATUS_URL` y timeout
  (`SAT_CFDI_STATUS_TIMEOUT`). URL vacia significa **no preguntar**, y el estado queda
  `DESCONOCIDO`, nunca `VIGENTE`.
- `DESCONOCIDO` **no** impide guardar ni conciliar, pero impide `AUTO_APROBADO` en un
  ticket que trae `uuid_fiscal` (`cfdi_status_no_verificado`). En un ticket sin CFDI no
  hay pregunta que hacer y no bloquea.
- Un RFC en 69-B (`rfc_en_lista_69b`) o un CFDI cancelado (`cfdi_cancelado`) es un fallo
  critico: nunca `AUTO_APROBADO`.
- `gate_manual_ticket` **no** recibe `sat_errors` a proposito: una persona que aprueba con
  el papel en la mano es la respuesta, no el automatismo que el escudo detiene.
- `SAT_VALIDACION_HABILITADA=false` apaga el escudo y no bloquea nada. Es una bandera de
  configuracion, no un estado que se deduce de que la lista este vacia.

`ticket_persistence.persistir_extraccion` y `scan_service._actualizar_ticket` calculan el
riesgo **antes** de `gate_ticket` y le pasan `errores_de_validacion(...)`; el segundo
tambien reescribe los campos fiscales y la deducibilidad al releer un archivo.

### El copiloto contable: el modelo redacta, el servidor elige la consulta
`POST /api/v1/ia/consultar` (`app/api/copiloto.py` +
`app/services/copiloto.py`). El modelo **no** escribe SQL y no elige libremente que se
consulta: `elegir_consulta` mapea palabras clave a una lista cerrada (`CONSULTAS`) y cada
consulta lleva `company_id` desde `_condiciones_base`, junto con el filtro de
`ExtractionStatus.RECHAZADO` y el rango de fechas. La empresa sale de `X-Company-ID`, nunca
del cuerpo (`extra="forbid"`); un `company_id` en el JSON es 422.

- El periodo se resuelve en el servidor (`este mes`, `mes pasado`, etc.) y un
  `YYYY-MM` invalido es 422.
- Una pregunta que no se entiende devuelve **200** con `estado="no_entendida"` y la lista
  de lo que si se puede preguntar, no un 422: el cliente no mando un dato invalido, hizo
  una pregunta que el catalogo no cubre.
- Los numeros que el modelo cita se verifican contra los datos calculados con
  `_numeros_de` (la misma normalizacion de `ia_asistida`). Si inventa uno, `estado="descartada"`
  y la respuesta viaja vacia.
- Sin IA o con el modelo caido, `estado="no_disponible"` **conserva los datos calculados**:
  el valor del copiloto no es el texto, es la consulta parametrizada y filtrada.
- Es de solo lectura: `_RUTAS_DE_SOLO_LECTURA` incluye `/api/v1/ia/consultar`, asi que
  `viewer` puede preguntar aunque sea POST. La autoridad sigue siendo el servidor.

Verificacion: `tests/unit/test_cfdi_parser.py`, `tests/unit/test_capture_cfdi.py`,
`tests/unit/test_deducibilidad_mx.py`, `tests/unit/test_sat_validator.py`,
`tests/unit/test_copiloto.py`, `tests/integration/test_copiloto_api.py` y
`tests/integration/test_reporte_pendientes_facturar.py` (**91 pruebas** entre los siete).
La coleccion de Insomnia se regenero con las dos rutas nuevas y ahora tiene **134
peticiones en 23 carpetas** (carpeta nueva: Copiloto).

### El sufijo legal no es basura (MEDIDO 2026-11-01, P0 cerrado)

`_tokens_de` (`capture.py`) quita el sufijo legal (`S.A. DE C.V.`, `S.A.B. DE C.V.`,
`S. DE R.L.`, `S.C.`, `S. en C.`, `A.C.`) **antes** de tokenizar. La puntuación ya se
descartaba, pero un sufijo escrito con puntos dejaba tokens de una sola letra (`s`,
`a`, `c`, `v`) que las reglas de `_nombre_parece_basura` leían como ruido: `OXXO S.A. DE
C.V.` se declaraba "basura" y el comprobante se perdía, mientras que `OXXO SA DE CV`
(sin puntos) sí se aceptaba. Se arreglo con el regex `_RE_SUFICIO_LEGAL` dentro de
`_tokens_de` (input de juicio: lo que sale no se persiste).

Tres casos reales fijados (todos → no basura): `OXXO S.A. DE C.V.`, `WALMART DE MEXICO
S.A.B. DE C.V.`, `GRUPO COMERCIAL DSW S.A. DE C.V.`. Mutación verificada: sin el strip,
los 3 tests nuevos mueren.

### `GET /scan/ia` decía que todo estaba bien con cero modelos instalados
MEDIDO el 2026-10-15: `modelos_instalados: []`, `faltan: []`, `disponible: true`.
Para Ollama el cálculo de `faltan` estaba cortocircuitado con un `pass` y su
`else` —el único que lo hacía— era **código muerto**. Y `disponible` se
calculaba con `instalados is None or not error`, o sea verdadero con la lista
vacía. El endpoint que existe para decir *qué modelo falta* no lo decía, y
`EstadoDeIa` en el front **solo aparece si hay algo que arreglar**.

Consecuencia: las fotos se leían solo con Tesseract y el techo de exactitud
pasaba a ser el del OCR **sin que ninguna pantalla lo dijera**. El síntoma era
"el sistema no lee bien los montos", que es como se lee un modelo ausente.

`disponible` es ahora exactamente `not error`, y eso parece una defensa
redundante hasta que se muta: `and hay_alguno` **no cambia ningún resultado**,
porque la rama de arriba ya pone `error` cuando no hay ningún modelo. Una
defensa que no puede cambiar el veredicto no está defendiendo.

### Un 500 del proveedor se registra sin decir por qué
`raise_for_status()` lanza una excepción que solo lleva la URL. MEDIDO: la
llamada a visión devolvió **500 dos veces seguidas** y el log decía
`Server error '500 Internal Server Error' for url '.../api/chat'`. El 500 de
Ollama puede ser contexto excedido, memoria, o el modelo que no cabe: **el
cuerpo lo dice y el código no**. Sin esa pista lo único que se puede hacer es
repetir a ciegas — y la tercera llamada sí funcionó y devolvió el valor
correcto, sin que nadie supiera por qué las dos anteriores no. Ahora
`_ollama_chat_completion` registra el cuerpo antes de relanzar.

### El informe de cierre ya tiene pantalla: `front/src/pages/Cierre.tsx`
`GET /reports/cierre-mensual` (JSON, el preview) y `.pdf` salen del **mismo objeto** — el backend no recalcula al maquetar (R4). **La restricción del front es que no Rompa eso: la pantalla no suma, no calcula porcentajes y no decide veredictos.** Todo sale del JSON, formateado por `utils/format.ts`; los colores del veredicto se reusan de `utils/spotcheck.ts` (`veredictoMeta`). Si el front tuviera su propia presentación de la exactitud, el contador vería **dos números distintos en la misma pantalla**.

`utils/cierre.ts` traduce y formatea (`lineaEstado`, `lineaExactitud`, `lineaComparativo`, `lineaAdvertencia`) pero **no calcula nada del informe**. Los tres casos que no se pueden maquillar:

- **`exactitud: null` es "no disponible", NUNCA `0%`** (R7). Un cero se lee como "se midió y falló", que el dato no sostiene.
- **`CERRADO_CON_PENDIENTES` no se reporta como "no cierra"**: el periodo **sí** está cerrado en el registro. `cerrado` (hecho) y `puede_cerrarse` (lo que R3 permite afirmar hoy) son preguntas distintas, y por eso el backend devuelve las dos.
- **`advertencia_principal` va arriba del todo** (R2) y **antes** del banner de estado: son dos preguntas —"¿la evidencia alcanza?" y "¿se puede cerrar?"— y un periodo puede cerrar sin evidencia de exactitud.

**El verificador es `front/scripts/verificar_cierre_en_pantalla.tsx`** (`npm run verify:cierre`, 22 comprobaciones, 6 mutaciones verificadas). Monta la pantalla con el **JSON real** de la API y mira **el HTML**, no el retorno de las funciones:

> **MEDIDO: la primera versión daba VERDE con tres defensas quitadas.** Comprobaba `lineaExactitud(r).titulo.includes('Exactitud')` — el objeto, no lo pintado. Tres fallos de clase distinta, los tres corregidos: (1) mirar el retorno en vez del HTML; (2) **un caso que no se ejecuta es un caso sin test** — la rama `exactitud === null` nunca se renderizaba porque solo se cubría `exactitud` presente con sus campos en `null`; (3) **un defecto que depende de la hora no lo caza un test que compara "hoy" contra "hoy"** — `toISOString()` solo falla cerca de medianoche, así que `periodoActual(fecha?)` acepta la fecha y el test pasa el día 1 a las 20:30.
>
> Por eso `Cierre` acepta `informeInicial`: `renderToStaticMarkup` **no corre `useEffect`**, y sin ese parámetro la pantalla se queda en el spinner. MEDIDO: 19 comprobaciones fallaban por eso.

### El `Page` de `App.tsx` estaba duplicado, y ya había divergido
`App.tsx` **redeclareba** `type Page` con su propia lista, que además **no coincidía** con la de `contextos/Navegacion.tsx`: la local incluía `'scan'` en el tipo pero no en el sidebar del `navigation`, y le faltaban las pantallas nuevas. Con `as Page` en cada entrada, eso **no da error de compilación** — `as` es una aserción, no una comprobación — y el síntoma era una pantalla que se podía abrir pero no aparecía en la barra lateral. **Se importa el tipo del contexto y se borró la copia.**

### Qué modelo leyó el comprobante, y por qué se ve en pantalla
`AIResponse.model` existía desde el principio y **se descartaba** en
`ai_extractor`. Ahora viaja entero:

```
AIResponse.model  →  ExtractedInvoice.model_name
  → TicketExtractionResult.model_name  (capture.invoice_to_result)
  → ResumenArchivo.modelo_ia           (scan_service)
  → ScanItemResponse.modelo_ia         (la respuesta)
  → el badge morado en el panel
```

**El campo del proveedor se llama `model_provider` y NO `provider_name`, y no es
capricho:** `provider_name` ya existe y es el **comercio que emitió** el
comprobante. Con el mismo nombre, el segundo campo pisa al primero según el orden
de los argumentos y el ticket sale con `provider_name="ollama"`. No falla — es un
`str` válido — y lo único que se rompe es el nombre del emisor. Lo detectó un
`TypeError` al escribir los tests, que es la versión con suerte de este fallo; en un
`**kwargs` se pierde en silencio.

**Por qué no basta `confidence_source`.** Ese campo dice la **clase** de lector
(`llm`, `ocr`, `pdf_text`, `manual`), no el motor. Dentro de `llm` conviven
motores con tasas de error distintas, así que sin el nombre **un A/B entre modelos
es invisible en el reporte de exactitud**. Es el mismo argumento que hizo falta
para `ResultadoOCR.motor`.

`null` **no** es "no se sabe": es "no hubo modelo que responder" — un PDF con capa de
texto, un OCR que sirvió, o una lectura manual. El panel lo omite, y no es un fallo.

### `GET /api/v1/scan/ia`: configurado ≠ instalado
El mismo patrón que `/scan/ocr`, y por el mismo motivo: *"la IA no funciona"* y
*"la IA está mal configurada"* se ven igual desde afuera y piden acciones
opuestas. Por eso son **dos** preguntas y no un booleano.

**MEDIDO el 2026-10-10 en esta máquina:**

```
.env:      OLLAMA_MODEL=qwen2.5:3b        OLLAMA_VISION_MODEL=moondream
contenedor: moondream:latest             ← y solo este
```

`qwen2.5:3b` **nunca había contestado una sola vez**, y no había forma de saberlo:
`confidence_source` dice `llm` para todos los motores, así que el único síntoma era
un `ConnectionError` en un log que nadie abre.

| | |
|---|---|
| `configurado` | lo que dice la `.env`, sin preguntar a nadie |
| `modelos_instalados` | lo que el proveedor **dice tener**. `null` = "no se pudo preguntar", ≠ `[]` |
| `faltan` | lo configurado y ausente. **No marca error**: configurar un modelo que no hace falta es legítimo |
| `como_instalar` | el `ollama pull` **con el nombre dentro**. Un `pull` sin argumentos es media hora de diagnóstico |

Del lado del front, `EstadoDeIa` **solo aparece si hay algo que arreglar**. Cuando
todo está bien no dice nada, porque un cartel permanente que dice "todo bien" ocupa
sitio y no enseña nada. Y si el endpoint falla, tampoco muestra nada: un estado que
depende de un endpoint y a veces falla ensucia la pantalla con un error que no es
del escaneo.

Verificado con `front/scripts/verificar_modelo_en_pantalla.tsx` (8 comprobaciones,
en `npm run verify`), que monta el componente con datos y mira **el texto que
sale**, no que compile: `tsc` pasa con un `undefined` en pantalla.

> **El proveedor sigue en 0% y no hay arreglo de parser para eso.** El nombre real
> del emisor está al **final** del texto, junto al RFC, y el parser toma las
> primeras 15 líneas — donde el OCR pone ruido de caja (`Pog ae — TAPA`,
> `AAA AI`). Es la pieza de mayor ganancia pendiente. Ver `known-issues.md` §34.

> **Si refactorizas código que estos scripts mutan, actualiza la ruta.**
> `verify_capture_mutations.py` mutaba `app/api/tickets.py`; al mover la
> persistencia a `app/services/ticket_persistence.py` hay que reapuntarlo. Y al
> cambiar el borde de una etiqueta en `parser_service.py` hay que reapuntar el
> patrón, que es texto literal: cambió al arreglar el `SUBTOTAL` con comilla
> tipográfica y el script conta la defensa como no verificada **en silencio**.
> Queda **1 patrón obsoleto, preexistente** ("un documento ilegible se pierde").
> Ver `docs/known-issues.md` §35.

### El `.vscode/` se versiona, y no es inocuo
`settings.json` y `tasks.json` están en el repo; el resto de la carpeta sigue ignorado.
**Un `settings.json` versionado ejecuta cosas:** `terminal.integrated.profiles` redefine la
terminal, `python.analysis.extraPaths` secuestra la resolución de un módulo, `http.proxy`
desvía el tráfico y `security.workspace.trust.enabled: false` apaga la pregunta de confianza.
Son *declaraciones*, no scripts, así que un review se las pasa por alto.

Lo que se calla son **dos reglas, y solo dos**: `reportMissingImports` (las dependencias viven
en la imagen de Docker) y `reportArgumentType` (los 164 avisos son el artefacto `Column[X]`
de SQLAlchemy 2.0). La segunda deja de cazar un `float` donde va un `Decimal`, que es el bug
que estas mismas reglas prohiben; la red que lo cubre es el criterio A6 del contrato, un test
que corre en los 673 y no solo con el editor abierto. **No añadas una tercera sin medirla.**

Dos detalles que no son detalles:
- **Si `git status` no lista `.vscode/settings.json`, no lo arregles con `git add -f`.** Eso
  funciona una vez y el siguiente `git add .` lo pierde. La causa es `~/.gitignore_global` con
  `.vscode/` (la carpeta) en vez de `.vscode/*` (el contenido): git no baja a un directorio
  excluido, así que la `!` del repo es letra muerta. `test_git_no_lo_ignora` lo detecta.
- **Toda regla silenciada necesita su comentario pegado a la línea.** Sin eso, callar una regla
  es un cambio de una línea que nadie cuestiona.

### Verificación contra Postgres real
SQLite no es Postgres: ignora FKs por omisión, acepta `BYTEA` de 12 MB sin quejarse,
e ignora los índices `postgresql_where`. Un test verde sobre SQLite no dice nada de esas tres cosas.

**Y tampoco de los TRIGGERS.** SQLite no tiene triggers de `BEFORE INSERT` con lógica de
negocio, así que `trg_movimientos_no_negativo` —la defensa que impide que el inventario
quede en negativo— es invisible para la suite. Por eso `verify_postgres_inventario.py`
existe, y por eso la comprobación de stock insuficiente está **también** en Python
(`registrar_movimiento`): no como reemplazo del trigger, sino para que el 409 diga
"hay 6 y pediste restar 10" en vez de dejar que reviente el `INSERT`.

**El otro modo de fallo es al revés: una defensa presente y no probada.** El trigger de
stock negativo *funcionaba* y aun así no defendía, porque contaba `AJUSTE` como resta y su
`SUM` ignoraba el signo. Nadie lo notaba porque la única vía que escribía en el kardex era
`confirmar_compra`, y esa produce `ENTRADA` solamente: el `ELSE` del trigger no se
ejecutaba nunca. Documentado en `docs/known-issues.md` §26, con la medición.

```bash
python3 scripts/verify_postgres_capture.py
python3 scripts/verify_postgres_documentos.py
python3 scripts/verify_postgres_auth.py
python3 scripts/verify_postgres_gate.py
python3 scripts/verify_postgres_reconciliation.py
python3 scripts/verify_postgres_spot_check.py
python3 scripts/verify_postgres_inventario.py
```

Desde dentro del contenedor, que es donde está la red de Postgres:

```bash
docker compose exec expense-api python scripts/verify_postgres_inventario.py \
  --base-url "postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@postgres-reconciler:5432/expense_db"
```

El puerto `5432`, no `5434`: el `5434` es el mapeo al **host**, y desde el contenedor
Postgres se llama por su nombre de servicio. Por eso el script no trae la URL buena por
omisión y el mensaje de error lo dice.

---

## Las defensas son una puerta de CI, y el Escáner cuenta duplicados

`scripts/verificar_todas_las_mutaciones.py` descubre por glob los 25
`scripts/verify_*_mutations.py` y los corre **en secuencial**: cada verificador
escribe el archivo original, corre los tests y lo restaura. Los tres nuevos de
esta ronda incluyen uno de front, que muta `auth.ts` y corre
`npm run verify:sesion`; no por eso deja de ser la misma puerta. Falla por código
de salida o por marcas de mutación no aplicada (`NO PROBADA`, `OBSOLETA`). Añadir un verificador nuevo
entra en la corrida sin tocar listas. La misma puerta se llama con
`make verificar-defensas` y en `.github/workflows/defensas.yml` (push/PR).

Un verificador desactualizado es deuda, no verde: en la línea base de 22, tres
estaban en rojo por patrones movidos, no por defensas rotas. Dos mutaciones que
no podían cambiar el veredicto (la entrada repetida de `tickets_router` y la
comprobación de empresa ya cubierta por la guardia global) se retiraron o se
aislaron del guardia en el test en vez de contarse como verificadas.

`GET /scan/stats` expone `archivos_duplicados` **desde `por_estado[DUPLICADO]`**,
la misma consulta que ya usa la pantalla. `PanelStats` lo muestra al lado de
Con error y Sin ticket. El estado, no la acción del feed: un OMITIDO por falta
de empresa también sale con `accion="OMITIDO"` y no es una copia.

---

## Paginación, orden y catálogo de cuentas (2026-11-28)

Diez filas por petición. `POR_PAGINA` vive en `front/src/components/ui.tsx` y lo usa la paginación compartida; el front pide siempre `skip=pagina*10&limit=10` y lee el total de `X-Total-Count`. El total lo calcula el servidor con **la misma cláusula WHERE** que la consulta paginada: contar lo que vino en la página diría «1 de 1» aunque hubiera 200 filas. `app/main.py` expone el header, o el navegador lo descarta.

El orden **no se hace en el navegador**: ordenar la página actual deja el resto en otro orden. La columna y la dirección viajan en la URL y `app/core/orden.py` las resuelve con un mapa explícito por endpoint, antes de `OFFSET/LIMIT`. Una columna o dirección desconocida da **422**, no se pega al SQL. Hoy cubre `GET /tickets/`, `GET /tipos-gasto` y `GET /bank-transactions/`; las demás tablas siguen con su contrato anterior y no deben anunciarse como paginadas hasta tener el mismo par.

`Categorias.tsx` es el mantenedor del catálogo `tipos_gasto` y solo lo ofrecen `owner`/`admin`. `POST`/`PATCH` del catálogo cuentan como `ADMINISTRAR` en la guardia (`app/core/deps.py`): un `operator` puede crear tickets y elegir una cuenta, pero no inventar la clasificación. Asignar una cuenta a un ticket sigue siendo `EDITAR`.

`tickets.tipo_gasto_id` es la verdad; `tickets.category` es la etiqueta copiada que leen los reportes viejos. En alta y `PATCH` el router resuelve el ID **dentro de la empresa activa**, exige que esté activo y escribe `category = tipo.clave`. Mandar `null` desclasifica y limpia la etiqueta; mandar texto inventado o un ID ajeno no puede contradecir la fila. El buscador del desplegable filtra por `nombre`/`clave` en la BD (`q`) en vez de traer el catálogo entero al navegador, y la opción ya asignada se conserva aunque no aparezca en esa búsqueda.

Los encabezados de `Table` son `bg-slate-100` con borde y texto `slate-700`: suficiente contraste para distinguirlos del cuerpo sin el bloque oscuro que rompía la paleta.

**Las acciones de una fila son botones con color, no palabras sueltas.** `Editar` y `Dar de baja` estaban en `variant="ghost"` (`bg-transparent`, texto gris): dentro de una columna de acciones eso deja dos textos que se leen como un dato más de la fila y no dicen cuál cambia el registro y cuál lo retira. Ahora usan las variantes que ya existían en `Button` —`edit` (ámbar) y `danger` (rojo)— y lo mismo en `Tickets.tsx` para `Editar`. **El color no se elige en la pantalla: lo decide `components/BotonAccion.tsx`** (`VARIANTE_DE_ACCION`), igual que los roles viven en `permisos.ts`; `Editar`/`Corregir` → ámbar, `Eliminar`/`Dar de baja`/`Anular`/`Descartar` → rojo, `Activar`/`Reactivar` → verde, `Cancelar` → gris. `npm run verify:acciones` mide el HTML del mapa **y** recorre el fuente para que ninguna pantalla vuelva a pintar una de esas acciones con `<Button>` y su color a mano — que es cómo el mismo "Anular" salía gris en una fila y rojo en su modal. La baja solo se ofrece sobre una cuenta sin gastos ni productos, porque retirarla dejaría un cierre apuntando a una cuenta cerrada. `npm run verify:categorias` monta la pantalla con `itemsIniciales`/`totalInicial` (el mismo patrón que `Mantenimiento` y `Cierre`: `renderToStaticMarkup` no corre `useEffect`) y mira **las etiquetas renderizadas**: que sean `<button>` y que lleven `bg-amber-500` / `bg-red-600`. Revertir cualquiera a `ghost` lo mata, comprobado.

Verificación: `tests/integration/test_paginacion_tickets.py` (6), `tests/integration/test_tipos_gasto_api.py` (19), `npm run build`, `npm run verify:categorias` (9), `npm run verify` y `make insomnia-check` (122 peticiones, 20 carpetas). Suite completa: **2112 passed, 1 skipped**.

---

## Estados de cuenta: catálogo, preview firmado y firma humana

Los movimientos bancarios ya no se importan como texto suelto. `bancos` es global (nombre único + alias) y `cuentas_bancarias` es por empresa, con baja lógica; la lectura vive en `app/services/estado_cuenta_service.py` y los endpoints en `app/api/estados_cuenta.py` y `app/api/bancos.py`, ambos con `empresa_activa` a nivel de router.

**Antes de parsear se responde quién emite el estado y de qué cuenta es.** Banco no registrado/inactivo, varios bancos en la cabecera, o cuenta ajena al banco/empresa → `400` y ninguna fila escrita. El banco se mira solo en `CABECERA_LINEAS`: un concepto que diga `BBVA` en la fila 200 no identifica el documento. Los dígitos se comparan por línea y con bordes, para que los 10 dígitos de una cuenta dentro de un folio de 20 no sean coincidencia fuerte.

**El servidor propone; la persona elige y firma.** Coincidencia fuerte es número completo o CLABE; débil es últimos 4. Con varios candidatos el preview devuelve el primero con `seleccion_requerida=true`; elegir otro vuelve a pedir preview con `cuenta_id` y se firma un token nuevo. `POST /confirmar` **no acepta `cuenta_id`**: cuenta, fuente, confianza, hash e índices salen del preview token HMAC (30 min) atado a la empresa. Últimos 4 exige `cuenta_confirmada=true`. Una fila corregida pierde `confianza` y lleva `revisada_por` del token.

**Minimización.** El PDF se lee local (`pdfplumber`/Tesseract, sin IA remota); ni la respuesta ni el catálogo devuelven número completo ni CLABE, solo máscaras; no se devuelve `raw_text`. La pantalla `BankTransactions.tsx` muestra los candidatos, permite excluir filas marcadas para revisión y corregir fecha/importe/concepto/referencia antes de confirmar. No hay saldo bancario: el cruce sigue siendo por monto y fecha.

**El catálogo se corrige desde la pantalla, y el número de cuenta también.** Antes `BankTransactions.tsx` solo registraba bancos y cuentas: un typo en el número obligaba a crear otra cuenta y dejar la vieja apuntando a los movimientos ya importados. Ahora cada fila de banco y de cuenta lleva `Editar` (ámbar), `Dar de baja` (rojo) o `Reactivar` (verde) con `BotonAccion`, y el mismo modal registra y edita. `PATCH /bancos/cuentas/{id}` acepta `numero_cuenta` y **recalcula `ultimos4`** en el servicio: es lo que el lector compara contra el documento cuando no viene el número completo, así que dejar el viejo produce una cuenta con dos identidades que ya no coincide con nada. `banco_id` **no** es corregible (mover una cuenta de banco es registrar otra), y un número ya registrado en la empresa responde `409`, no un 500 de la restricción única. El formulario de edición deja el número y la CLABE en blanco a propósito —el servidor solo devuelve máscaras— y "dejar en blanco" significa conservar, no borrar. `GET /bancos?incluir_inactivos=true` y `GET /bancos/cuentas?incluir_inactivas=true` se piden con `true` para que una baja se pueda deshacer sin tocar la base.

Verificación: `tests/unit/test_estado_cuenta.py` (19), `tests/integration/test_estados_cuenta_api.py` (22), `npm run build`, `npm run verify` y `make insomnia-check`. La colección se regeneró: **132 peticiones en 22 carpetas** (dos nuevas: Bancos y cuentas, Estados de cuenta); las rutas nuevas no piden `X-Contrasena-Actual`, así que `RUTAS_CON_CONTRASENA` no cambió. La restricción única de cuenta está en el modelo **y** en `init.sql`/migración: sin ella SQLite aceptaba duplicados que Postgres rechaza.

**MEDIDO el 2026-11-29: registrar una cuenta daba 422 y no se veía por qué.** El `<select>` de banco no tenía opción vacía: el estado arrancaba en `''`, el navegador mostraba el primer banco como elegido y el formulario se enviaba con `banco_id=''` — `uuid_parsing`, longitud 0. Y el `catch` pintaba el mensaje en el banner de la página, **detrás del overlay `z-50` del modal**: el operador veía el modal sin cambio y la consola sola. Dos defensas, porque una no basta: (1) opción vacía `Seleccione un banco` **antes** de los bancos, con `required` en el `<select>`; (2) `validarCuenta()` dice los cuatro 422 del schema antes de gastar la petición, y `AvisoErrorDelModal` pinta el error **dentro** del formulario. El servidor sigue siendo la autoridad: el front solo evita un viaje que ya sabe que va a fallar. Verificación: `npm run verify:bancos` (17 comprobaciones sobre el HTML del formulario real, no sobre el retorno de una función) y `scripts/verify_mantenedor_bancos_mutations.py` (7 mutaciones, las 7 mueren, tres de ellas sobre la edición: exigir el número que no se puede precargar, mover la cuenta de banco y perder el "vacío conserva" — la de `required` sobrevivió hasta que se miró solo el fragmento del `<select>`, porque los `Input` también llevan `required`).

**MEDIDO el 2026-11-29 con `Estado de cuenta (3).pdf` de descargas.** El `400` decía que no reconocía al banco aunque el papel sí es Banamex: `MiCuenta` en la línea 5 y `Banamex` en la **36**, y la ventana vieja miraba solo 30. El emisor se lee ahora en `BANCO_CABECERA_LINEAS = 50` (`cabecera_para_banco`); la cuenta sigue en `CABECERA_LINEAS = 30`, porque un precio suelto `5,634` en la letra pequeña no puede volverse últimos 4. El error pasó a la pregunta correcta: el documento nombra la cuenta terminada en `8849` (CLABE `8496`) y la registrada termina en `5634` — hay que registrar esa cuenta antes de leer el estado. Verificación: `scripts/verify_estado_cuenta_mutations.py` (4 mutaciones, las 4 mueren; la cuarta es que corregir el número deje los últimos 4 viejos).

---

## Reglas que NO se rompen

Cada una tiene test que muere si la quitas. Están aquí por una razón concreta, no por
costumbre — el porqué está en el comentario junto al código.

1. **La confianza alta nunca compensa un check roto.**
   `decide_status()` evalúa los checks *antes* que la confianza (`confidence_gate.py:170-188`).
   Un 0.99 sobre aritmética imposible va a revisión, no a auto-aprobado.

2. **El gate escribe después del `model_dump()`.**
   En `create_ticket` / `_persist_extracted`, los campos del veredicto van **explícitos después
   de `**data.model_dump()`**. Además `TicketBase` usa `extra='ignore'`.
   Las dos capas son necesarias: `extra='ignore'` evita el `TypeError` por argumento duplicado,
   el orden es la barrera conceptual. Cliente puede mandar `confidence`/`extraction_status`: se ignoran.

3. **Un PDF con texto no toca el modelo.** Y ahora además: **el `file_type` del
   cliente no elige la ruta de lectura.** El formato sale de los bytes
   (`app/core/archivo_real.py`, lista cerrada de firmas) y lo declarado solo se
   acepta si coincide. Antes, mandar `file_type=image` con un PDF lo mandaba a
   visión y devolvía `confidence_source=llm`, que es el origen con el que agrupa
   el reporte de exactitud. **No lo vuelvas a usar como selector de cascada.**
   `docs/known-issues.md` §17 tiene la medición.
   Si las reglas devuelven algo útil (`provider_name` real y `total > 0`), se devuelve eso y no
   se llama al LLM. Mutación: `verify_capture_mutations.py:36-48`.

4. **El OCR tiene su propia tabla de confianza, más baja.** `CONFIANZA_POR_CAMPOS_OCR`.
    El OCR cambia caracteres sin avisar: `1,100.00` sale `l,l00.00`, y para un
    regex `1,1OO.OO` es un total tan válido como el otro. Solo la combinación
    completa (RFC **y** subtotal **y** fecha) auto-aprueba, y solo si
    `subtotal + IVA == total` cuadra. **`ConfidenceSource.OCR` es un valor
    aparte, no una variante de `LLM`**: el reporte agrupa por origen, y mezclar
    dos readers da un número que no describe a ninguno.

5. **La ruta de la carpeta se configura; no se pide.** `TICKETS_INPUT_DIR` es la
    única ruta que el escáner conoce. No hay endpoint, ni parámetro, ni campo en
    el body que acepte una carpeta, y no debe haberlos nunca:
    `POST /scan {"folder_path": "/"}` sería lectura arbitraria del disco. La
    contención se comprueba con `is_relative_to` **después** de `resolve()`,
    porque un symlink a `/etc` no tiene un solo `..` en el texto.

6. **La idempotencia del escáner usa `scan_files`, no `tickets.source_hash`.**
    `source_hash` deduplica por contenido y no puede contestar "¿este archivo ya
    se miró?". Sin `relative_path` + `content_hash` + `attempts`, cada corrida
    vuelve a gastar OCR en los mismos archivos.

7. **Un ticket con `reviewed_at` no se sobreescribe automáticamente.** Ni con
    `reprocesar=True`. El único camino que lo hace es
    `POST /scan/files/{id}/reprocess`, que es explícito. Perder trabajo humano en
    silencio es peor que no reprocesar.

8. **El idempotente es `(company_id, source_hash)`, no `source_hash`.**
   El SHA-256 no lleva empresa dentro: el mismo comprobante en dos empresas es legítimo.
   Índice único parcial `WHERE source_hash IS NOT NULL`.

9. **El usuario se re-consulta en la BD en cada request.**
   `get_current_user` no confía en los claims. Desactivar una cuenta surte efecto inmediato,
   no en 8 horas cuando caduca el token.

10. **El rate limit va *antes* de gastar scrypt.**
   Si no, el bloqueo se vuelve amplificador de DoS.

11. **En XLSX solo `forzar_texto`; el apóstrofo es para CSV.**
   `neutralizar_formula` mete `'` que Excel consume pero **se ve** en la celda. En XLSX
   `forzar_texto` pone `data_type = "s"` y nada más.

12. **Allowlist de encodings, no denylist.**
   `ENCODINGS_PERMITIDOS = {utf-8, latin-1, cp1252, iso-8859-1}`. utf-7 → XSS, zlib/bz2 → bomba.

13. **El `content_type` que se sirve no es el que declaró el cliente.**
   `content_type_servible()` aplica lista cerrada de 7 tipos; el resto es
   `application/octet-stream`. `text/html` y `image/svg+xml` excluidos a propósito.

14. **La aritmética del documento se comprueba antes que RFC y fecha.**
    Es el único check que no depende de nada externo; si va después, un total malformado
    cortocircuita la validación. Y ahora con **dos** sumas posibles: `subtotal + IVA == total`
    y, si el comprobante trae IEPS, `subtotal + IVA + IEPS == total`. Ver *El impuesto es de la
    partida*.

15. **Una relectura escribe lo que leyó, también cuando no leyó nada.**
    `_actualizar_ticket` ponía la fecha solo `if extracted.expense_date is not None`, y
    eso dejaba una fila que se contradice: `date_missing` en `validation_errors` con
    `2021-08-15` de una lectura vieja. Ahora usa la misma convención provisional del
    alta (`extracted.expense_date or date.today()`), con su `date_missing` al lado. No se
    puede conservar la fecha anterior: si la hubiera puesto una persona, el ticket
    tendría `reviewed_at` y no habría llegado aquí (regla 7).

16. **`SECRET_KEY` con entropía inventada: >= 32 caracteres, y sin comodines.**
    Además, `CORS_ORIGINS` **no admite `"*"`**: con `allow_credentials=True`, Starlette
    refleja cualquier origen y eso deja que cualquier sitio web lea la API con la
    sesión del navegador (`config.py:_revisa_el_cors` aborta el arranque).
    Lo que **no** hay es revocación de tokens: uno robado vive 8 horas.

17. **scrypt con los parámetros de OWASP, y los del hash, no los del módulo.**
    `N=2**17, r=8, p=1`. El `2**14` que había antes **con `p=1` no estaba** en la lista
    de la guía (2\*\*14 solo aparece con p=5). El formato lleva sus propios parámetros y
    `_VERSION_HASH` no sube al cambiar N, o los hashes viejos dejan de validar y todos
    los usuarios reciben "contraseña incorrecta" por una contraseña correcta.
    `maxmem` se calcula con `_maxmem_para(n, r)`: con una constante, subir N rompe todos
    los logins a la vez.

18. **El comprobante digitalizado NO SE ALTERA: se apila.**
    `PUT /tickets/{id}/documento` hace `INSERT` de una versión nueva con
    `reemplaza_a` apuntando a la anterior, y **no borra nada**. El vigente es el
    de mayor `version`. `actor` y `motivo` son obligatorios desde la segunda
    versión, en el servicio **y en la base**
    (`ck_ticket_documents_*`). Un trigger de Postgres prohíbe `UPDATE` siempre y
    `DELETE` mientras el ticket exista: la regla es del motor, no del código, y
    por eso vale también para un `psql`. La excepción es la cascada —borrar el
    gasto borra su papel— y se comprueba mirando si el ticket padre sigue
    existiendo.
    Antes esto era `DELETE` + `INSERT` sin dejar ni hash anterior, ni autor, ni
    fecha: la evidencia se podía borrar en silencio.

19. **La fecha del comprobante se lee junto al folio, no en cualquier línea.**
    `_fecha_del_comprobante`. Una fecha suelta puede ser el vencimiento de un cupón
    (`TUS PUNTOS VENCEN: 31/10/2026`), y una fecha equivocada que pasa los checks
    (`date_in_future` no objectiona a octubre siendo septiembre) mete el gasto en otro
    mes. Sin marca de comprobante (folio, nota, `#`, `No:`) no se lee. OJO: esto **no**
    defiende contra los años mal leídos — eso es `date_in_future` del gate —; defiende
    contra que la fecha del documento sea la de otra cosa.

20. **El signo del kardex es `SALIDA` resta y nada más.**
    `TipoMovimiento.suma_stock` es la única fuente de verdad; `stock_de()` la consulta y el
    trigger de Postgres la replica en SQL. Antes **no coincidían** —el trigger restaba
    `AJUSTE` y su `SUM` ignoraba el signo— y la consecuencia medida era que una `SALIDA`
    que dejaba el stock en **-1 pasaba el trigger**. Era inerte porque solo
    `confirmar_compra` escribía en el kardex, y esa produce `ENTRADA` solamente.
    Ver *El signo del kardex* arriba y `verify_postgres_inventario.py`.

21. **Una `ENTRADA` del kardex solo viene de `confirmar_compra`, o de un `AJUSTE`.**
    `registrar_movimiento` rechaza con 409 cualquier otra. Sin ese `if` existiría una vía
    que suma stock sin compra, sin línea y sin que nadie mirara el papel, y
    `compras.ticket_id` UNIQUE dejaría de garantizar que el inventario solo refleja
    compras de verdad.

22. **Un `PATCH` usa `exclude_unset`, nunca `exclude_none`.**
    Es la diferencia entre "no lo mandaron" y "lo mandaron en `null`". Con `exclude_none`,
    un `PATCH {"nombre": "x"}` sobre un producto **borraría su precio** y el 200
    llegaría igual: la respuesta dice que se guardó y el dato desapareció. En
    `ProductoUpdate`, `UsuarioUpdate`, `AccountingMappingUpdate`.

23. **Quien firma sale del token, nunca del cuerpo.**
    `confirmada_por`, `producto_asignado_por`, `revisado_por`, `actor` y `cerrado_por`
    salen de `UsuarioActual`. Aceptarlos en el body sería
    una puerta para firmar la entrada al inventario, la conciliación o el cierre de
    **otra** empresa — y `AGENTS.md` ya advierte que no hay multi-tenancy. Los schemas de
    escritura usan `extra="forbid"` para que un cliente que reenvíe la fila entera reciba
    un 422 con el nombre del campo en vez de un 200 que finge haberlo guardado.

24. **Dar de baja ≠ borrar, en `productos` y en `users`.**
    En los dos, el `DELETE` borraría evidencia: `productos` porque
    `movimientos_inventario.producto_id` tiene `ON DELETE CASCADE` (se lleva el historial
    y `stock_de` deja de poder responder por él), `users` porque `is_active` es lo que
    `get_current_user` comprueba **en cada petición** y una baja tiene que surtir efecto
    inmediato sin borrar la fila. La firma (`confirmada_por`, `revisado_por`,
    `cerrado_por`) es texto y no FK por lo mismo: tiene que sobrevivir a la baja.

---

## La tabla `auditoria` no sabía quién hizo nada

**MEDIDO.** `auditoria` era la única tabla del proyecto que no podía responder
*quién* hizo cada cosa, que es la única pregunta para la que existe. El resto
del proyecto sí: hay cinco columnas que guardan quién firmó (`confirmada_por`,
`revisado_por`, `cerrado_por`, `authorizado_por`, `reviewed_by`), todas
pobladas, y la **regla 23** de este archivo dice que quien firma sale del token,
nunca del cuerpo. La tabla genérica era la única que no lo sabía.

Tres defectos, cada uno con su consecuencia:

| Defecto | Qué pasaba |
|---|---|
| `usuario_id=None` **hardcodeado** en `registrar_auditoria` | Los 6 helpers recibían `usuario_id` como parámetro y lo enterraban en `detalles={'usuario': ...}` como texto. La columna quedaba `NULL` siempre. |
| `rol=ticket.perfil if hasattr(ticket, 'perfil')` | `tickets` **no tiene columna `perfil`** (solo `users`), así que `hasattr` era siempre `False`. El rol salía `None` en todas las llamadas. |
| 4 llamadas con `accion='update_ticket'` | La creación, la corrección, la aprobación y el cambio de papel compartían el mismo nombre. El rastro no distinguía qué pasó. |

Y un cuarto que no era de datos sino de diseño: **`registrar_logout_auditoria`,
`registrar_update_auditoria`, `registrar_delete_auditoria`,
`registrar_error_sistema_auditoria`, `registrar_perfil_usuario` y
`registrar_digitalizacion_auditoria` tenían 0 callers.** El módulo prometía
*"todas las operaciones del sistema"* y registraba dos. Código muerto que
parece cobertura.

### Lo que se arreglo

1. **`usuario_id` va en la firma** de `registrar_auditoria`, como parámetro
   keyword-only `db` para que los tests puedan inyectar la sesión de SQLite.
2. **Las 4 llamadas de `tickets.py` dicen qué pasó**: `crear_ticket`,
   `revisar_ticket`, `actualizar_documento`, `actualizar_ticket`. Sale del
   token (`usuario: UsuarioActual`), no del cuerpo.
3. **Login, logout e intento fallido conectados** en `auth.py`. Tres tipos de
   fallo: usuario no existe, contraseña mala, cuenta inactiva.
4. **El escáner registra cada archivo** con `registrar_digitalizacion_auditoria`
   (o `digitalizar_sin_ticket` si no produjo ticket).
5. **`except` → `logger.exception`** en vez de `print`. La auditoría no tumba
   la operación, pero el fallo queda dicho.
6. **`registrar_perfil_usuario` escribe una fila, no dos**, con
   `perfil_anterior` capturado **antes** del cambio. Antes escribía dos y la
   segunda releía el perfil ya mutado: `perfil_anterior: "admin",
   perfil_nuevo: "admin"` cuando lo que pasó fue de `admin` a `digitalizador`.
7. **`Auditoria.id` usa `BigInteger().with_variant(Integer, "sqlite")`**:
   SQLite no soporta `autoincrement` en `BigInteger` y los tests reventaban con
   `NOT NULL constraint failed: auditoria.id`.

`tests/unit/test_auditoria.py`, 11 tests. Cada uno **muere** si alguien revierte
el arreglo correspondiente.

### Los helpers aceptan `db` opcional, y por qué

`registrar_auditoria` y todos sus helpers aceptan `db: Optional[AsyncSession]`
como parámetro keyword-only. En producción la función abre su propia sesión
(`AsyncSessionLocal`), que es lo correcto porque el llamador no tiene una
sesión que pasar. En tests, se inyecta `db_session` para que la escritura caiga
en el SQLite en memoria. Sin ese parámetro, los tests se conectan a Postgres
real y revientan con `Connect call failed ('127.0.0.1', 5432)`.

---

## Trampas verificadas

Estas no son opiniones: se comprobaron leyendo el código. Morar en ellas cuesta tiempo real.

- **Orden de rutas en FastAPI importa y el primer match gana.**
  En `tickets.py` las rutas literales (`/review-queue`, `/spot-check`, `/accuracy`) van
  **antes** de `/{ticket_id}`. En `reconciliations.py`, `GET /{reconciliation_id}` va al
  **final**, después de `/mappings` y `/export/*`, con un comentario que lo explica.
  En `app/api/scans.py` las literales (`/stats`, `/config`, `/ocr`) van antes de
  `/files/{file_id}`, y `test_stats_no_choquea_con_files_por_id` lo comprueba con
  una llamada real, no leyendo el código.
  Al añadir una ruta literal nueva, declárala **antes** de cualquier placeholder.
  Solo colisionan las de **un solo segmento** (`/mappings`), no las de dos o más
  (`/export/excel`, `/mappings/{id}`). Ya se rompió una vez: `docs/known-issues.md` §1.

- **El texto del OCR tiene que conservar las líneas.** `image_to_data` devuelve los
  números de bloque/párrafo/línea; si se ignoran y se une cada palabra con un salto
  de línea, el parser no encuentra nada (los regex están anclados a `label: valor` en
  una línea) y el ticket sale **vacío con la confianza más alta de la cascada**. Es
  el fallo más caro de este trabajo y no se manifiesta como error.

- **El encabezado de conceptos no es el proveedor.** En tres CFDI reales el
  tablero mostraba `ClaveProd Cant Unidad Descripción P. Unitario Importe` como
  proveedor principal: la primera línea traía la razón social seguida de
  "FACTURA ELECTRÓNICA (CFDI 4.0)" y se descartaba entera por el boilerplate.
  `parser_service.py` poda el sufijo del tipo de documento antes de decidir y
  descarta la fila de encabezados por su forma completa. `top_proveedores` solo
  lee `provider_name`: un proveedor mal leído se ve en Inicio, no en la cola.
  Ver `docs/known-issues.md` §58.

- **El logo roto gana sobre el artículo leído.** En un ticket de Bodega Aurrera
  el OCR devolvió `“odegaAurrera AN` (sin la B) y más abajo `PANA C`. El logo no
  pasaba los filtros de nombre y el artículo sí, por tener tres mayúsculas: el
  gasto se atribuía a un producto. `parser_service.py` busca las marcas impresas
  **antes** que el candidato genérico, y rechaza los fragmentos de una palabra
  larga seguida de una sola letra. No se inventa la sucursal ni se corrige el
  texto: solo se nombra la cadena que el papel sostiene. Verificación:
  `tests/unit/test_parser_service.py::TestLaMarcaImpresaGanaSobreElArticulo` y
  `scripts/verify_proveedor_marca_mutations.py` (4 mutaciones, 4 mueren).

- **El piso de caracteres del OCR es 60, no 120.** Un comprobante mínimo real
  (proveedor, RFC, fecha, subtotal, IVA, total) son 112 caracteres; con 120 se
  rechazaban tickets válidos y cada foto iba a vision a pagar un modelo.

- **Ninguna fecha `AAAA/MM/DD` se leía.** El parser reconocía `DD/MM/YYYY` y
  `AAAA-MM-DD`, no `AAAA/MM/DD`, que es como los tickets de autocomERCio en México
  imprimen la fecha. Corregido en `parser_service.py`.

- **`pytesseract` no es el binario.** Es el envoltorio de Python. Sin
  `tesseract-ocr` del sistema, `OCR_ENABLED=true` falla por cada foto en vez de al
  arrancar. El Dockerfile instala el binario **y** `tesseract-ocr-spa` en la misma
  capa, y `GET /scan/ocr` reporta el motivo exacto.

- **Nada de OCR se importa al arrancar.** `easyocr` arrastra torch (~2 GB). La app
  tiene que poder arrancar para poder *decir* que no hay Tesseract.

- **El router del escáner es `app/api/scans.py`, no `scan.py`.** El repo nombra
  los routers en plural y los schemas en singular; con `scan.py` en los dos, era el
  único nombre que no seguía la convención. `app/core/archivo_real.py` lo escribió
  `feature/informe-cierre-mensual` y lo amplió esta rama: hay **un solo** archivo y
  **un solo** test, no dos copias.

- **La persistencia vive en `services/ticket_persistence.py`,** y
  `app/api/tickets.py:_persist_extracted` es una delegación. El escáner la necesita
  y no puede importar de un router sin invertir la capa.

- **El frontend ofrece los dos caminos, y se elige con un botón explícito.**
  "Aceptar y verificar con IA" → `extract-and-create`, que corre el gate de verdad y puede
  entrar al muestreo; "Revisar y corregir" → el formulario editable, que se guarda como
  `MANUAL` con `confidence=NULL`. Ver `Tickets.tsx:363-390` y `Tickets.tsx:400-406`.
  **No lo unifiques en un solo camino:** si una persona corrige a la IA, el resultado ya no
  es lectura automática, y contarlo como automatismo infla la exactitud medida con datos que
  el sistema no leyó solo.
  Se elige por **clic**, no comparando el formulario contra la extracción: un diff de
  strings se rompe por cosas que no son corrección (`"4094.80"` contra `"4094.8"`, una fecha
  con otro formato, un RFC con espacios).

- **`app/modules/expenses/` se borró.** Era código muerto **y** roto: su router no estaba en
  `api_router.py`, `crud.py:136` referenciaba `SourceType.AUTO` (que no existe en el enum) y
  `pipeline.py` usaba `select`/`and_` sin importar. Encima su `batch_upload` aceptaba un
  `folder_path` del cliente y hacía `Path().glob()` — lectura arbitraria de directorios.
  No lo resucites: la lectura por PDF con OCR y visión ya la hace `capture.capture_ticket`,
  que es la ruta montada y la que tiene las mutaciones que dies si algo se quita.
  La lección está en `docs/known-issues.md` §3: **un módulo muerto no se arregla, se borra o
  se declara muerto.** Arreglado, parece montable, y montarlo abre la puerta que por eso
  estaba muerto.

- **El feed del escaneo lleva el encabezado del ticket, y eso no es una copia.**
  `scan_registry.procesados[]` lleva `proveedor`, `rfc`, `fecha`, `subtotal`,
  `iva`, `ieps`, `lineas` (un **conteo**) y `validation_errors`, todo leído de la
  **fila** y no de la lectura cruda. La fila, y no el `TicketExtractionResult`, por
  la misma razón que `ScanItemResponse.datos`: si el gate mandó la lectura a revisión,
  el feed tiene que mostrar los números **que produjo** al lado del veredicto que
  los rechazó. Mandarlos sueltos los vuelve afirmables, que es lo que el gate se
  niega a hacer.
  **`lineas` es `None` y no `0` cuando el papel no trae partidas:** la ruta OCR nunca
  las trae (`registrar_compra` devuelve `None` sin error, es el caso normal), y `0`
  afirmaría algo que nadie midió. **Y el conteo, no la lista:** `MAX_PROCESADOS` es 60
  y un ticket de supermercado trae 28 partidas.
  El `date` lo cubre `_json_safe` junto con los `Decimal`, y **eso es lo que
  revienta si se quita**: un `date` crudo lanza `TypeError` en el `json.dumps` de
  `a_dict()`, o sea en el SERIALIZADO, que es donde parece un fallo de red y no del
  feed. Mutaciones: `tests/unit/test_feed_del_ticket.py`.
  Del lado del front, `front/scripts/verificar_panel_progreso.tsx` renderiza el panel
  con el feed real y mira **el texto que sale**, no que compile: `tsc` pasa con un
  `undefined` en pantalla. Va en `npm run verify` — ojo, ese comando **hoy falla por
  otra cosa**, ver `docs/known-issues.md` §33.
  **Un duplicado no es un `OMITIDO` cualquiera, aunque se reporte con
  `accion="OMITIDO"`.** El hecho está en `scan_files.status == DUPLICADO`; un
  OMITIDO por falta de empresa también sale `OMITIDO` y no es una copia. Derivar
  `es_duplicado` de la acción pintaba las copias como "omitido" y los omitidos
  reales como copias. El feed lleva ahora `detalle` con la **ruta del archivo
  original** y `Corrida.duplicados` cuenta las copias aparte de `con_ticket` y
  `con_error`: una copia no crea gasto, no falló y no se volvió a leer. El contador
  se incrementa al escribir el feed, antes del recorte de `MAX_PROCESADOS`, para
  que cuente duplicados de la corrida y no filas visibles. El importe de esa fila
  sigue siendo del **ticket original**, no de una lectura nueva, por eso va con
  "no crea ticket ni suma gasto". **El guardia de archivado mira `status`, no
  `accion`**: con `accion="OMITIDO"` la copia entraba en el retiro de la entrada y
  el motivo de bandeja sobrescribía la ruta del original. Ver
  `docs/known-issues.md` §31.bis.

- **El código del motivo del gate se muestra en inglés, a propósito.**
  `total_not_positive`, `subtotal_plus_tax_mismatch`: son los mismos strings que
  están en `validation_errors`, en los logs y en `tickets`. Traducirlos los haría
  imposibles de buscar, y un motivo que no se puede buscar hay que aprenderlo de nuevo
  cada vez que el gate crece. La explicación en español va **al lado**, no en vez.
  **Y un código sin glosario se muestra tal cual:** un switch silencioso miente
  cuando el backend crece, y es peor que ver `algo_nuevo_del_gate`.

- **`POST /api/v1/scan/reset` borra lo digitalizado, y tiene CUATRO cerrojos.**
  Para dejar la base limpia y volver a probar el escaneo. **Apagado por omisión**
  (`TICKETS_SCAN_RESET_HABILITADO=false`): con el flag apagado el endpoint **da
  404**, no 403. No borra `users`, ni `companies`, ni `productos`.
  **Los cuatro, en el orden en que se ejecutan:** el flag (404) → la contraseña
  (`UsuarioVerificado`, 401) → la frase `BORRAR_YA` (422) → **si hay un ticket con
  `reviewed_at` o una compra `PROCESADO`, 409 y no borra nada**. El último es el
  que protege lo irrepetible: todo lo demás es una lectura automática y se puede
  volver a hacer.
  **El flag es una DEPENDENCIA (`_reset_permitido`), no un `if` en el handler.** No
  es estilo: FastAPI evalúa las dependencias **antes** que el cuerpo, así que un
  `if` al principio del handler es el **tercer** cerrojo en ejecutarse y devuelve
  401 — que **confirma que la ruta existe** — en vez del 404 que no dice nada. Y
  **poner el parámetro primero tampoco lo arregla**: FastAPI no garantiza el orden
  entre un `Annotated` y un `Depends` suelto; dentro de una misma dependencia sí.
  **Y el orden de los `DELETE` depende de un trigger**: `tickets` antes que
  `ticket_documents`, porque el papel es append-only mientras su ticket exista.
  `tests/unit/test_scan_reset.py`, 29 tests y 5 mutaciones. Ver §36.

- **La barra `FlujoGuiado` NO puede ponerme ✓ con 0 propios pendientes.**
  Los tres pasos (Digitalizar → Registrar → Conciliar) están en el dashboard, y
  los números salen del **mismo** `DashboardResponse` que el resto de la pantalla
  (`por_estado`, `cola_revision`, `por_estado_conciliacion`) — **no hay endpoint
  nuevo**, porque dos consultas que cuentan lo mismo son dos verdades.
  **El orden del chequeo importa:** si hay tickets sin confirmar, Conciliar está
  **bloqueado** aunque su propio contador diga `0`. La primera versión hacía al
  revés (`if !registradas && paso.pendientes > 0`) y pintaba **✓ verde sobre un
  paso en el que no se puede trabajar**. Solo se vio **mirando la pantalla**; el
  test de texto pasaba porque buscaba la palomita *después* de la palabra
  "Conciliar" y en el HTML va antes.
  **Y el `<ol>` lleva `list-none`:** sin él el navegador pinta sus propios
  "1. 2. 3." al margen y el badge los repite, y se leen seis pasos.
  `front/scripts/verificar_flujo_guiado.tsx` (26 comprobaciones, 1 mutación
  verificada). Ver §37.

- **`npm run verify` del front NO es una puerta fiable — 🟠 abierto.**
  `verify_login.ts` tiene una etapa `contraLaApiReal()` que hace login contra
  `http://localhost:8000` y **falla siempre** (`Correo o contraseña incorrectos`),
  porque no hay credenciales válidas. Comprobado con `git stash`: es preexistente.
  Lo que sí sirve de puerta es `npm run build` (corre `tsc`) y
  `verificar_panel_progreso.tsx` aislado. Ver `docs/known-issues.md` §33.

- **Una línea de ahorro NO es el total, y el filtro va en DOS sitios.**
  `AHORRO_EN_LINEA_RE` saca del bucle de importes las líneas que hablan de ahorro
  o descuento, porque en el papel de DSW el sistema leía **`119.97` —el precio ya
  descontado— como total**, y de ahí salía un `subtotal_plus_tax_mismatch` sobre
  dos números que no eran los del comprobante.
  **El `continue` en el bucle principal NO basta:** el **fallback del final
  reescanea `lines` completas** buscando `total|importe`, y con el filtro solo en
  el bucle DSW seguía leyendo `119.97` por esa puerta. Medido: fue lo que pasó en la
  primera implementación, y por eso hay un test que prueba **solo** el fallback.
  El filtro es del bucle de IMPORTES y va **después** de la primera pasada, que es
  la que elige el proveedor: un comercio llamado `AHORRO EXPRESS` tiene que
  conservar su nombre.
  **Y el arreglo sí sube la exactitud, medida con `medir_precision_ocr.py`:** el
  total pasó de 60% a **80%** y el subtotal de 20% a **60%**. No lo reviertas
  "para recuperar el importe" del DSW: el `119.97` era el precio ya descontado y
  el total correcto sale de otra línea del papel. Ver §34.

- **El total lo declara la etiqueta `Total`, y gana la lectura MÁS COMPLETA.**
  MEDIDO el 2026-10-15 en `IMG_4398.heic`, con el texto del OCR de verdad:

  ```
  Total $ 193.65 =                    <- la etiqueta CON su importe
  oe Nenta total 5 © 19S Be           <- ruido de caja del OCR
  Total despues del ahorro $ 193 65   <- filtrada por AHORRO_EN_LINEA_RE
  ```

  El sistema guardaba **`total 5.00`** y el papel dice `193.65`. **Y no era que
  no supiera leer `Total $`**: con el ruido **antes** de la línea buena, el mismo
  texto daba `193.65`. Las seis formas de la etiqueta (`Total $ 193.65`,
  `Total $193.65`, `TOTAL $ 193.65`, `Total$: 193.65`, `Total $ 1,100.50`,
  `Total $ 51,50`) se leen bien; lo que perdía la lectura buena era que
  competían **por posición** y ganaba la última coincidencia.
  El criterio ahora es `_fuerza_de_un_importe`: **un importe con centavos no se
  deja pisar por un entero suelto**, que en un comprobante mexicano es mucho más
  probable que un trozo partido (`51 .50`) o un código entrecortado (`19S`).
  **El desempate entre candidatos de la MISMA fuerza NO cambió** (gana el
  último, como siempre): cambiar las dos variables en el mismo commit haría
  imposible atribuir el efecto de ninguna.
  Mutaciones en `verify_capture_mutations.py`, las tres mueren.

- **Los modelos se instalan solos al hacer `make up`, y los tres bugs que costó.**
  Servicio `modelos` en `docker-compose.yml` + `scripts/instalar_modelos.sh`. La API depende de él con `service_completed_successfully`, no con `service_started`: aquí no vale "empezó", vale "terminó de bajar lo que estaba declarado".
  1. **Sin `networks`, el servicio no resuelve `ollama`.** Compose mete un servicio sin `networks` en la red **por defecto**, que no es `expense_network`. El síntoma es el peor para diagnosticar: el script dice *"Ollama no respondió"* y la respuesta es que sí responde — lo que no responde es que no está en su red.
  2. **Los modelos llegan por `env_file`, nunca por `${OLLAMA_MODEL}`.** MEDIDO: con interpolación bajó `moondream` mientras la app usaba `qwen2.5:3b`, porque Compose resuelve `${VAR}` **primero del shell y después de la `.env`**, y en esta máquina el shell tiene `OLLAMA_MODEL=moondream` exportado. Dos servicios leyendo la "misma" variable con reglas distintas, y el que no gana es invisible.
  3. **`set -e` + `&&` destruyó la comprobación de "ya está".** `[ -z "$x" ] && continue` dentro de un `while` en una tubería: cada `&&` que evalúa a falso devuelve 1, `set -e` sale del subshell en la primera línea. La segunda versión tenía la lógica al revés. **Las dos se veían igual: `make up` bajaba 3.2 GB en cada corrida.** Por eso: `for` en vez de tubería, `if` en vez de `&&`, y el nombre de la función dice qué significa el 0.
  El script **sale con 0 aunque no pueda descargar**: la app sin modelo escanea igual con OCR, y un `pull` fallido por red no puede dejar sin sistema a alguien que solo quiere escanear.
  `tests/unit/test_instalar_modelos.py`, 10 tests, con un `ollama` falso en el PATH — sin red y sin 3 GB.

- **`OLLAMA_MODEL=moondream` es el modelo equivocado para este trabajo.** Está en la `.env` desde antes de que existiera la cascada por reglas, y el propio `.env` lo describe: *"moondream (no lee comprobantes)"*. Es un modelo de ~1.8B para **describir** imágenes; lo que hace falta es **extraer campos**. Cambiado a `qwen2.5:3b`, que es el que el proyecto declaraba antes (`AGENTS.md` lo cita) y el hermano de texto del de visión que sí lee comprobantes. **Lo que no se afirma:** que lea mejor un PDF. No hay ningún PDF rotulado todavía, así que no se puede medir; lo que sí se sabe es que `moondream` estaba documentado como inadecuado. Para volver: `OLLAMA_MODEL=moondream`.

- **`docker compose restart` NO relee el `.env`.** MEDIDO: tras cambiar `OLLAMA_MODEL` en el `.env`, `restart` dejó el contenedor con la variable vieja y la app siguió viendo `moondream`. Compose mete `env_file` en el **entorno del contenedor** al crearlo, y `os.environ` gana sobre el archivo que la app lee. **Hay que recrear**: `docker compose up -d --force-recreate <servicio>`. Lo que sí funciona con `restart` son las variables **nuevas**, que no estaban en el entorno del contenedor.

- **Los avisos del front tienen que decir qué se ve afectado, no algo genérico.** MEDIDO: con `qwen2.5vl:3b` instalado y `moondream` (el de **texto**) ausente, el cartel decía *"Mientras falte, esos comprobantes caen a la lectura por reglas o se quedan en la cola"*. Es **falso**: las fotos las leía el modelo de visión. `EstadoDeIa` distingue ahora texto de visión y dice qué pasa en cada caso. Un aviso que dice una cosa que no está pasando entrena a ignorarlo, y el día que diga la verdad nadie lo va a leer.

- **El 504 de `POST /scan` NO es lentitud: es que nginx se rinde antes.**
  MEDIDO el 2026-10-16. nginx tiene `proxy_read_timeout 300s` en `location /api/` (subido a 1800 s), y con `IMAGENES_VISION_PRIMERO` **una foto tarda 7 a 9 minutos**: los ~2300 tokens que ocupa la imagen al entrar se evaluan **en serie, y eso es CPU**. Con 300 s el POST moría en *todas* las corridas.
  Lo grave no es el corte: es que **el trabajo sí se hacía**. El front hacía `setError(...)` en el `catch` y apagaba el canal de progreso: decía *"No se pudo escanear"* con los tickets ya guardados. Un error que dice que no pasó algo que sí pasó hace que el operador repita la corrida y **duplique los tickets**.
  Ahora el `catch` **no apaga el canal**: sigue consultando `GET /scan/runs` hasta que la corrida diga `terminada`, y avisa *"la conexión se cortó pero el escaneo sigue"*. El timeout de nginx es red de seguridad, no el mecanismo.

- **El tiempo de leer una foto es CPU, no modelo.** MEDIDO el 2026-10-16, la misma foto (`IMG_4409`): **567 s con `cpus: 4.0` → 215 s con `cpus: 6.0`**, mismo resultado (`279.93`). La VM tiene 8 CPUs y `ollama` estaba limitado a 4: la mitad ociosa mientras la foto esperaba. **A 8 no mejora**: se pelea con `expense-api` (también pide 4) y la suma no cabe en las 8 de la VM. Seis es donde añadir CPU deja de pagar.
  Antes de comprar un modelo más grande, sube la CPU: es **más rápido y sin coste de exactitud**.

- **`Sub-Total` NO es un total, y el guardia viejo no lo veía.**
  El guardia comparaba contra la palabra `"subtotal"` y en `Sub-Total: 500.00`
  hay un guion en medio, así que **la línea no se excluía**. El patrón de total sí
  la aceptaba (su borde es `(?:^|[^\w])` y el guion no es carácter de palabra):
  el subtotal entraba como candidato y competía con el total real. No se notaba
  porque ganaba la última coincidencia y el total real va después; al cambiar
  el desempate por la fuerza del importe quedó a la vista, y
  `Sub-Total: 500.00` + `Total: 580.00` devolvía `500.00`.
  Lo arregla `_es_linea_de_subtotal`, que normaliza guion, espacio y guion bajo.
  **Un guardia que deja pasar la mitad de las formas que se supone que filtra no
  es un guardia.**

- **La medición no puede comerse fotos en silencio — es lo peor que puede hacer.**
  MEDIDO el 2026-10-15: la verdad nombra `IMG_4398.HEIC` y el archivo en disco es
  `IMG_4398.heic`, y el filtro era `f.name in verdad`, **exacto**. Esa foto no se
  medía y no se decía nada: el script reportaba el resto con la misma seguridad.
  No es un número malo, es **menos datos de los que creías**, y la foto perdida
  era justo la del defecto que se estaba mirando.
  `selecciona_fotos()` (`scripts/medir_precision_ocr.py`) compara en minúsculas y
  **devuelve también las rotuladas que no tienen foto**, para que se impriman. El
  A/B usa esa misma función, no una copia: dos copias de la selección son dos
  reglas que divergen, y esta ya había divergido una vez.
  **La caché del A/B corre el OCR solo de las que faltan.** Antes `if CACHE.exists():
  return cache` hacía que **una foto nueva nunca se midiera**, que es el modo de
  fallo opuesto y igual de silencioso: agregar evidencia era la única forma de
  no tenerla.
  Lo fijo `tests/unit/test_medir_precision_ocr.py`, con el caso real.

- **El borde de las etiquetas acepta puntuación, pero NO cualquier carácter.**
  `(?:^|\s)` → `(?:^|[^\w])`. El OCR pone ruido de caja delante de cada etiqueta
  (`“SUBTOTAL 108.31`), y con el borde viejo ese subtotal **no se leía** aunque
  estuviera a la vista: la exactitud del subtotal era 20%. Con el nuevo, 40%.
  **No lo relajes a `r"sub..."` a secas**: `XSUBTOTAL 108.31` entraría como
  subtotal, que es inventar un número. Esa mutación está en
  `verify_capture_mutations.py` y en `test_parser_ahorro_y_bordes.py`.

- **`analitica.py` y `hallazgos.py` son servicios, no routers.** No aparecer en
  `api_router.py` es lo correcto: se invocan desde `app/api/dashboard.py:52` y
  `dashboard.py:368`, y ese router sí está montado. Lo que sí conviene verificar es lo
  contrario — que un módulo de `services/` tenga a alguien que lo llame.
  `VendorNormalizer` era el contraejemplo (instanciado en `ai_client.py`, con un
  único caller en el `pipeline.py` muerto): los dos se borraron junto con
  `rapidfuzz`. No lo resucites para "arreglar" el dashboard de proveedores.

- **No hay multi-tenancy en `get_current_user`, pero sí hay scoping por empresa.**
  El token no lleva `company_id`: la pertenencia se lee de `usuarios_empresas` en cada
  petición. La guardia global rechaza el `company_id` declarado que no es el activo
  (409), y tickets, movimientos bancarios y conciliaciones buscan el id **dentro**
  de la empresa (`_ticket_en_empresa`, `_movimiento_en_empresa`,
  `_conciliacion_en_empresa`, `_mapeo_en_empresa`); un id ajeno da 404. Las listas,
  colas y el reporte de exactitud filtran por la misma empresa. Lo que queda abierto
  es la compatibilidad: una cuenta **sin membresías** ve todo (es el backfill de
  `0022`, no un permiso nuevo), y los routers que no piden `EmpresaVisible`
  —inventario, reportes, exportaciones— se apoyan en la guardia global en vez de
  en una búsqueda por recurso. Para multiusuario real hay que cerrar esos dos
  puntos, no relajar la guardia. Ver `docs/known-issues.md` §4.

- **`/usuarios` sigue teniendo endpoints antiguos que no miran el rol por empresa.**
  `PATCH /usuarios/{id}` y `POST /usuarios/{id}/contrasena` comprometen a otra cuenta y
  siguen pidiendo solo token + `X-Contrasena-Actual`, sin `requiere_rol`: se conservaron
  para no romper su contrato ni sus pruebas. Lo que sí acota el daño es que la última
  cuenta activa no se puede dar de baja (409) y que cambiar la clave ajena exige conocer
  la clave de esa cuenta. La autoridad nueva —roles por empresa, reset administrativo y
  menú— vive en las rutas de Mantenimiento y en `front/src/permisos.ts`, leídas de la BD
  en cada petición. No mezcles las dos familias: añadir `requiere_rol` a las antiguas es
  un cambio de contrato, no una mejora local. Ver `docs/known-issues.md` §28.

- **Cambiar la contraseña pide DOS contraseñas, y son distintas.** El header
  `X-Contrasena-Actual` es la de *quien llama* (prueba que no hay un token robado); el
  `contrasena_actual` del cuerpo es la de *la cuenta que se cambia* (prueba que sabes la
  de esa cuenta). Con una sola, un atacante con un token robado rotaría la clave de
  cualquiera y el dueño ya no podría recuperarla. Cambiar la contraseña revoca las
  **sesiones conocidas**, pero un token emitido y nunca usado no se puede nombrar:
  sigue vivo hasta `exp` (`SECRET_KEY`, regla 16).

- **`get_current_user_verificado` se declara con `Depends(get_current_user)`, no llamando
  a `_usuario_del_token`.** Los overrides de dependencia reemplazan por *dependencia*, no
  por nombre de función: si se llamara al helper directo, `tests/conftest.py` no podría
  alcanzar estos endpoints sin un token real, y serían los únicos no probables de todo el
  repo. Con `Depends`, el override llega y la comprobación de la contraseña sigue siendo
  real — el test puede decir "el token vale" sin decir "la contraseña vale".

- **`REVIEW_CONFIDENCE = 0.60` es decorativo.** Las dos ramas producen `REQUIERE_REVISION`;
  solo cambia la etiqueta en `reasons`.

- **`text` no está en el enum `SourceType`.** `file_type=text` funciona en la cascada pero al
  persistir cae al fallback y se guarda como `source_type="image"`.

- **La normalización de proveedor no existe.** `VendorNormalizer` se borró con el
  `pipeline.py` muerto y `rapidfuzz` salió de `requirements.txt`. «Oxxo», «OXXO» y
  «OXXO EXPRESS» siguen siendo tres proveedores en el dashboard: si se decide
  agruparlos, es trabajo nuevo en la ruta viva con su test, no resucitar código
  muerto. Ver `docs/known-issues.md` §12.

- **Se extraen 12 campos que se tiran.** `invoice_number`, `invoice_series`, `currency`,
  `exchange_rate`, `payment_method`, `items` + 6 más se piden al modelo, se parsean a `Decimal`
  y se descartan. Peor: el export CONTPAQI los manda con **valores inventados**
  (`export_service.py:310-327`): `"TipoCambio": "1.0000"`, `"MetodoPago": "PUE"`.
  Un comprobante en USD sale con tipo de cambio 1.0000 sin marca de error.

- **Campos con coste silencioso.** `invoice.raw_text` se recorta a 20 000 chars (12 000 cabeza
  + 8 000 cola, con marca `[… N caracteres omitidos …]` para que el truncado sea buscable).
  Al modelo se le mandan 8 000 chars. Imágenes se acotan por **lado largo** a
  `MAX_LADO_VISION` (2000 px) antes de visión — **no** por ancho, que era el bug
  medido el 2026-10-13: una foto de comprobante es vertical y quedaba en
  `1600×3422`, con el papel ocupando menos del 12% del cuadro y ~7000 tokens de
  los que el modelo pagaba igual. Ver *La imagen que va al modelo*.

- **El fallo al guardar el documento no tumba la captura.** `guardar_documento` usa un
  SAVEPOINT y devuelve `False`. El ticket sobrevive sin su comprobante.

- **`db/init.sql` y los modelos divergen, y el test verde no lo ve.** La suite
  construye el esquema **desde los modelos** (`conftest.py`), nunca desde
  `init.sql` — que solo corre una vez, con el volumen vacío. Los dos archivos
  pueden estar "bien" por separado.

  **Encontrado y cerrado:** `tickets.ieps_amount`, `compra_items.iva_linea` y
  `compra_items.ieps_linea` (de la migración `0012`) faltaban en `init.sql`, y
  `ticket_persistence.py:114` escribe `ieps_amount` en cada INSERT: base nueva →
  `column does not exist` → 500 por comprobante, ticket perdido.
  **Ya no puede volver en silencio:** `tests/unit/test_init_sql_espeja_los_modelos.py`.

  > Si añades una columna: **la migración Y el `init.sql`, o nada.** Y si
  > escribes un test que la verifique, verifica la **declaración** (`ADD COLUMN` o
  > la columna dentro de un `CREATE TABLE`), no el nombre. Los tres intentos
  > anteriores fallaron por esto y están escritos en el propio archivo.

- **Siguen abiertas dos divergencias del mismo tipo**: `bank_transactions.company_id`
  es nullable en `init.sql:126` y `NOT NULL` en `models/bank_transaction.py:24`;
  y el índice de `users.email` es funcional (`lower(email)`) en el DDL y de
  columna cruda en el modelo. La del email **es correcta**: el funcional es el que
  vale, porque el login normaliza a minúsculas antes de buscar.

- **Hay tres `.env` y sólo uno se versiona.** `.env.example` es la plantilla (versionada, sin
  valores de secreto); `.env` lleva **sólo configuración** (IA, rutas, OCR, CORS, `email`) y
  `.env.local` (`chmod 600`) lleva **los dos secretos**: `SECRET_KEY` y `POSTGRES_PASSWORD`, y
  gana sobre `.env`. `config.py` lee los dos en ese orden; `docker-compose.yml` los declara en
  `env_file:` (que sí inyecta variables al contenedor) **y** los pasa con `--env-file` en todas
  las recetas (que es lo único que interpola `${...}`). Antes `config.py` leía sólo el de
  configuración y `uvicorn` local firmaba con una clave distinta a la del contenedor ("la sesión
  se cae, pero sólo cuando depuro en local").

  **Eran cuatro, se fusionaron en dos y ahora son tres por responsabilidad.** Con cuatro
  archivos sin explicar cuál era cuál, la clave acababa en dos sitios y la contraseña en tres:
  no por descuido, sino porque nadie sabía quién ganaba. `.env.dev` ya no existe. La contraseña
  se llama `POSTGRES_PASSWORD` de extremo a extremo; `password_inicial` es sólo un alias que
  compose inyecta a la API en tiempo de ejecución para que `app/main.py` siembre el admin sin
  leer un segundo secreto escrito. `${POSTGRES_PASSWORD:?...}` es el chequeo de arranque: falla
  antes de crear contenedores y nombra el archivo que falta.

  Los dos secretos siguen fuera de `.env`, y por un motivo concreto: con la `SECRET_KEY` se
  firman tokens válidos sin pasar por el login, y con `POSTGRES_PASSWORD` se entra a la base.
  Compartir la configuración de IA no debe compartir ninguno de los dos.

  **La regla que sobrevive a las tres disposiciones, y es más estrecha: la contraseña no se
  duplica.** La `DATABASE_URL` de `.env` va **sin contraseña, aunque `POSTGRES_PASSWORD` esté en
  `.env.local`**. La sola línea que arma una URL con contraseña es la de `docker-compose.yml`,
  por interpolación de `${POSTGRES_PASSWORD:?...}`. Dentro de Docker la de `.env` no se usa:
  `environment:` pisa siempre a `env_file:`. Fuera de Docker sí se usa, y ahí la rellenas tú.
  `TestLaPlantillaDeLosEnv` lo hace cumplir, porque `.gitignore` y `git status` no delatan nada
  de esto. `TestLosEnvFileDelArranque` comprueba la otra mitad: los dos `--env-file` en CADA
  comando de la receta (no en un comentario) y `.env.local` en `env_file:` de la API, que es
  cómo llega la `SECRET_KEY` al contenedor.

  Lo que **ya no** se puede afirmar es "el archivo de configuración no lleva secretos" para
  defender los secretos: ahora son dos archivos separados. Defiéndelo como "`.env` no lleva
  valores de `SECRET_KEY`, `POSTGRES_PASSWORD` ni `password_inicial`, y `.env.local` no lleva
  configuración".

  **`.env.example` es la plantilla COMPLETA (57 claves) y la puerta es de solo lectura.**
  Estandarizar no puede significar copiar la plantilla sobre los archivos locales: eso borraría
  la configuración de la máquina (`OLLAMA_BASE_URL`, `TICKETS_SCAN_RESET_HABILITADO`, las rutas)
  y los secretos. Los tres secretos se **nombran** en la plantilla como comentario sin valor;
  el valor real solo vive en `.env.local`. El inventario no se escribe a mano: `scripts/verificar_env.py`
  lo deriva de los campos de `Settings`, de las `${VAR}` / `$$VAR` de Compose y de las claves que
  el código lee con `os.getenv` (`email`, `password_inicial`, `AGENT_OLLAMA_MODEL`). Lee el
  fuente de `config.py` en vez de importarlo para correr con cualquier `python3`, sin
  `pydantic-settings`. `make env-check` solo lee y reporta missing, duplicados, secretos mal
  puestos y `DATABASE_URL` con contraseña; `make env-init` crea archivos ausentes con
  `open("x")` y `chmod 600` —si ya existen, dice `ya existe; no tocado`. Ninguna de las dos
  recetas borra ni sobrescribe. `env-check` responde también **quién levanta los contenedores**,
  y lo comprueba en las recetas y en `env_file:` de Compose, no en un comentario: `.env.example`
  no lo lee nadie; `.env` y `.env.local` van juntos en los dos `--env-file` (interpolan `${...}`)
  y en `env_file:` (inyectan variables al contenedor). Quitar cualquiera de las dos mitades es
  error, no preferencia. Verificación: `tests/unit/test_verificar_env.py` (15), incluido el test
  de que `revisar()` no cambia los bytes de `.env` ni de `.env.local`.

- **El puerto de Ollama publicado es 11435.** En esta máquina hay un Ollama nativo en
  `127.0.0.1:11434` y publicar el mismo puerto en loopback no arranca. La app habla con
  Ollama por la red interna (`OLLAMA_BASE_URL=http://ollama:11434`).

- **Los puertos van en `127.0.0.1:`.** Sin el prefijo, Docker publica en `0.0.0.0` y la base
  de datos con su contraseña queda al alcance de la red local.

---

## La ruta viva de IA usa `OllamaVisionClient.chat_completion`

`ai_client` es un `OllamaVisionClient`, no un `AIClient`. `AIExtractor` llama a
`chat_completion` y espera un `AIResponse`; antes ese metodo no existia y con
`AI_ENABLED=true` la cascada moria con `AttributeError` sin llegar a Ollama. El
mismo cliente lleva `_provider = AIProvider.OLLAMA` (si no, el extractor pide
`gpt-4o` a Ollama) y lee base_url/modelo de `settings` al construirse
(`localhost:11434` no es el proveedor dentro del contenedor). Ver
`docs/known-issues.md` sobre el defecto medido el 2026-11-27. No resucites
`extract_receipt_data` como ruta de captura: no tiene llamadores y devuelve un
dict, no el `AIResponse` que consume `_parse_ai_response`.

Y ojo con la relacion escondida: mientras el cliente estuvo roto, la regla 3
("un PDF con texto no toca el modelo") la cumplia el `AttributeError`. Al
arreglarlo, `ESCALAR_A_IA_SIN_LINEAS=false` tiene que estar en `.env` y en
`.env.example`, o los PDF con texto salen como `llm` y falsean la medicion.

## IA asistida: la IA propone, el codigo verifica, la persona decide

`GET /api/v1/ia-asistida/tickets/{ticket_id}/explicacion` (router nuevo en
`app/api/ia_asistida.py`, servicio en `app/services/ia_asistida.py`). Es la
primera superficie de IA asistida y es **de solo lectura**: no escribe en la
base, no aprueba tickets, no corrige campos y no cambia el gate. La bandera
`IA_ASISTIDA_HABILITADA` nace en `false` en `.env` y `.env.example`; con ella
apagada no se construye ni se llama al cliente.

**Al modelo solo se le pasan los datos del ticket, nunca `raw_text` ni el id.**
`datos_verificables()` arma una lista corta: comercio, RFC, folio, fecha,
subtotal, IVA, IEPS, total, estado de la lectura y sus motivos. La evidencia
cruda contiene folios y numeros sueltos que el modelo podria citar como si
fueran importes, y el id es un UUID que nadie le pidió que repitiera.

**La unica comprobacion que el codigo puede hacer sin volver a preguntar es que
los numeros citados esten en la entrada.** `_numeros_de()` normaliza decimal y
miles antes de comparar (`1,234.50` y `1234.50` son el mismo numero). Si el
texto cita algo que no estaba —incluso un centavo distinto— el estado es
`descartada`, la explicacion viaja **vacia** y el motivo nombra el numero. Un
explicador que inventa un total es peor que un explicador que no responde.

Los tres estados son `disponible` · `descartada` · `no_disponible`. Los dos
ultimos nunca traen texto. Un fallo del proveedor se reporta como
`no_disponible` con un mensaje generico: el cuerpo puede tener rutas internas y
no se filtra al cliente. La ruta hereda `PROTEGIDOS` a nivel de router (un GET
cuenta como lectura, asi que `viewer` puede usarla) y busca el ticket **dentro**
de la empresa resuelta por `EmpresaVisible`: un id ajeno da 404, no 403.

Verificacion: `tests/unit/test_ia_asistida.py` (9),
`tests/integration/test_ia_asistida_api.py` (4) y
`scripts/verify_ia_asistida_mutations.py` (6 mutaciones, 6 mueren). La coleccion
de Insomnia se regenero con la ruta nueva (122 peticiones, 20 carpetas).

---

## Convenciones

- Comentarios y documentación en **español**, sin tildes en el código (sí en los .md).
- Todo importe es `Decimal`, nunca `float`.
- `model_dump()` no `dict()`; `ConfigDict` no clase `Config` interna.
- `UUID(as_uuid=True)` + `uuid.uuid4()` para IDs generados en Python.
- `back_populates` en los dos lados de toda relación.
- La lógica de negocio va en `app/services/`, los routers son adaptadores finos sin lógica.
- El `user_id` de quién firmó un veredicto se guarda. No lo elimines al refactorizar:
    es lo que hace auditable un muestreo.

---

## Antes de dar por terminada una tarea

```bash
python3 -m pytest tests/ -q
# y si tocaste una defensa:
python3 scripts/verify_<area>_mutations.py
```

Si cambiaste el esquema, la API, el pipeline o el gate, actualiza **este archivo** y
`docs/known-issues.md` en el mismo commit. La documentación que no se actualiza con el
código es peor que no tenerla.
