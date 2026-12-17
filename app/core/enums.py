"""Enums compartidos del dominio de tickets.

Centralizados aqui para que modelo, schema, API y servicios usen las mismas
cadenas. Si cada capa define su propia constante, el filtro de la cola de
revision deja de encontrar registros silenciosamente.
"""

from enum import Enum


class ExtractionStatus(str, Enum):
    """Estado del ciclo de vida de un ticket.

    AUTO_APROBADO  -> la IA lo leyo con confianza alta y las validaciones de
                      consistencia pasaron. Entra directo a conciliacion.
    REQUIERE_REVISION -> legible pero con confianza media o una validacion
                      fallida. Va a la cola de revision humana.
    PENDIENTE      -> no se pudo extraer nada confiable. Cola de pendientes.
    APROBADO       -> revisado y confirmado por un humano.
    RECHAZADO      -> revisado y descartado (documento ilegible/duplicado).
    """

    AUTO_APROBADO = "AUTO_APROBADO"
    REQUIERE_REVISION = "REQUIERE_REVISION"
    PENDIENTE = "PENDIENTE"
    APROBADO = "APROBADO"
    RECHAZADO = "RECHAZADO"

    @property
    def is_open(self) -> bool:
        """Estados que aun requieren accion de una persona."""
        return self in OPEN_STATUSES


# Estados que aparecen en la cola de revision. Se declara antes de la clase por
# el `is_open` de arriba; es la lista de verdad y las demas se derivan de ella.
OPEN_STATUSES = (
    ExtractionStatus.REQUIERE_REVISION,
    ExtractionStatus.PENDIENTE,
)


class EstadoAutorizacion(str, Enum):
    """Si una persona autorizo el gasto. Y NO es lo mismo que haberlo leido bien.

    ## POR QUE NO VA EN `ExtractionStatus`

    `ExtractionStatus` responde **"como se leyo el papel"**. `AUTO_APROBADO`
    significa que el automatismo se responsabiliza de la lectura, y eso no es que
    alguien haya autorizado el gasto: no lo miro nadie. Meter la autorizacion ahi
    seria afirmar que un gasto que leyo solo una maquina quedo autorizado por
    alguien, y sobre todo haria que el cierre de mes no pudiera distinguir las dos
    cosas, que es justo lo que el cierre tiene que poder decir.

    Son tres maquinas de estado ya, y por eso este archivo las mantiene juntas y
    separadas:

    | enum | pregunta |
    |---|---|
    | `ExtractionStatus` | como se leyo el papel |
    | `MatchStatus` | si cuadra con el banco |
    | `EstadoAutorizacion` | si una persona lo autorizo |

    ## POR QUE `RECHAZADA` EXIGE MOTIVO

    Porque "no" sin razon no es un dato: es una queja. Un rechazo sin motivo no se
    puede aprender ni corregir, y la constraint de la base
    (`ck_tickets_autorizacion_firmada`) lo prohibe igual que el codigo, para que
    un `UPDATE` a mano tampoco lo salte.
    """

    PENDIENTE = "PENDIENTE"
    APROBADA = "APROBADA"
    RECHAZADA = "RECHAZADA"

    @property
    def abierta(self) -> bool:
        """Estados que todavia necesitan que alguien decida."""
        return self is EstadoAutorizacion.PENDIENTE


# Los que bloquean el cierre de un mes: un gasto autorizado y uno rechazado ya
# tienen una decision; uno pendiente no la tiene.
ESTADOS_DE_AUTORIZACION_DECIDIDOS = (
    EstadoAutorizacion.APROBADA,
    EstadoAutorizacion.RECHAZADA,
)


class EstadoDeducibilidad(str, Enum):
    """Si el gasto se puede deducir ante el SAT, segun el comprobante.

    Es una cuarta pregunta, distinta de las tres de arriba:

    | enum | pregunta |
    |---|---|
    | `ExtractionStatus` | como se leyo el papel |
    | `MatchStatus` | si cuadra con el banco |
    | `EstadoAutorizacion` | si una persona lo autorizo |
    | `EstadoDeducibilidad` | si el SAT acepta el gasto |

    `PENDIENTE_FACTURA` no es un "no": es un "todavia no se puede responder".
    Un ticket de caja chica sin CFDI puede acabar siendo deducible si el
    proveedor emite la factura despues; decir `NO_DEDUCIBLE` ahi cerraria una
    puerta que sigue abierta. La lista de pendientes es justamente la que
    permite pedir esas facturas a tiempo.
    """

    DEDUCIBLE = "DEDUCIBLE"
    NO_DEDUCIBLE = "NO_DEDUCIBLE"
    PENDIENTE_FACTURA = "PENDIENTE_FACTURA"


class ConfidenceSource(str, Enum):
    """De donde salio el dato, para auditar que tan confiable es."""

    MANUAL = "manual"       # tecleo humano, no hay confianza que medir
    LLM = "llm"              # modelo de vision/LLM
    RULES = "rules"          # parser deterministico por regex
    LLM_VALIDATED = "llm_validated"  # LLM que ademas paso validacion de consistencia
    PDF_TEXT = "pdf_text"    # texto extraido de PDF digital (sin IA)
    OCR = "ocr"              # OCR local sobre la foto, y reglas sobre su texto
    XML = "xml"              # texto (CFDI) leido de un XML digital, sin OCR ni IA

    # OCR es un valor aparte y no una variante de `LLM` por una razon concreta:
    # el reporte de exactitud agrupa por `confidence_source`. Si una foto leida
    # por OCR se guardara como `llm`, su acierto se sumaria al del modelo y la
    # cuenta "que tan bien lee el modelo" incluiria lecturas que el modelo no
    # hizo. Un numero de exactitud que mezcla dos lectores distintos no
    # describe a ninguno de los dos, y es exactamente el fallo que este enum
    # existe para que no se pueda cometer por descuido.
    #
    # El riesgo real es que el dia que se conecte EasyOCR y PaddleOCR, cada uno
    # con su tasa de error, el mismo valor "ocr" los promedie y el resultado no
    # signifique nada. Si aparece un segundo motor, se agrega el valor
    # (`ocr_tesseract`, `ocr_easyocr`) y no se reetiqueta el existente: cambiar
    # el significado de una cadena ya persistida hace que los historiales
    # antiguos se lean con el criterio de hoy.


class ScanStatus(str, Enum):
    """Estado de un archivo dentro de la carpeta escaneada.

    Es el estado del ARCHIVO, no el del ticket. No son la misma maquina y no se
    derivan una de la otra: un archivo puede estar `PROCESADO` y su ticket en
    `REQUIERE_REVISION`, porque el archivo se leyo bien y lo que habia en el
    papel no daba para cerrarlo. Confundir los dos fue el error de diseño de la
    primera version de esta tabla, y hacia que un reintento de OCR pareciera
    estar fallando cuando lo que estaba pendiente era la revision de una
    persona.

    Los estados:
    PENDIENTE     -> visto en la carpeta, todavia sin leer
    PROCESADO     -> leido; hay ticket ligado (nuevo o actualizado)
    DUPLICADO     -> mismos bytes que un archivo ya procesado; no se relee
    ERROR         -> se intento y no se pudo; `attempts` y `last_error` lo dicen
    NO_SOPORTADO  -> el formato no es del dominio (no es PDF ni imagen)
    """

    PENDIENTE = "PENDIENTE"
    PROCESADO = "PROCESADO"
    DUPLICADO = "DUPLICADO"
    ERROR = "ERROR"
    NO_SOPORTADO = "NO_SOPORTADO"

    @property
    def is_open(self) -> bool:
        """Estados en los que un reintento tiene sentido."""
        return self in (ScanStatus.PENDIENTE, ScanStatus.ERROR)


class SourceType(str, Enum):
    """Via de entrada del documento."""

    MANUAL = "manual"        # captura manual en el form
    PDF = "pdf"
    IMAGE = "image"
    DIRECTORY = "directory"  # carpeta escaneada
    BULK = "bulk"            # carga masiva de imagenes
    CAMERA = "camera"


# Umbrales del gate de confianza. Configurables aqui y no hardcodeados en el
# servicio, para poder ajustarlos con evidencia de produccion.
AUTO_APPROVE_CONFIDENCE = 0.90
REVIEW_CONFIDENCE = 0.60

# Lo que el parser escribe cuando no logra leer el emisor.
#
# No es un nombre de proveedor: es la ausencia de uno. Y tiene que ser SIEMPRE
# la misma cadena en el parser, en el gate, en los schemas y en la API, porque
# cada uno la compara contra algo distinto: si el parser emite una variante y el
# gate no la reconoce, un ticket ilegible pasa los checks y entra a
# conciliacion como si estuviera bien leido. Ese es el fallo exacto que el gate
# existe para evitar, y se reintroduce cambiando una palabra.
#
# El frontend tiene su copia en front/src/utils/validation.ts (UNKNOWN_PROVIDER)
# y la cola de revision la consume desde ahi. Los dos lados tienen que cambiar
# juntos.
UNKNOWN_PROVIDER = "Unknown Provider"

# Estados cuyo ticket puede entrar a conciliacion. Para estos, los datos
# tienen que ser aritmeticamente validos.
#
# La lista se define aqui y no en la constraint porque la constraint y el
# gate tienen que contar los estados igual. Si el gate gana un estado nuevo y
# la constraint no, aparece un IntegrityError en produccion justo en el
# camino que se acaba de construir.
#
# Los estados que NO estan aqui (PENDIENTE, REQUIERE_REVISION, RECHAZADO)
# pueden llevar datos rotos a proposito: un documento ilegible tiene que poder
# guardarse en la cola para que sea visible, y descartarse sin chocar.
SETTLED_STATUSES = (
    ExtractionStatus.AUTO_APROBADO,
    ExtractionStatus.APROBADO,
)


class MatchStatus(str, Enum):
    """Resultado de conciliar un ticket contra un movimiento bancario.

    PERFECT     -> el monto cae dentro de la tolerancia Y la fecha dentro de la
                   ventana. Es el unico estado que se da por bueno solo.
    MANUAL      -> el monto cae dentro de la tolerancia pero la fecha se sale de
                   la ventana, o al reves. Alguien tiene que confirmarlo.
    DISCREPANCY -> hay un movimiento en la fecha correcta con otro monto.
                   No se concilia: se reporta para que una persona vea que el
                   dinero salio por una cantidad distinta.

    El patron del schema (`ReconciliationBase.match_status`) y esta lista tienen
    que decir lo mismo. Si divergen, la API acepta un estado que el motor nunca
    produce, o el motor produce uno que la API no puede devolver.
    """

    PERFECT = "PERFECT"
    MANUAL = "MANUAL"
    DISCREPANCY = "DISCREPANCY"


# Los estados que cuentan como conciliados. Lo que queda fuera (DISCREPANCY) se
# exporta aparte, porque mandarlo a CONTPAQI como si estuviera cuadrado seria
# inventar un cuadre.
MATCHED_STATUSES = (
    MatchStatus.PERFECT,
    MatchStatus.MANUAL,
)


class SpotCheckStatus(str, Enum):
    """Veredicto de una revision de muestreo.

    No existe un valor para "fuera de la muestra": esa fila tiene
    `spot_check_status` en NULL. La mayoria de los tickets no se muestrean, y
    darles un valor tipo "NO" haria que el indice de la cola creciera con todo
    el historico y que "no fue elegido" fuera indistinguible de "elegido y sin
    revisar".

    La lista tiene que coincidir con la constraint `ck_tickets_spot_check_values`
    de db/migrations/0003_spot_check.sql. Si divergen, se escribe un estado
    nuevo en Python y la base lo rechaza al registrar la revision, en
    produccion. tests/unit/test_spot_check.py compara las dos listas.
    """

    PENDIENTE = "PENDIENTE"    # elegido por muestreo, sin revisar
    CORRECTO = "CORRECTO"      # la extraccion coincide con el papel
    INCORRECTO = "INCORRECTO"  # algo no coincide; se anotan los campos


# Fraccion de los tickets auto-aprobados que se mandan a revisar para poder
# medir la exactitud.
#
# Es un parametro y no un numero enterrado porque la tasa correcta depende del
# volumen, que todavia no se conoce. La eleccion no es gratuita en ningun
# sentido: subirla da evidencia antes y cuesta mas revisions; bajarla abarata
# y alarga el tiempo hasta poder afirmar el 96%.
#
# Lo que NO se debe hacer es subirla para "ver mas errores". Con 25 revisiones
# ya se detecta una caida grande, que es lo que un muestreo sirve. Lo que exige
# muestra grande es AFIRMAR un numero, y para eso el reporte dice cuantos
# faltan en vez de dejar que se reporte un porcentaje sin respaldo.
SPOT_CHECK_RATE = 0.05


# ---------------------------------------------------------------------------
# Compra: de la factura digitalizada a la entrada al inventario
# ---------------------------------------------------------------------------
#
# NO CONFUNDIR CON `ExtractionStatus` (arriba). Son dos maquinas de estado
# distintas y estan en tablas distintas, por una razon concreta:
#
# `ExtractionStatus` responde "como se leyo el papel". `EstadoCompra` responde
# "el inventario ya conto esto". Un ticket puede estar AUTO_APROBADO —el
# sistema se responsabiliza de la lectura— y aun asi su compra estar en
# EN_REVISION, porque que la lectura sea buena no dice nada sobre si las LINEAS
# son las correctas. El gate evalua los campos del encabezado y nunca miro una
# linea de producto. Fusionarlos seria afirmar que una lectura buena del total
# es una lectura buena del contenido, que es justo el salto que este proyecto
# no puede sostener (AGENTS.md, "Gate de confianza").
#
# La transicion que importa es EN_REVISION -> PROCESADO: es la unica que suma
# stock, y la unica que hace una persona.


class ProductoOrigen(str, Enum):
    """Quien puso el producto en el catalogo.

    No es decorativo: decide si el producto merece fe. `MANUAL` lo creo una
    persona, mirando el producto. `OCR` salio de una linea de comprobante leida
    a las 11 de la noche.

    La lista tiene que coincidir con la constraint `ck_productos_origen` de
    db/migrations/0011_productos_origen.sql, por el mismo motivo que
    `SpotCheckStatus` con la suya.
    """

    MANUAL = "MANUAL"
    OCR = "OCR"


class EstadoCompra(str, Enum):
    """Donde esta la orden de compra en su camino al inventario.

    La lista tiene que coincidir con la constraint `ck_compras_estado` de
    db/migrations/0010_inventario.sql, por el mismo motivo que
    `SpotCheckStatus` con la suya: si divergen, se escribe un estado nuevo en
    Python y la base lo rechaza al registrarlo, en produccion.
    """

    PROCESAR = "PROCESAR"        # se esta digitalizando y extrayendo
    EN_REVISION = "EN_REVISION"  # extraida; esperando que alguien la autorice
    PROCESADO = "PROCESADO"      # autorizada; YA sumo stock
    RECHAZADO = "RECHAZADO"      # descartada por una persona; NO suma stock

    @property
    def mueve_stock(self) -> bool:
        """Si estar en este estado significa que el inventario ya sumo.

        MEDIDO el 2026-10-10: esta propiedad **no la usa nadie en `app/`**. Este
        docstring afirmaba que la hacen `confirmar_compra` y el archivado, y que
        evita "cinco comparaciones repetidas". Ninguna de las dos cosas es cierta:
        ambas comparan `estado is PROCESADO` directamente. Vive con un solo test.

        Se deja, y no por descuido: es la expresion del invariante ("solo
        PROCESADO mueve stock") en un solo lugar, y duplicarla en el codigo que
        hoy la compara a mano es peor que tener la propiedad sin usar. Si se
        conecta de verdad, este comentario se borra en el mismo commit.

        `RECHAZADO` y `PROCESAR` no mueven. `RECHAZADO` es el estado nuevo de
        `POST /inventario/compras/{id}/rechazar`, y existe para que "esta compra
        no es una compra" sea un dato guardable y no una compra olvidada en la
        cola. Ver `db/migrations/0013_compras_rechazable.sql`.
        """
        return self is EstadoCompra.PROCESADO


class TipoMovimiento(str, Enum):
    """El signo del movimiento en el kardex.

    `cantidad` SIEMPRE positiva. El signo lo da el tipo, no el numero, para que
    una resta nunca se confunda con "no hay cantidad" y para que el kardex se
    pueda sumar con un simple SUM sin depender del signo almacenado.

    ENTRADA suma stock (compra). SALIDA lo resta (venta). AJUSTE es la correccion
    manual cuando el conteo fisico y el sistema no coinciden.

    EL SIGNO DE `AJUSTE` NO ESTA DEFINIDO, Y POR ESO NO SE ESCRIBE DIRECTO
    ---------------------------------------------------------------------

    `AJUSTE` es la correccion cuando el conteo fisico y el sistema no coinciden, y
    eso pasa en las DOS direcciones: se conto de mas, o se conto de menos. Un
    solo valor de enum no puede decir cual de las dos es, y `cantidad` es positiva
    por `ck_movimientos_cantidad_positiva`, asi que el signo no puede viajar en el
    numero.

    Se resuelve en `inventario_service.registrar_ajuste`: un AJUSTE se escribe
    como el tipo que SI tiene signo (`ENTRADA` si se conto de menos, `SALIDA` si
    de mas) y con `referencia_tipo = 'AJUSTE'`, que es lo que dice que la fila es
    una correccion y no una compra.

    Por que no se agrega un tipo `AJUSTE_SALIDA`: porque entonces el signo
    estaria en el tipo Y en el nombre del tipo, y "suma" y "resta" dejarian de
    ser la pregunta de una sola palabra. Ver `TipoMovimiento.suma_stock`.

    El enum conserva `AJUSTE` porque es el nombre de `referencia_tipo`, que si es
    una categorizacion real: de donde viene la fila, no que le hace al stock.
    """

    ENTRADA = "ENTRADA"
    SALIDA = "SALIDA"
    AJUSTE = "AJUSTE"

    @property
    def suma_stock(self) -> bool:
        """Si este tipo mueve el stock hacia arriba.

        MEDIDO el 2026-10-10, y corrige lo que este docstring afirmaba:
        **`stock_de()` NO consulta esta propiedad.** Replica el filtro en SQL
        (`tipo IN (...)`). La defensa viva del signo es el trigger de Postgres
        y el `CASE WHEN tipo = 'SALIDA'`, y se verifican con
        `scripts/verify_postgres_inventario.py`.

        Esta propiedad queda como la lectura en Python de la misma regla, con un
        solo test. Lo que NO se puede decir es que sea "la unica fuente de verdad":
        hay dos, y estan en SQL. Si alguna vez divergen, el sintoma es un 409 sin
        explicacion: la base rechaza un movimiento que la API acepto.

        Y antes de que existiera esta propiedad, NO coincidian. Medido sobre el
        DDL de `db/init.sql`: el trigger hacia `IF tipo = 'ENTRADA' THEN suma
        ELSE resta`, o sea que trata `AJUSTE` como resta, mientras que `stock_de`
        lo suma con `tipo IN ('ENTRADA', 'AJUSTE')`. Era inerte porque la unica
        via que escribia movimientos era `confirmar_compra`, y esa solo produce
        `ENTRADA`. Se volvio vivo con `POST /inventario/movimientos`.

        Verificado contra Postgres real en `scripts/verify_postgres_inventario.py`.
        """
        return self is not TipoMovimiento.SALIDA


class EstadoCaja(str, Enum):
    """Estado de una caja chica. No es el estado de un ticket.

    `abierta` permite gastos y reposiciones; `en_revision` congela los movimientos
    para que alguien cuente el efectivo; `cerrada` es definitiva y solo se alcanza
    con `closed_at`. Las tres cadenas son las mismas que el CHECK de la base en
    `0021_caja_chica_y_huella_fiscal.sql`.
    """

    ABIERTA = "abierta"
    EN_REVISION = "en_revision"
    CERRADA = "cerrada"


class TipoMovimientoCaja(str, Enum):
    """Que le paso al efectivo de una caja chica.

    `apertura` y `reposicion` suman; `gasto_ticket` y `cierre` restan; `ajuste`
    puede ir en cualquier direccion y por eso lleva `es_ajuste` en el servicio.
    """

    APERTURA = "apertura"
    REPOSICION = "reposicion"
    GASTO_TICKET = "gasto_ticket"
    AJUSTE = "ajuste"
    CIERRE = "cierre"

    @property
    def suma(self) -> bool:
        return self in (TipoMovimientoCaja.APERTURA, TipoMovimientoCaja.REPOSICION)


class OrigenFondo(str, Enum):
    """De donde salio el dinero que entra a la caja."""

    EFECTIVO = "efectivo"
    BANCO = "banco"


class RolEmpresa(str, Enum):
    """Rol de una cuenta DENTRO de una empresa, no en el sistema entero.

    No reemplaza a `perfil` (`digitalizador`, `supervisor`, ...): ese campo
    describe el puesto y sigue siendo texto libre para compatibilidad. Este
    enum es autorizacion y vive en `usuarios_empresas`, por empresa.

    Las cinco cadenas son las mismas que el CHECK de `0024` (que reemplaza al
    de `0022`). Anadir uno sin cambiar la base daria un 500 al escribir la
    membresia, no un 422 limpio. `viewer` NO es una etiqueta decorativa: es el
    unico rol sin permisos de escritura, y la guardia de `deps.py` lo hace
    valer aunque el front no pinte bien los botones.
    """

    OWNER = "owner"
    ADMIN = "admin"
    ACCOUNTANT = "accountant"
    OPERATOR = "operator"
    VIEWER = "viewer"

    @property
    def es_operador(self) -> bool:
        """Solo `operator` tiene alcance limitado a sus propias cajas."""
        return self is RolEmpresa.OPERATOR


class EstadoEmpresa(str, Enum):
    """Ciclo de vida de una empresa.

    Tres valores, no un booleano: `inactivo` es una baja reversible y
    `eliminado` es un borrado logico. Un booleano no puede decir si la fila
    se esta Guardando para reactivarla o si nadie debe volver a usarla.

    Las cadenas son las mismas que el CHECK de `0029`. Anadir uno sin tocar
    la base daria un 500 al escribir, no un 422 limpio.
    """

    ACTIVO = "activo"
    INACTIVO = "inactivo"
    ELIMINADO = "eliminado"

class EstadoPagoTicket(str, Enum):
    """Estado de liquidacion/pago de un ticket.

    Convive con `estado_conciliacion` durante la transicion: conciliacion bancaria
    y liquidacion son capas distintas. `pagado` no elimina la evidencia de match.
    """

    PENDIENTE_PAGO = "pendiente_pago"
    PARCIALMENTE_PAGADO = "parcialmente_pagado"
    PAGADO = "pagado"


class TipoFuentePago(str, Enum):
    """Origen del dinero usado para liquidar tickets."""

    CUENTA_BANCARIA = "cuenta_bancaria"
    CAJA_CHICA = "caja_chica"
    TARJETA_CREDITO = "tarjeta_credito"
    TARJETA_DEBITO = "tarjeta_debito"
    EFECTIVO = "efectivo"
    OTRO = "otro"


class EstadoAsignacionPago(str, Enum):
    """Estado de una asignacion de pago. Revertido conserva trazabilidad."""

    APLICADO = "aplicado"
    REVERTIDO = "revertido"


class TipoMovimientoBancario(str, Enum):
    """Clasificacion operativa del movimiento bancario para evitar doble conteo."""

    CARGO_OPERATIVO = "cargo_operativo"
    ABONO_OPERATIVO = "abono_operativo"
    TRANSFERENCIA_INTERNA = "transferencia_interna"
    PAGO_TARJETA = "pago_tarjeta"
    FONDEO_CAJA_CHICA = "fondeo_caja_chica"
    RETIRO_CAJA_CHICA = "retiro_caja_chica"
    COMISION_BANCARIA = "comision_bancaria"
    INTERES_BANCARIO = "interes_bancario"
    IMPUESTO_BANCARIO = "impuesto_bancario"
    AJUSTE_BANCARIO = "ajuste_bancario"
    PENDIENTE_CLASIFICAR = "pendiente_clasificar"


class OrigenClasificacionMovimiento(str, Enum):
    """Como se determino la clasificacion del movimiento bancario."""

    MANUAL = "manual"
    REGLA = "regla"
    IMPORTACION = "importacion"
    SISTEMA = "sistema"
