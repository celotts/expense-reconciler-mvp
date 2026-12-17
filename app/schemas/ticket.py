import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Reexportada: los schemas son la frontera publica y quien importa de aqui
# no necesita saber que el contrato vive en core.enums.
from app.core.enums import UNKNOWN_PROVIDER as UNKNOWN_PROVIDER

# RFC mexicano: 3 letras (moral) o 4 (fisica), 6 digitos (YYMMDD), 3 homoclave
RFC_REGEX = re.compile(r"^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$")
# RUT chileno (formatos comunes con/sin puntos y guion, DV numerico o K)
RUT_REGEX = re.compile(r"^\d{1,2}\.?\d{3}\.?\d{3}-?[\dK]$")

PAISES_SOPORTADOS = {"MEX", "CHL"}
ESTADOS_CONCILIACION = {"PENDIENTE", "CONCILIADO", "CON_DISCREPANCIA"}


def _normalizar_pais(v: str | None) -> str | None:
    if v is None:
        return None
    pais = v.strip().upper()
    return pais or None


def _normalizar_identificacion_fiscal(v: str | None, pais: str | None = None) -> str | None:
    if v is None or not str(v).strip():
        return None
    identificacion = str(v).strip().upper().replace(" ", "")
    # Normalizacion ligera para RUT (quita puntos, conserva guion si existe)
    if pais == "CHL":
        limpio = identificacion.replace(".", "")
        if "-" not in limpio and len(limpio) >= 2:
            limpio = f"{limpio[:-1]}-{limpio[-1]}"
        return limpio.upper()
    return identificacion


def _validar_identificacion_fiscal(identificacion: str, pais: str | None) -> str:
    """Valida RFC/RUT segun pais. Sin pais, mantiene compatibilidad RFC mexicana."""
    if pais == "CHL":
        if not RUT_REGEX.fullmatch(identificacion):
            raise ValueError(
                f"RUT invalido: {identificacion!r}. "
                "Formato esperado chileno (ej. 12.345.678-5 o 12345678-5)."
            )
        return identificacion
    # Compatibilidad historica: MEX o pais no especificado => RFC mexicano.
    if not RFC_REGEX.fullmatch(identificacion):
        raise ValueError(
            f"RFC invalido: {identificacion!r}. Formato esperado: "
            "3-4 letras, 6 digitos (YYMMDD) y 3 caracteres alfanumericos."
        )
    return identificacion



class TicketBase(BaseModel):
    provider_name: str = Field(..., min_length=1, max_length=150)
    provider_tax_id: str | None = Field(None, max_length=50)
    total_amount: Decimal = Field(..., gt=0, max_digits=12, decimal_places=2)
    tax_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    expense_date: date
    category: str | None = Field(None, max_length=100)
    raw_text: str | None = None
    # Campos multi-pais / fiscales (aditivos, compatibilidad hacia atras).
    pais: str | None = Field(None, max_length=3)
    identificacion_fiscal: str | None = Field(None, max_length=50)
    folio: str | None = Field(None, max_length=100)
    metodo_pago: str | None = Field(None, max_length=50)
    link_facturacion: str | None = None

    @field_validator("provider_name")
    @classmethod
    def _reject_unknown_provider(cls, v: str) -> str:
        """El parser emite "Unknown Provider" cuando no logra leer el emisor.
        Aceptarlo guardaria un ticket inservible para la conciliacion."""
        name = v.strip()
        if not name:
            raise ValueError("provider_name no puede estar vacio")
        if name == UNKNOWN_PROVIDER:
            raise ValueError(
                "La extraccion no identifico al proveedor. Corrigelo antes de guardar."
            )
        return name

    @field_validator("pais")
    @classmethod
    def _validar_pais(cls, v: str | None) -> str | None:
        pais = _normalizar_pais(v)
        if pais is None:
            return None
        if pais not in PAISES_SOPORTADOS:
            raise ValueError(
                f"Pais no soportado: {pais!r}. Valores permitidos: MEX, CHL."
            )
        return pais

    @field_validator("provider_tax_id", "identificacion_fiscal")
    @classmethod
    def _normalizar_ids_fiscales(cls, v: str | None) -> str | None:
        # La validacion estricta RFC/RUT depende de `pais` y se hace en model_validator.
        # Aqui solo se normaliza para no perder compatibilidad con entradas legacy.
        if v is None or not str(v).strip():
            return None
        return str(v).strip().upper().replace(" ", "")

    @field_validator("folio", "metodo_pago")
    @classmethod
    def _normalizar_textos_cortos(cls, v: str | None) -> str | None:
        if v is None:
            return None
        texto = str(v).strip()
        return texto or None

    @model_validator(mode="after")
    def _sincronizar_y_validar_fiscal(self) -> "TicketBase":
        self.pais = _normalizar_pais(self.pais)
        if self.pais is not None and self.pais not in PAISES_SOPORTADOS:
            raise ValueError(
                f"Pais no soportado: {self.pais!r}. Valores permitidos: MEX, CHL."
            )

        # Canon multi-pais: si llega uno, completa el otro (compatibilidad).
        if self.identificacion_fiscal and not self.provider_tax_id:
            self.provider_tax_id = self.identificacion_fiscal
        elif self.provider_tax_id and not self.identificacion_fiscal:
            self.identificacion_fiscal = self.provider_tax_id

        fiscal = self.identificacion_fiscal or self.provider_tax_id
        if fiscal:
            fiscal_norm = _normalizar_identificacion_fiscal(fiscal, self.pais)
            if fiscal_norm is None:
                self.identificacion_fiscal = None
                self.provider_tax_id = None
            else:
                fiscal_ok = _validar_identificacion_fiscal(fiscal_norm, self.pais)
                self.identificacion_fiscal = fiscal_ok
                self.provider_tax_id = fiscal_ok

        if self.tax_amount > self.total_amount:
            raise ValueError(
                f"tax_amount ({self.tax_amount}) no puede ser mayor "
                f"que total_amount ({self.total_amount})."
            )
        return self


class TicketCreate(TicketBase):
    company_id: UUID
    # La cuenta de gasto es una fila del catalogo, no texto libre. Se acepta el
    # ID aqui para que la alta desde la pantalla no tenga que hacer un PATCH
    # despues, y el router deriva `category` del nombre de esa fila.
    tipo_gasto_id: UUID | None = None


class LineaTicketUpdate(BaseModel):
    """Una linea del comprobante, tal como la escribe una persona.

    `Decimal` y no `float` por la convencion del proyecto, y porque aqui la
    aritmetica decide si la compra cuadra con su total: `0.1 + 0.2` en binario no
    es `0.3`.

    Todos los campos del importe son opcionales y se guardan tal cual, en
    `Decimal`, sin normalizar a dos decimales. Cutrar un importe a dos decimales
    es una decision de negocio y no del que transcribe; lo que hace
    `inventario_service.interpretar_items` es rejecting lo que no se puede leer, no
    inventar el que falta.
    """

    description: str | None = Field(None, max_length=300)
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    total: Decimal | None = None

    @field_validator("description")
    @classmethod
    def _descripcion_no_vacia_si_esta(cls, v: str | None) -> str | None:
        return v.strip() or None if v is not None else None


class TicketUpdate(BaseModel):
    provider_name: str | None = Field(None, min_length=1, max_length=150)
    provider_tax_id: str | None = Field(None, max_length=50)
    total_amount: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)
    tax_amount: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    expense_date: date | None = None
    category: str | None = Field(None, max_length=100)
    # `null` desclasifica. El texto `category` se mantiene por compatibilidad con
    # clientes viejos, pero cuando llega el ID manda la fila del catalogo.
    tipo_gasto_id: UUID | None = None
    raw_text: str | None = None
    # El subtotal entra en la correccion porque es lo que permite comprobar
    # `subtotal + IVA == total` DESPUES de que una persona corrigio el total. Sin
    # el, corregir el total a mano deja el ticket sin forma de verificar su propia
    # aritmetica, que es el unico check que no depende de nada externo.
    subtotal: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    # El IEPS entra en la correccion por la misma razon que el subtotal, y por
    # una mas: en un comprobante con IVA e IEPS es el unico dato que hace que
    # `subtotal + IVA + IEPS == total` cuadre. Sin el, la persona tendria que
    # resolver un `subtotal_plus_tax_mismatch` usando un numero que el
    # comprobante SI imprime: es escribir a mano lo que el OCR no lee.
    ieps_amount: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)

    # Campos multi-pais / fiscales (0019). Compatibles: solo aplican si se envian.
    pais: str | None = Field(None, max_length=3)
    identificacion_fiscal: str | None = Field(None, max_length=50)
    folio: str | None = Field(None, max_length=100)
    metodo_pago: str | None = Field(None, max_length=50)
    link_facturacion: str | None = None

    # Override trazable de periodo cerrado (0019): el cliente puede solicitarlo,
    # pero `autorizado_por/at` los define el servidor desde el token/contexto.
    # `hash_duplicado` y `estado_conciliacion` no son editables por el cliente.
    periodo_cerrado_override: bool | None = None
    periodo_cerrado_motivo: str | None = Field(None, max_length=2000)

    # LAS LINEAS, Y POR QUE ESTAN AQUI
    # -------------------------------
    # `PATCH /tickets/{id}` aceptaba el encabezado y NO las lineas. Eso hacia
    # imposible cerrar el circulo de inventario: la ruta OCR llega con
    # `items=NULL`, `registrar_compra` devuelve `None` por eso, y la unica forma de
    # que una persona aportara las lineas —leyendo el papel— era escribirlas en un
    # lado que la API no guardaba.
    #
    # Sin esto, el inventario por foto no tiene entrada: no por falta de datos en
    # el papel, sino porque no habia por donde meterlos.
    #
    # Y `None` NO borra: es "no me digas nada de las lineas". Para vaciarlas hay
    # que mandar `[]` explicito, que es una distincion que hace falta porque
    # `exclude_unset` no distingue "no lo mande" de "lo mande vacio".
    items: list[LineaTicketUpdate] | None = None

    @field_validator("items")
    @classmethod
    def _limita_las_lineas(cls, v: list[LineaTicketUpdate] | None) -> list[LineaTicketUpdate] | None:
        # Un ticket real con 500 lineas no existe, y un JSON de 50 000 si puede
        # llegar. El tope es de pedido, no una regla fiscal.
        if v is not None and len(v) > 500:
            raise ValueError("Un comprobante no tiene 500 lineas. Revisa el archivo.")
        return v

    @field_validator("provider_name")
    @classmethod
    def _reject_unknown_provider(cls, v: str | None) -> str | None:
        if v is None:
            return v
        name = v.strip()
        if not name:
            raise ValueError("provider_name no puede estar vacio")
        if name == UNKNOWN_PROVIDER:
            raise ValueError(
                "La extraccion no identifico al proveedor. Corrigelo antes de guardar."
            )
        return name

    @field_validator("provider_tax_id", "identificacion_fiscal")
    @classmethod
    def _normalizar_ids_fiscales(cls, v: str | None) -> str | None:
        # Normaliza; la validacion country-aware y sincronizacion van en model_validator.
        return _normalizar_identificacion_fiscal(v)

    @field_validator("pais")
    @classmethod
    def _validar_pais(cls, v: str | None) -> str | None:
        pais = _normalizar_pais(v)
        if pais is None:
            return None
        if pais not in PAISES_SOPORTADOS:
            raise ValueError(
                f"Pais no soportado: {pais!r}. Valores permitidos: MEX, CHL."
            )
        return pais

    @field_validator("folio", "metodo_pago")
    @classmethod
    def _normalizar_textos_cortos(cls, v: str | None) -> str | None:
        if v is None:
            return None
        texto = str(v).strip()
        return texto or None

    @field_validator("periodo_cerrado_motivo")
    @classmethod
    def _normalizar_motivo_periodo(cls, v: str | None) -> str | None:
        if v is None:
            return None
        texto = str(v).strip()
        return texto or None

    @model_validator(mode="after")
    def _sincronizar_y_validar_fiscal(self) -> "TicketUpdate":
        # Sincroniza provider_tax_id <-> identificacion_fiscal cuando alguno viene.
        if self.identificacion_fiscal and not self.provider_tax_id:
            self.provider_tax_id = self.identificacion_fiscal
        elif self.provider_tax_id and not self.identificacion_fiscal:
            self.identificacion_fiscal = self.provider_tax_id

        fiscal = self.identificacion_fiscal or self.provider_tax_id
        if fiscal:
            fiscal_norm = _normalizar_identificacion_fiscal(fiscal, self.pais)
            fiscal_ok = _validar_identificacion_fiscal(fiscal_norm or fiscal, self.pais)
            self.identificacion_fiscal = fiscal_ok
            self.provider_tax_id = fiscal_ok

        if (
            self.tax_amount is not None
            and self.total_amount is not None
            and self.tax_amount > self.total_amount
        ):
            raise ValueError(
                f"tax_amount ({self.tax_amount}) no puede ser mayor "
                f"que total_amount ({self.total_amount})."
            )

        if self.periodo_cerrado_override is True and not self.periodo_cerrado_motivo:
            raise ValueError(
                "periodo_cerrado_motivo es obligatorio cuando se solicita override de periodo cerrado."
            )
        if self.periodo_cerrado_override is False:
            # Desactivar override limpia el motivo solicitado en la misma operacion.
            self.periodo_cerrado_motivo = None
        return self


class ClasificarLoteRequest(BaseModel):
    """Clasificar varios tickets de golpe.

    Existe porque la alternativa no es mas comoda, es inviable: la barra gris del
    tablero puede ser de 200 tickets, y a uno por uno son 200 peticiones y 200
    esperas. Quien tiene esa barra abierta no esta eligiendo categoria por
    categoria, esta reconociendo que veinte comprobantes de la ferreteria son
    HERRAMIENTAS, y eso es una sola decision.

    Acepta cadena vacia para **desclasificar**. Un ticket mal clasificado es
    peor que uno sin clasificar: el primero se suma a un rubro que no es el suyo
    sin que nada lo señale, y sin esta via de salida el error de captura no se
    puede corregir nunca.
    """

    ticket_ids: list[UUID] = Field(..., min_length=1, max_length=500)
    category: str | None = Field(None, max_length=100)

    @field_validator("category")
    @classmethod
    def _limpia(cls, v: str | None) -> str | None:
        if v is None:
            return None
        limpio = v.strip()
        # Cadena vacia y solo espacios significan lo mismo: "no lo se". Se
        # guarda como NULL y no como '', para que el filtro `sin_categoria` del
        # listado los encuentre sin tener que buscar las dos formas.
        return limpio or None


class ClasificarLoteResponse(BaseModel):
    actualizados: int
    # cuantos se pedian y cuantos se tocaron. `pedidos` != `actualizados` no es un
    # error: un id que no existe simplemente no se cuenta, y en un lote de 200
    # que uno haya sido borrado entre la pantalla y el envio es lo normal. Lo que
    # no se hace es mentir diciendo "200" cuando se tocaron 198.
    pedidos: int


class TicketResponse(BaseModel):
    """Forma de LECTURA de un ticket.

    No hereda de TicketBase a proposito. Los validadores de TicketBase son de
    escritura: un ticket no puede CREARSE con total 0 ni con proveedor
    "Unknown Provider". Pero un ticket PENDIENTE existe precisamente porque
    tiene esos datos rotos: es la foto de un papel que la IA no pudo leer.

    Si esta clase heredara los validadores de entrada, la cola de revision
    reventaria con un 500 al intentar devolver justamente los tickets que
    existen para revision. El error sale de nuevo: un ticket ilegible es
    invisible, que es el unico resultado inaceptable.
    """

    id: UUID
    company_id: UUID
    provider_name: str
    provider_tax_id: str | None = None
    total_amount: Decimal
    tax_amount: Decimal
    # Va en la respuesta, no solo en la tabla, por una razon util: sin el, el
    # muestreo pregunta si el subtotal se leyo bien y no hay con que comparar.
    # El revisor tendria que buscarlo dentro de `raw_text`, que en la ruta de
    # vision es lo que devolvio el modelo y no siempre lo trae.
    subtotal: Decimal | None = None
    # El IEPS separado del IVA, igual que en la tabla. Va en la respuesta porque
    # sin el, quien mira el ticket ve `Subtotal 217.27 / IVA 8.14 / Total 234.00`
    # y no tiene donde poner los 8.59 que sobran: el descuadre se ve pero no se
    # explica, y eso es peor que un dato de mas.
    #
    # Y lo necesita el muestreo, igual que el subtotal: sin el, la pregunta de
    # "se leyo bien el IEPS" no tiene con que compararse.
    ieps_amount: Decimal | None = None
    expense_date: date
    category: str | None = None
    # La cuenta de gasto es la verdad; `category` es la etiqueta copiada que
    # leen los reportes viejos. Viaja en la respuesta para que la tabla y el
    # formulario puedan trabajar con el ID y no con texto libre: dos tickets con
    # la misma cuenta tienen que apuntar a la MISMA fila del catalogo.
    tipo_gasto_id: UUID | None = None
    raw_text: str | None = None
    # LAS LINEAS DEL COMPROBANTE, y por que van en la respuesta.
    #
    # `list[dict] | None` y NO un modelo de linea: las lineas se guardan CRUDAS
    # (`tickets.items` es JSON sin normalizar y `compra_items` es la version
    # revisada, que todavia no existe). Tiparlas aqui afirmaria una estructura
    # que el sistema nunca verifico, y con OCR al 33% esa afirmacion seria falsa
    # seguido.
    #
    # `None` y `[]` NO son lo mismo y la distincion viaja: `None` es "el lector no
    # produjo lineas" —la ruta OCR no las extrae, solo el LLM— y `[]` es "produjo
    # lineas y no eran ninguna". Con las dos en `[]` no se puede distinguir "este
    # comprobante no tiene detalle" de "no lo sabemos", y la segunda es la que
    # obliga a mirar el papel.
    #
    # Y sin esto en la respuesta, el formulario de revision no puede sembrarse con
    # las lineas que ya estan: habria que recargar el papel y volver a escribirlas
    # para corregir un rfc.
    items: list[dict] | None = None
    # La columna admite NULL, asi que la respuesta lo admite. Declararla
    # obligatoria convertia una fila con created_at nulo en un 500 al serializar,
    # y la fila con created_at nulo es justamente la que uno no quiere perder:
    # sin fecha de creacion no se puede calcular la antiguedad, y eso lo
    # vuelve mas importante verla, no menos.
    created_at: datetime | None = None
    confidence: Decimal | None = None
    confidence_source: str | None = None
    extraction_status: str
    source_type: str | None = None
    source_file: str | None = None
    # El SHA-256 de los bytes del comprobante, y por que va en la respuesta.
    #
    # `source_hash` es lo que hace idempotente la carga: el mismo archivo subido
    # dos veces devuelve el mismo ticket en vez de duplicar el gasto. Y es lo que
    # permite VERIFICAR que el comprobante guardado en `ticket_documents` es
    # exactamente el mismo archivo y no una version distinta.
    #
    # Eso ultimo es lo que usa `_retirar_si_esta_respaldo` para decidir si puede
    # borrar un archivo de la carpeta de entrada: si el sha256 del documento
    # guardado no coincide, NO borra. Y si ese numero no se puede ver desde la
    # API, la razon por la que un archivo se borro —"tiene la misma copia
    # verificada"— es invisible para quien consulta.
    source_hash: str | None = None
    # Si el comprobante original esta guardado, y cuanto pesa.
    #
    # Sin esto, la UI no puede distinguir tres cosas que se ven igual en una
    # tabla: un ticket de captura manual (que no tiene documento y no deberia),
    # un ticket de una captura antigua (que deberia tenerlo y se puede volver a
    # subir), y uno al que se le pudo archivar mal. Con el booleano, la pantalla
    # puede decir "no hay documento" sin que el revisor crea que el sistema
    # fallo, que es la lectura que hace que se dejen de confiar en la cola.
    #
    # `documento_url` va relativo a proposito, sin el host: el front y la API se
    # sirven en el mismo origen en desarrollo y pueden no estarlo en produccion.
    # Un host hardcodeado aqui seria una URL que funciona hoy y se rompe el dia
    # que se pongan detras de un proxy.
    tiene_documento: bool = False
    documento_url: str | None = None
    documento_tamano: int | None = None
    validation_errors: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    review_notes: str | None = None

    # Campos multi-pais / fiscales / control (0019). Lectura no restrictiva:
    # pueden venir nulos en tickets antiguos o parcialmente leidos.
    pais: str | None = None
    identificacion_fiscal: str | None = None
    folio: str | None = None
    metodo_pago: str | None = None
    link_facturacion: str | None = None
    # Datos fiscales del CFDI (0032). `None` en toda la ruta OCR y manual: no
    # es un fallo de lectura, es que el comprobante no es una factura.
    uuid_fiscal: str | None = None
    uso_cfdi: str | None = None
    metodo_pago_sat: str | None = None
    forma_pago_sat: str | None = None
    # Veredicto fiscal calculado por el servidor. Viaja en la lectura para que
    # el reporte de pendientes y la pantalla del ticket no tengan que
    # recalcularlo con una segunda implementacion de la regla.
    estado_deducibilidad: str | None = None
    # Huella de negocio calculada en servidor (no editable por cliente).
    hash_duplicado: str | None = None
    # Aviso calculado por el servidor al persistir. No es un veredicto: dice que
    # hay un comprobante previo con la misma huella, para que una persona lo mire.
    advertencia_duplicado_fiscal: str | None = None
    # Estado sincronizado desde conciliaciones (PENDIENTE/CONCILIADO/CON_DISCREPANCIA).
    estado_conciliacion: str | None = None
    # Liquidación del ticket (3B/3C, migración 0033, aditivo: solo se exponen
    # columnas que ya existen en el modelo). Los calcula el servidor al
    # aplicar/revertir una asignación; la pantalla los muestra sin recalcular
    # nada. Sin estos campos, la tabla de tickets no puede pintar el estado de
    # pago por fila sin una petición por ticket.
    paid_amount: Decimal = Decimal("0.00")
    payment_status: str = "pendiente_pago"
    last_payment_at: datetime | None = None
    # Override trazable de periodo cerrado: solicitud y auditoria del override.
    periodo_cerrado_override: bool = False
    periodo_cerrado_motivo: str | None = None
    periodo_cerrado_autorizado_por: str | None = None
    periodo_cerrado_autorizado_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _derivar_documento(cls, datos):
        """Lee la relacion del ticket y arma los tres campos del documento.

        Va en `before` y no en `after` por una razon mecanica: la relacion
        `documento` del modelo NO es un campo de este schema, asi que en
        `after` ya no esta disponible - se leyo del ORM pero no quedo en el
        schema. En `before` todavia esta, porque `datos` es el objeto del ORM
        o el diccionario que se esta validando.

        Se deriva en el schema y no en cada endpoint porque la regla es una sola
        y repetirla en la cola, en el muestreo, en el listado y en el detalle son
        cuatro oportunidades de que una se olvide. Una pantalla que no pone el
        enlace cuando el documento existe es una pantalla donde el revisor
        revisa a ciegas, y no lo va a delatar ninguna prueba de la API: la API
        responde bien.

        Y la URL va con el id en la ruta y sin query params para que un
        `<img src>` o un `window.open` funcionen sin Javascript: la imagen del
        comprobante tiene que poder abrirse con un clic y nada mas.
        """
        documento = (
            datos.get("documento") if isinstance(datos, dict)
            else getattr(datos, "documento", None)
        )
        if documento is None:
            return datos

        # Se copian los campos DECLARADOS de este schema, no los de `datos`.
        # `datos` es un TicketModel (una clase de SQLAlchemy, sin `model_fields`)
        # o un diccionario, y usar las columnas de cualquiera de los dos meteria
        # en la respuesta cosas que no estan declaradas aqui, que es como un
        # `from_attributes` empieza a filtrar columnas por accidente.
        #
        # Y se copia en vez de sustituir por un dict nuevo con los tres campos,
        # porque el `id` viene de ahi: si se construyera un dict con solo
        # `tiene_documento` y `documento_tamano`, la URL saldria vacia y el
        # enlace no existiria. Falla en silencio, que es la peor forma.
        if isinstance(datos, dict):
            enriched = dict(datos)
        else:
            enriched = {
                campo: getattr(datos, campo, None)
                for campo in cls.model_fields  # type: ignore[attr-defined]
            }

        # La URL se arma aqui y no en un validador `after` por una razon concreta:
        # en `before` el `id` todavia esta a mano, y en `after` habria que
        # reasignar un campo ya construido, que Pydantic v2 no hace sin
        # `object.__setattr__`. Con eso, el `documento_url` se queda en None sin
        # avisar: el schema valida, la respuesta sale con el campo en blanco y
        # el enlace no existe. Es el fallo mas dificil de ver de los tres, y el
        # unico que necesita un test que mire el campo, no el endpoint.
        #
        # El prefijo `/api/v1` va aqui, no sale de `settings`: el schema no
        # deberia importar la configuracion para armar una URL, y si el prefijo
        # cambiara, la respuesta y el router tendrian que cambiar juntos, que es
        # justo lo que hace este string.
        enriched["tiene_documento"] = True
        enriched["documento_tamano"] = documento.tamano
        if enriched.get("id") is not None:
            enriched["documento_url"] = (
                f"/api/v1/tickets/{enriched['id']}/documento"
            )
        return enriched


class DocumentoHistorialResponse(BaseModel):
    """UNA version del comprobante, sin los bytes.

    El historial responde "¿que papel guardamos y como llegamos a el?". Los bytes
    NO van aqui: se descargan del vigente, y meterlos en un listado de historial
    seria una forma de bajar 10 MB sin querer.

    `vigente` es lo que hace util la lista sin tener que deducirlo de las fechas:
    la version vigente es la que no fue reemplazada, y es la unica que se
    descarga y la unica contra la que se contrasta una lectura.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version: int
    sha256: str | None = None
    tamano: int
    content_type: str | None = None
    nombre_archivo: str | None = None
    actor: str | None = None
    motivo: str | None = None
    created_at: datetime
    vigente: bool


class TicketReviewRequest(BaseModel):
    """Accion de revision humana sobre un ticket en cola.

    Aprobar exige datos validos. Es la contraparte del gate: si el humano
    confirma, los checks se vuelven a correr para que no entre a conciliacion
    algo que el gate habia bloqueado.
    """

    action: Literal["approve", "reject", "request_info"]
    notes: str | None = Field(None, max_length=2000)
    # Correcciones aplicadas durante la revision (opcional).
    provider_name: str | None = Field(None, min_length=1, max_length=150)
    provider_tax_id: str | None = Field(None, max_length=50)
    total_amount: Decimal | None = Field(None, gt=0, max_digits=12, decimal_places=2)
    tax_amount: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    expense_date: date | None = None
    category: str | None = Field(None, max_length=100)
    # El subtotal y el IEPS faltaban aqui, y el endpoint de revision es por donde
    # una persona corrige de verdad: es la pantalla de la cola de pendientes.
    #
    # Sin ellos, aprobar un ticket con IVA e IEPS es imposible: el gate corre
    # `subtotal + IVA + IEPS == total` sobre datos que la persona no tiene forma
    # de escribir, y el `422` no dice que falta un numero que el comprobante si
    # imprime. El ticket se queda en la cola para siempre.
    subtotal: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    ieps_amount: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)

    # Campos multi-pais / fiscales (0019), opcionales en correccion.
    pais: str | None = Field(None, max_length=3)
    identificacion_fiscal: str | None = Field(None, max_length=50)
    folio: str | None = Field(None, max_length=100)
    metodo_pago: str | None = Field(None, max_length=50)
    link_facturacion: str | None = None

    # Override trazable de periodo cerrado (0019). El cliente solicita; el servidor
    # registra `autorizado_por/at` al aplicar el override.
    periodo_cerrado_override: bool | None = None
    periodo_cerrado_motivo: str | None = Field(None, max_length=2000)

    @field_validator("provider_tax_id", "identificacion_fiscal")
    @classmethod
    def _normalizar_ids_fiscales(cls, v: str | None) -> str | None:
        return _normalizar_identificacion_fiscal(v)

    @field_validator("pais")
    @classmethod
    def _validar_pais(cls, v: str | None) -> str | None:
        pais = _normalizar_pais(v)
        if pais is None:
            return None
        if pais not in PAISES_SOPORTADOS:
            raise ValueError(
                f"Pais no soportado: {pais!r}. Valores permitidos: MEX, CHL."
            )
        return pais

    @field_validator("folio", "metodo_pago")
    @classmethod
    def _normalizar_textos_cortos(cls, v: str | None) -> str | None:
        if v is None:
            return None
        texto = str(v).strip()
        return texto or None

    @field_validator("periodo_cerrado_motivo")
    @classmethod
    def _normalizar_motivo_periodo(cls, v: str | None) -> str | None:
        if v is None:
            return None
        texto = str(v).strip()
        return texto or None

    @model_validator(mode="after")
    def _sincronizar_y_validar_fiscal(self) -> "TicketReviewRequest":
        if self.identificacion_fiscal and not self.provider_tax_id:
            self.provider_tax_id = self.identificacion_fiscal
        elif self.provider_tax_id and not self.identificacion_fiscal:
            self.identificacion_fiscal = self.provider_tax_id

        fiscal = self.identificacion_fiscal or self.provider_tax_id
        if fiscal:
            fiscal_norm = _normalizar_identificacion_fiscal(fiscal, self.pais)
            fiscal_ok = _validar_identificacion_fiscal(fiscal_norm or fiscal, self.pais)
            self.identificacion_fiscal = fiscal_ok
            self.provider_tax_id = fiscal_ok

        if (
            self.tax_amount is not None
            and self.total_amount is not None
            and self.tax_amount > self.total_amount
        ):
            raise ValueError(
                f"tax_amount ({self.tax_amount}) no puede ser mayor "
                f"que total_amount ({self.total_amount})."
            )

        if self.periodo_cerrado_override is True and not self.periodo_cerrado_motivo:
            raise ValueError(
                "periodo_cerrado_motivo es obligatorio cuando se solicita override de periodo cerrado."
            )
        if self.periodo_cerrado_override is False:
            self.periodo_cerrado_motivo = None
        return self


class TicketReviewQueueResponse(BaseModel):
    """Cola de revision agrupada por estado, para la pantalla de pendientes."""

    company_id: UUID | None = None
    total_open: int
    por_estado: dict[str, int]
    antiguedad_promedio_dias: float | None = None
    tickets: list[TicketResponse]

# Campos que, si estan mal, hacen que un ticket este mal leido.
#
# No se agrega `category` a proposito: nada de la conciliacion depende de el, y
# un ticket con la categoria equivocada entra a conciliar igual. Meterlo en la
# cuenta haria que "acierto" significara algo mas estricto de lo que el sistema
# promete, y una metrica mas estricta que la promesa es una metrica que nunca
# pasa.
CAMPOS_VERIFICABLES = (
    "provider_name",
    "provider_tax_id",
    "total_amount",
    "tax_amount",
    "expense_date",
    "subtotal",
)


class SpotCheckRequest(BaseModel):
    """Veredicto de una revision de muestreo.

    A diferencia de la revision humana, esto NO corrige el ticket. Solo dice si
    la extraccion coincidia con el papel, y que campos no coincidieron. Que el
    muestreo no pueda alterar un gasto es deliberado: si una muestra mal
    hecha cambiara el total de un comprobante, la exactitud medida dependeria
    de quien reviso, y la metrica dejaria de medir el automatismo.
    """

    # La lista de campos la valida el servicio, no el schema, porque tiene que
    # ser la MISMA lista que usa el reporte para contar. Si el schema aceptara
    # cualquier texto, alguien podria anotar "fecha y total" y el reporte
    # contaria un campo que no existe en la cuenta.
    correct: bool
    campos_incorrectos: list[Literal[
        "provider_name", "provider_tax_id", "total_amount",
        "tax_amount", "expense_date", "subtotal",
    ]] = Field(default_factory=list)
    notes: str | None = Field(None, max_length=2000)


class SpotCheckItemResponse(BaseModel):
    """Un ticket esperando veredicto, o ya verificado."""

    ticket: TicketResponse
    spot_check_status: str
    spot_checked_at: datetime | None = None
    spot_check_notes: str | None = None
    spot_check_wrong_fields: list[str] = Field(default_factory=list)


class SpotCheckQueueResponse(BaseModel):
    """Muestra a revisar, y lo que ya se verifico.

    `total_pendientes` va aparte de la lista porque la lista se limita, y el
    numero de lo que falta no. Sin el, una cola de 200 con `limit=50` se ve
    como si quedaran 50.
    """

    company_id: UUID | None = None
    total_pendientes: int
    total_revisados: int
    aciertos: int
    incorrectos: int
    antiguedad_promedio_dias: float | None = None
    tickets: list[SpotCheckItemResponse]


class ExactitudPorOrigenResponse(BaseModel):
    """Como leyo el sistema cada via de captura, con lo que la muestra sostiene.

    El intervalo va SIEMPRE, y `revisados` va siempre. Un porcentaje sin las
    dos cosas al lado no significa nada: 96% de 25 y 96% de 5000 son el mismo
    numero con consecuencias opuestas.
    """

    origen: str
    revisados: int
    aciertos: int
    incorrectos: int
    pendientes: int
    # None cuando no hay evidencia. La ausencia de un numero NO es un cero:
    # significa que nadie miró, no que se falló todo.
    exactitud: float | None = None
    intervalo_inferior: float | None = None
    intervalo_superior: float | None = None
    veredicto: str
    # Por que no se puede afirmar aun, o que falta para poder hacerlo. Viene
    # como texto porque la accion depende de la razon: faltante se resuelve
    # revisando, por debajo del objetivo se resuelve arreglando el extractor.
    motivo_faltante: str
    total_revisiones_necesarias: int | None = None
    campo_mas_fallido: str | None = None
    conteo_por_campo: dict[str, int] = Field(default_factory=dict)


class ReporteExactitudResponse(BaseModel):
    """El numero que respalda el objetivo, con lo que le falta para sostenerse.

    `veredicto_global` es el PEOR de los origenes, no el promedio. Un sistema
    que falla en una via de captura no cumple el objetivo aunque la otra sea
    perfecta, y promediar las dos esconderia justamente la que hay que arreglar.
    """

    company_id: UUID | None = None
    objetivo: float
    nivel_confianza: float
    veredicto_global: str
    # El detalle de por que, en texto. Un veredicto sin explicacion obliga a
    # quien lo lee a buscar en otro lado de donde saiu.
    explicacion: str
    por_origen: list[ExactitudPorOrigenResponse]
