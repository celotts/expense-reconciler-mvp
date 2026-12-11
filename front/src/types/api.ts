// API Types matching backend schemas

// ---------------------------------------------------------------------------
// Sesion
// ---------------------------------------------------------------------------
//
// El `nombre` y el `is_active` vienen del servidor y no se adivinan: el nombre
// que se pinta arriba sale de aqui, y una cuenta dada de baja tiene que dejar de
// poder entrar aunque su token siga siendo criptograficamente valido.

export interface Usuario {
  id: string;
  email: string;
  nombre: string;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  perfil?: string;
  grupo?: string;
}

/** Lo que devuelve `POST /auth/login`.
 *
 *  `expires_in` son SEGUNDOS, no una fecha. El servidor lo manda asi a proposito
 *  para que el cliente sume y sepa cuando va a pasar, en vez de interpretar una
 *  fecha absoluta con la zona horaria del navegador. */
export interface RespuestaToken {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: Usuario;
}

/** Una fila de `usuarios_empresas` con la cuenta legible al lado. */
export interface MembresiaUsuario {
  company_id: string;
  user_id: string;
  email: string;
  nombre: string;
  rol: 'owner' | 'admin' | 'accountant' | 'operator' | 'viewer';
  activo: boolean;
}

export interface MembresiaCreate {
  user_id: string;
  rol: MembresiaUsuario['rol'];
  activo?: boolean;
}

export interface MembresiaUpdate {
  rol?: MembresiaUsuario['rol'];
  activo?: boolean;
}

export interface UsuarioCreate {
  email: string;
  nombre: string;
  password: string;
  perfil?: string;
  grupo?: string;
}

export interface UsuarioUpdate {
  nombre?: string;
  perfil?: string;
  grupo?: string;
  is_active?: boolean;
}

/** Tres estados, no un booleano: `inactivo` (anulada) se reactiva, `eliminado` no. */
export type EstadoEmpresa = 'activo' | 'inactivo' | 'eliminado';

export interface Company {
  id: string;
  name: string;
  tax_id: string;
  created_at: string;
  /** Lo decide el servidor; el front no adivina el estado. */
  estado: EstadoEmpresa;
  /** Lo calcula el servidor con los mismos cerrojos del endpoint de baja. */
  puede_eliminarse: boolean;
  motivo_baja: string | null;
  bajada_en: string | null;
  bajada_por: string | null;
}

export interface DesactivarEmpresaRequest {
  motivo?: string;
}

export interface CompanyCreate {
  name: string;
  tax_id: string;
}

export interface CompanyUpdate {
  name?: string;
  tax_id?: string;
}

// Estados del ciclo de vida de un ticket. Deben coincidir con
// app/core/enums.py::ExtractionStatus. Si divergen, la UI muestra estados que
// el backend nunca produce y la cola aparece vacia sin error visible.
export type ExtractionStatus =
  | 'AUTO_APROBADO'
  | 'REQUIERE_REVISION'
  | 'PENDIENTE'
  | 'APROBADO'
  | 'RECHAZADO';

export type ConfidenceSource = 'manual' | 'llm' | 'rules' | 'llm_validated' | 'pdf_text';

export type SourceType = 'manual' | 'pdf' | 'image' | 'directory' | 'bulk' | 'camera';

export interface Ticket {
  id: string;
  company_id: string;
  provider_name: string;
  provider_tax_id: string | null;
  total_amount: string;
  tax_amount: string;
  /** Antes no se guardaba. Va en la respuesta porque el muestreo lo necesita:
   *  sin el, la pregunta "¿el subtotal se leyó bien?" no tiene con qué
   *  responderse. `null` cuando el comprobante no lo trae, nunca "0.00": un
   *  cero haría que la cuenta `subtotal + IVA == total` pareciera cuadrar. */
  subtotal: string | null;
  /** El IEPS, SEPARADO del IVA. Hace falta porque `tax_amount` se exporta bajo el
   *  encabezado "IVA" del archivo que ve el contador: meter los dos impuestos ahi
   *  le entregaria un IVA que el comprobante no tiene. Sin este campo, un ticket
   *  con IVA e IEPS se ve como `Subtotal 217.27 / IVA 8.14 / Total 234.00` y no
   *  hay donde poner los 8.59 que sobran. `null` nunca "0.00": un cero dira que
   *  se leyo el IEPS y era cero. */
  ieps_amount: string | null;
  expense_date: string;
  category: string | null;
  /** La cuenta del catalogo por empresa. `category` es solo su etiqueta copiada;
   *  clasificar de verdad significa escribir este ID, no texto libre. */
  tipo_gasto_id: string | null;
  raw_text: string | null;
  /** Las lineas del comprobante, crudas. `null` NO es lo mismo que `[]`: `null`
   *  es "el lector no produjo lineas" (la ruta OCR no las extrae) y `[]` es
   *  "produjo lineas y no eran ninguna". Sin la distincion no se puede saber si
   *  hay que volver a mirar el papel o no. */
  items: LineaTicketUpdate[] | null;
  /** `null` es real, no un descuido: la columna admite NULL y un ticket sin
   *  fecha de creacion tiene que poder existir, porque es justamente el que
   *  mas importa ver (no se puede calcular su antiguedad). Pintar `null` como
   *  fecha da "Invalid Date", que se lee como un dato y no como una falta, asi
   *  que quien lo use tiene que decidir que mostrar, no confiar en el tipo. */
  created_at: string | null;
  // Trazabilidad de la extraccion. `confidence` es null en captura manual: no
  // hay confianza que medir, y un 0.000 contaminaria el promedio de la IA.
  confidence: string | null;
  confidence_source: ConfidenceSource | string | null;
  extraction_status: ExtractionStatus;
  source_type: SourceType | string | null;
  source_file: string | null;
  /** SHA-256 de los bytes del comprobante, o null en captura manual.
   *
   *  Es lo que hace idempotente la carga (el mismo archivo dos veces devuelve el
   *  mismo ticket) y lo que permite verificar que el documento guardado es
   *  exactamente ese archivo.
   *
   *  La UI lo usa para una cosa concreta: explicar por que un archivo salio de
   *  la carpeta de entrada. El escaner borra un comprobante solo cuando sus
   *  bytes estan guardados con el mismo hash, y sin este campo el operador ve
   *  "se borro" sin poder ver que no se perdio nada.
   */
  source_hash: string | null;
  /** Si el comprobante original quedo guardado, y donde ir a verlo.
   *
   *  Sin esto, la cola de revision y el muestreo dicen "contrasta contra el
   *  documento original" sin que haya documento: el sistema lo leia y lo
   *  tiraba. Con esto, la pregunta del muestreo ("¿coincidio con el papel?")
   *  tiene con que responderse.
   *
   *  `tiene_documento: false` NO es un fallo del sistema. Es lo normal en
   *  captura manual, que no viene de un archivo, y tambien lo que queda de una
   *  captura anterior a que existiera el almacenamiento. Son dos causas que
   *  piden cosas distintas y ninguna es "el sistema esta roto", asi que la
   *  pantalla debe poder distinguirlas en vez de tratar `false` como error. */
  tiene_documento: boolean;
  /** Relativo y sin host a proposito: el front y la API pueden no estar en el
   *  mismo origen, y un host aqui seria una URL que funciona hoy y se rompe
   *  al primer proxy. `null` cuando `tiene_documento` es `false`. */
  documento_url: string | null;
  /** Bytes. Permite avisar el peso antes de descargar, que en un celular con
   *  datos es la diferencia entre abrir el comprobante y no abrirlo. */
  documento_tamano: number | null;
  validation_errors: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_notes: string | null;
  pais: string | null;
  identificacion_fiscal: string | null;
  folio: string | null;
  metodo_pago: string | null;
  /** Los cinco datos fiscales del CFDI. `null` es real: un ticket de foto no
   *  trae XML y por eso no hay UUID fiscal ni uso de CFDI. `estado_deducibilidad`
   *  dice que se puede afirmar hoy con el papel que hay, y lo decide el servidor
   *  (`deducibilidad_mx`), no la pantalla. */
  uuid_fiscal: string | null;
  uso_cfdi: string | null;
  metodo_pago_sat: string | null;
  forma_pago_sat: string | null;
  estado_deducibilidad: string | null;
  link_facturacion: string | null;
  hash_duplicado: string | null;
  /** Aviso calculado antes de persistir. No es un veredicto. */
  advertencia_duplicado_fiscal: string | null;
  estado_conciliacion: string | null;
  /** Liquidación del ticket (3B/3C, migración 0033). Los calcula el servidor
   *  al aplicar/revertir una asignación; la pantalla solo los muestra, nunca
   *  los recalcula. Opcionales para que una respuesta antigua sin estos campos
   *  siga tipando: sin ellos el estado se lee como 'pendiente_pago'. */
  paid_amount?: string | null;
  payment_status?: EstadoPagoTicket | string | null;
  last_payment_at?: string | null;
  periodo_cerrado_override: boolean;
  periodo_cerrado_motivo: string | null;
  periodo_cerrado_autorizado_por: string | null;
  periodo_cerrado_autorizado_at: string | null;
}

export interface TicketReviewQueue {
  company_id: string | null;
  total_open: number;
  /** Conteos globales por estado. No cambian al filtrar, para que el badge no salte. */
  por_estado: Partial<Record<ExtractionStatus, number>>;
  antiguedad_promedio_dias: number | null;
  tickets: Ticket[];
}

export interface TicketReviewRequest {
  action: 'approve' | 'reject';
  provider_name?: string;
  provider_tax_id?: string;
  total_amount?: string;
  tax_amount?: string;
  /** El subtotal y el IEPS son lo que hace aprobable un comprobante con IVA+IEPS:
   *  sin ellos, el gate corre `subtotal + IVA + IEPS == total` sobre numeros que
   *  la persona no puede escribir y el approve falla siempre. */
  subtotal?: string;
  ieps_amount?: string;
  expense_date?: string;
  notes?: string;
}

// ---------------------------------------------------------------------------
// Muestreo de exactitud
// ---------------------------------------------------------------------------
//
// El veredicto de una revision de muestreo NO corrige el ticket. Solo dice si
// la extraccion coincidia con el papel. Si la muestra pudiera cambiar un total,
// la exactitud medida dependeria de quien reviso, y dejaria de medir el
// automatismo: estariamos midiendo a la persona.

export type SpotCheckStatus = 'PENDIENTE' | 'CORRECTO' | 'INCORRECTO';

/** Los unicos campos que se pueden marcar como mal leidos.
 *
 *  `category` NO esta, a proposito. La categoria la pone el usuario cuando
 *  clasifica el gasto, no la lee la IA del papel: un papel no dice "esto es
 *  alimento". Marcarla aqui seria medir algo que el sistema no hizo. */
export type SpotCheckField =
  | 'provider_name'
  | 'provider_tax_id'
  | 'total_amount'
  | 'tax_amount'
  | 'expense_date'
  | 'subtotal';

export interface SpotCheckItem {
  ticket: Ticket;
  spot_check_status: SpotCheckStatus;
  spot_checked_at: string | null;
  spot_check_notes: string | null;
  spot_check_wrong_fields: SpotCheckField[];
}

export interface SpotCheckQueue {
  company_id: string | null;
  /** Conteo global, no recortado por el limite de la lista. Una cola de 200
   *  con `limit=50` tiene que decir 200, no 50. */
  total_pendientes: number;
  total_revisados: number;
  aciertos: number;
  incorrectos: number;
  antiguedad_promedio_dias: number | null;
  tickets: SpotCheckItem[];
}

export interface SpotCheckRequest {
  correct: boolean;
  campos_incorrectos?: SpotCheckField[];
  notes?: string;
}

/** Que se puede concluir con la evidencia reunida. Los cuatro se muestran con
 *  texto y color distintos: "sin evidencia" y "no cumple" no pueden verse
 *  igual, porque significan cosas opuestas. */
export type Veredicto = 'SIN_EVIDENCIA' | 'CUMPLE' | 'NO_CUMPLE' | 'INCONCLUYENTE';

export interface ExactitudPorOrigen {
  origen: string;
  revisados: number;
  aciertos: number;
  incorrectos: number;
  pendientes: number;
  /** `null` cuando nadie miró. No es un cero: no mirar no es fallar. */
  exactitud: number | null;
  intervalo_inferior: number | null;
  intervalo_superior: number | null;
  veredicto: Veredicto;
  /** Por qué no se puede afirmar aún, o qué falta para poder hacerlo. Viene
   *  como texto porque la acción depende de la razón. */
  motivo_faltante: string;
  total_revisiones_necesarias: number | null;
  campo_mas_fallido: string | null;
  conteo_por_campo: Record<string, number>;
}

export interface ReporteExactitud {
  company_id: string | null;
  objetivo: number;
  nivel_confianza: number;
  /** El PEOR veredicto por origen, no el promedio. Un sistema que falla en una
   *  vía de captura no cumple el objetivo aunque la otra sea perfecta. */
  veredicto_global: Veredicto;
  explicacion: string;
  por_origen: ExactitudPorOrigen[];
}

// ---------------------------------------------------------------------------
// Informe de cierre mensual — `GET /reports/cierre-mensual`
// ---------------------------------------------------------------------------
//
// Estos tipos son COPIA de `app/schemas/reporte.py`, no una interpretacion. La
// razon es que el preview y el PDF salen del MISMO objeto serializado
// (contrato §5.2): si el front reescribiera los campos a su manera, el contador
// veria dos numeros distintos en la misma pantalla.
//
// Cada importe es `string`, no `number`, y no es descuido: el backend los
// serializa desde `Decimal` y un `number` en JavaScript no representa 234.00 de
// forma exacta. `0.1 + 0.2 !== 0.3` en binario, y aqui la aritmetica decide si
// un periodo cuadra. Para sumar se usa `parsearMonto`.

/** El mes anterior, para comparar. */
export interface ComparativoMes {
  nombre_anterior: string;
  monto_anterior: string;
  tickets_anterior: number;
  diferencia: string | null;
  /** `number` y no `string` porque NO es un importe: es un porcentaje que el
   *  backend ya calculo como float. Solo se muestra. */
  diferencia_pct: number | null;
  /** `false` cuando el mes anterior esta en curso: comparar 6 dias contra 31
   *  produce una caida que no existe, y el backend lo dice con esto. */
  conclusivo: boolean;
  nota: string | null;
}

/** Una categoria del gasto.
 *
 *  Las claves son las que emite `analitica.por_categoria`: `clave`, `etiqueta`,
 *  `monto`, `tickets`, `porcentaje`, `variable`, `sin_clasificar`.
 *
 *  ## AVISO QUE ESTA EN EL CODIGO Y NO EN ESTE ARCHIVO
 *  El PDF lee `cat.get("categoria")` (reporte_cierre.py:720) y esta clave NO
 *  existe: por eso el PDF imprime "sin clasificar" en todas las categorias.
 *  Ver `docs/known-issues.md`. Aqui se lee `etiqueta`, que es la que si viene. */
export interface CategoriaGastoInforme {
  clave: string;
  etiqueta: string;
  monto: string;
  tickets: number;
  porcentaje: number;
  variable: boolean;
  sin_clasificar: boolean;
}

/** Un hallazgo del informe. `tono` es libre en el backend: `neutro` en el caso
 *  real. Se pinta tal cual y sin inventar una paleta que el backend no emite. */
export interface Hallazgo {
  tipo: string;
  titulo: string;
  detalle: string;
  tono: string;
}

export interface ResumenGasto {
  total: string;
  tickets: number;
  por_categoria: CategoriaGastoInforme[];
  comparativo: ComparativoMes | null;
}

export interface SeccionConciliacion {
  por_estado: Record<string, number>;
  conciliados: number;
  sin_conciliar: number;
  monto_discrepancias: string;
  /** Gastos de este periodo cuyo pago cae en otro mes. Son las partidas
   *  conciliatorias: la contabilidad (devengo) y el banco (pago) dicen meses
   *  distintos y las dos fechas son ciertas. No es un error de captura. */
  pagados_en_otro_periodo_tickets: number;
  pagados_en_otro_periodo_monto: string;
}

/** R5: los dos numeros van separados porque son afirmaciones de distinta fuerza.
 *  `leido_por_el_sistema` y `verificado_por_una_persona` jamas se suman ni se
 *  presentan como un solo "revisados". */
export interface SeccionLectura {
  leido_por_el_sistema: number;
  verificado_por_una_persona: number;
  pendiente_de_revision: number;
}

/** Conteos y NO porcentajes: un "% firmado" sin denominador es R1 incumplido. */
export interface SeccionVerificacionHumana {
  en_muestra: number;
  revisadas: number;
  firmadas: number;
  pendientes_de_firmar: number;
  revisores: string[];
  ultima_verificacion: string | null;
}

export interface SeccionPendientes {
  sin_categoria_tickets: number;
  sin_categoria_monto: string;
  sin_conciliar_tickets: number;
  sin_conciliar_monto: string;
  discrepancias_abiertas: number;
  discrepancias_monto: string;
  /** Gastos cuya `expense_date` NO vino del papel: es el dia de la captura, no el
   *  de la compra. No se suman al total del periodo ni a ninguna categoria, y por
   *  eso se reportan aparte. Hasta que alguien escriba la fecha mirando el
   *  comprobante no se sabe de que mes es este gasto. */
  sin_fecha_tickets: number;
  sin_fecha_monto: string;
  /** `@computed_field` en el backend: derivado de los cuatro de arriba. */
  hay_pendientes: boolean;
  /** Los motivos nombrados, no "hay pendientes". `null` cuando no hay ninguno. */
  motivo: string | null;
}

/** Los cuatro estados del periodo.
 *
 *  `CIERRE_DISPONIBLE` y `CERRADO_CON_PENDIENTES` son los que hacen que
 *  `cerrado` (el hecho) y `puebe_cerrarse` (lo que R3 permite afirmar) puedan
 *  discrepar: alguien cerro enero y despues metio un ticket de enero. Con tres
 *  estados eso se reportaba como "no cierra", que es falso —enero SI esta
 *  cerrado en el registro— y tapaba el hallazgo mas util del informe. */
export type EstadoPeriodo =
  | 'CIERRE_DISPONIBLE'
  | 'CERRADO'
  | 'CERRADO_CON_PENDIENTES'
  | 'NO_CIERRA';

export interface ReporteCierreMensual {
  empresa_id: string;
  empresa_nombre: string;
  empresa_tax_id: string;
  periodo: string;
  periodo_inicio: string;
  periodo_fin: string;
  /** No es `emitido_en`: es la fecha derivada del periodo. Un informe cuya fecha
   *  fuera la hora de reloj no valdria como evidencia (R4). */
  fecha_referencia: string;
  firmado_por: string;

  gasto: ResumenGasto;
  hallazgos: Hallazgo[];
  conciliacion: SeccionConciliacion;
  /** `null` cuando no hay evidencia. NO es `0%`: R7 dice "no disponible", y un
   *  cero se lee como "se midio y fallo". */
  exactitud: ReporteExactitud | null;
  exactitud_disponible: boolean;
  /** R2: la advertencia va en la PRIMERA pagina, no como nota al pie. */
  advertencia_principal: string | null;

  lectura: SeccionLectura;
  verificacion: SeccionVerificacionHumana;
  pendientes: SeccionPendientes;

  /** HECHOS de `cierres_periodo`. */
  cerrado: boolean;
  cerrado_por: string | null;
  /** `@computed_field`: derivado de `pendientes.hay_pendientes`. */
  puede_cerrarse: boolean;
  estado_periodo: EstadoPeriodo;
}

export interface TicketCreate {
  company_id: string;
  provider_name: string;
  provider_tax_id?: string;
  total_amount: string;
  tax_amount?: string;
  expense_date: string;
  category?: string;
  /** La cuenta elegida del catalogo. El texto `category` se deriva en el server. */
  tipo_gasto_id?: string | null;
  raw_text?: string;
}

export interface LineaTicketUpdate {
  description?: string;
  quantity?: string;
  unit_price?: string;
  total?: string;
}

export interface TicketUpdate {
  provider_name?: string;
  provider_tax_id?: string;
  total_amount?: string;
  tax_amount?: string;
  expense_date?: string;
  category?: string;
  tipo_gasto_id?: string | null;
  raw_text?: string;
  /** El subtotal entra en la correccion: sin el, `subtotal + IVA == total` no
   *  se puede comprobar despues de corregir el total a mano. */
  subtotal?: string;
  /** El IEPS entra en la correccion por lo mismo que el subtotal, y porque es el
   *  dato que hace que un ticket con IVA e IEPS pueda aprobarse sin que alguien
   *  tenga que inventar un IVA para que la cuenta cuadre. */
  ieps_amount?: string;
  /** Las lineas del comprobante. Sin esto el inventario por foto no tiene
   *  entrada: la ruta OCR llega con `items` en null y no habia por donde cargarlas. */
  items?: LineaTicketUpdate[];
}

/** Debe coincidir con app/core/enums.py::TipoMovimientoBancario (3C).
 *  La lista anterior traía valores que el backend nunca produce
 *  ('traspaso_entre_cuentas', 'deposito_cliente', 'devolucion',
 *  'no_identificado') y le faltaba 'abono_operativo': clasificar con uno de
 *  esos valores era un 422. */
export type TipoMovimientoBancario =
  | 'cargo_operativo'
  | 'abono_operativo'
  | 'transferencia_interna'
  | 'pago_tarjeta'
  | 'fondeo_caja_chica'
  | 'retiro_caja_chica'
  | 'comision_bancaria'
  | 'interes_bancario'
  | 'impuesto_bancario'
  | 'ajuste_bancario'
  | 'pendiente_clasificar';

export interface BankTransaction {
  id: string;
  company_id: string;
  transaction_date: string;
  amount: string;
  description: string;
  reference: string | null;
  is_reconciled: boolean;
  created_at: string;
  movement_kind?: TipoMovimientoBancario | string;
  movement_kind_source?: string;
  movement_kind_confidence?: string | null;
  counterparty_bank_transaction_id?: string | null;
  related_caja_chica_id?: string | null;
  related_payment_source_id?: string | null;
  exclude_from_reconciliation?: boolean;
  classification_notes?: string | null;
  classified_by?: string | null;
  classified_at?: string | null;
  cuenta_id?: string | null;
  cuenta_masked?: string | null;
  cuenta_ultimos4?: string | null;
}

export interface BankTransactionClassificationUpdate {
  movement_kind: TipoMovimientoBancario;
  exclude_from_reconciliation?: boolean | null;
  related_caja_chica_id?: string | null;
  related_payment_source_id?: string | null;
  classification_notes?: string | null;
}

export interface BankTransferLinkRequest {
  counterparty_transaction_id: string;
  notes?: string | null;
}

/** Debe coincidir con app/core/enums.py::TipoFuentePago (3C).
 *  La lista anterior traía 'tarjeta', que el backend no acepta: las tarjetas
 *  son 'tarjeta_credito' o 'tarjeta_debito', y crear una fuente 'tarjeta'
 *  era un 422. */
export type TipoFuentePago =
  | 'cuenta_bancaria'
  | 'caja_chica'
  | 'tarjeta_credito'
  | 'tarjeta_debito'
  | 'efectivo'
  | 'otro';
export interface PaymentSource {
  id: string;
  company_id: string;
  tipo: TipoFuentePago;
  nombre: string;
  moneda: string;
  activo: boolean;
  bank_account_id: string | null;
  caja_chica_id: string | null;
  referencia_masked: string | null;
  cuenta_bancaria_masked?: string | null;
  cuenta_bancaria_ultimos4?: string | null;
  caja_chica_nombre?: string | null;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaymentSourceCreate {
  tipo: TipoFuentePago;
  nombre: string;
  moneda?: string;
  bank_account_id?: string | null;
  caja_chica_id?: string | null;
  referencia_masked?: string | null;
}

export interface PaymentSourceUpdate {
  nombre?: string;
  moneda?: string;
  referencia_masked?: string | null;
  activa?: boolean | null;
}

export type EstadoPagoTicket = 'pendiente_pago' | 'parcialmente_pagado' | 'pagado' | 'sobrepagado';
export type EstadoAsignacionPago = 'aplicado' | 'revertido';

export interface PaymentAllocation {
  id: string;
  company_id: string;
  ticket_id: string;
  payment_source_id: string;
  payment_source_nombre?: string | null;
  payment_source_tipo?: string | null;
  bank_transaction_id?: string | null;
  bank_transaction_amount?: string | null;
  bank_transaction_date?: string | null;
  bank_transaction_referencia?: string | null;
  bank_transaction_cuenta_masked?: string | null;
  bank_transaction_cuenta_ultimos4?: string | null;
  movimiento_caja_id?: string | null;
  movimiento_caja_tipo?: string | null;
  allocated_amount: string;
  currency: string;
  allocation_date: string;
  status: EstadoAsignacionPago;
  notes?: string | null;
  created_by?: string | null;
  created_at?: string | null;
  reverted_by?: string | null;
  reverted_at?: string | null;
  idempotency_key?: string | null;
  source_hash?: string | null;
}

export interface PaymentAllocationApplyRequest {
  ticket_id: string;
  payment_source_id: string;
  bank_transaction_id?: string | null;
  movimiento_caja_id?: string | null;
  allocated_amount: string;
  currency?: string;
  allocation_date: string;
  notes?: string | null;
  idempotency_key?: string | null;
}

/** Debe coincidir con app/schemas/payment_allocation.py::PaymentAllocationResult.
 *  Antes decía `applied_amount` y le faltaban `payment_source_id` y `status`:
 *  el servidor devuelve `allocated_amount`. */
export interface PaymentAllocationResult {
  allocation_id: string;
  ticket_id: string;
  payment_source_id: string;
  status: EstadoAsignacionPago;
  allocated_amount: string;
  ticket_paid_amount: string;
  ticket_payment_status: EstadoPagoTicket;
  idempotent: boolean;
}

/** Body de POST /payment-allocations/{id}/revert.
 *  Debe coincidir con app/schemas/payment_allocation.py::PaymentAllocationRevertIn. */
export interface PaymentAllocationRevertRequest {
  allocation_id: string;
  reason?: string | null;
}

export interface BankTransactionCreate {
  company_id: string;
  transaction_date: string;
  amount: string;
  description: string;
  reference?: string;
}

export interface BankTransactionUpdate {
  transaction_date?: string;
  amount?: string;
  description?: string;
  reference?: string;
  is_reconciled?: boolean;
}

export interface BankTransactionRow {
  transaction_date: string;
  amount: string;
  description: string;
  reference: string | null;
}

/** Banco del catalogo global. Solo el nombre y los alias son publicos. */
export interface Banco {
  id: string;
  nombre: string;
  alias: string;
  activo: boolean;
  created_at: string;
}

export interface BancoCreate {
  nombre: string;
  alias?: string;
}

/** Solo se manda lo que cambia: el PATCH usa `exclude_unset` en el servidor. */
export interface BancoUpdate {
  nombre?: string;
  alias?: string;
  activo?: boolean;
}

/** Cuenta de la empresa: el servidor NUNCA devuelve numero ni CLABE completos. */
export interface CuentaBancaria {
  id: string;
  company_id: string;
  banco_id: string;
  banco_nombre: string | null;
  alias: string;
  numero_cuenta_masked: string | null;
  ultimos4: string;
  clabe_masked: string | null;
  activa: boolean;
  created_at: string;
}

export interface CuentaCreate {
  banco_id: string;
  alias: string;
  numero_cuenta: string;
  clabe?: string;
}

/** `banco_id` no se puede cambiar: mover una cuenta de banco es registrarla. */
export interface CuentaUpdate {
  alias?: string;
  numero_cuenta?: string;
  clabe?: string;
  activa?: boolean;
}

export interface FilaPropuesta {
  indice: number;
  transaction_date: string;
  amount: string;
  description: string;
  reference: string | null;
  saldo: string | null;
  confianza: string;
  motivos: string[];
  requiere_revision: boolean;
}

export interface CandidatoCuenta {
  cuenta_id: string;
  banco_id: string;
  banco_nombre: string;
  cuenta_numero_masked: string | null;
  clabe_masked: string | null;
  ultimos4: string;
  coincidencia: string;
  motivos: string[];
}

export interface EstadoCuentaPreview {
  preview_token: string;
  candidatos: CandidatoCuenta[];
  cuenta_id: string;
  banco_id: string;
  banco_nombre: string;
  cuenta_numero_masked: string | null;
  clabe_masked: string | null;
  ultimos4: string;
  coincidencia: string;
  requiere_confirmacion_cuenta: boolean;
  seleccion_requerida: boolean;
  banco_detectado: string | null;
  cuenta_detectada: string | null;
  documento_sha256: string;
  fuente: string;
  filas: FilaPropuesta[];
}

export interface FilaConfirmada {
  indice: number;
  transaction_date: string;
  amount: string;
  description: string;
  reference: string | null;
}

export interface ConfirmarEstadoCuentaRequest {
  preview_token: string;
  cuenta_confirmada: boolean;
  filas: FilaConfirmada[];
}

export interface ConfirmarEstadoCuentaResponse {
  creadas: number;
  omitidas_duplicadas: number;
  cuenta_id: string;
  banco_nombre: string;
  documento_sha256: string;
  revisada_por: string;
}

export interface TicketExtractionResult {
  provider_name: string;
  provider_tax_id: string | null;
  total_amount: string;
  tax_amount: string;
  expense_date: string;
  category: string | null;
  raw_text: string;
}

export interface Reconciliation {
  id: string;
  ticket_id: string | null;
  bank_transaction_id: string | null;
  match_status: string;
  matched_at: string;
  revisado_por?: string | null;
  revisado_at?: string | null;
  ticket?: Ticket;
  bank_transaction?: BankTransaction;
  /**
   * `null` = no se pudo comprobar (falta un lado del cruce), NUNCA `0`.
   * Es la misma distincion que usa el informe de cierre: `exactitud: null` es
   * "no disponible", no "se midio y dio cero".
   *
   * Los calcula el BACKEND (`computed_field` en `ReconciliationResponse`).
   * Antes no existian en esta respuesta y la tabla los pedia igual: salia
   * `$NaN`. La pantalla no los calcula, porque es aritmetica de negocio y
   * belongs a un solo lugar.
   */
  amount_diff?: string | null;
  date_diff_days?: number | null;
}

export interface ReconciliationRunRequest {
  company_id: string;
  date_from?: string;
  date_to?: string;
  amount_tolerance?: string;
  date_tolerance_days?: number;
}

export interface ReconciliationMatchDetail {
  ticket_id: string;
  ticket_provider: string;
  ticket_amount: string;
  ticket_date: string;
  bank_transaction_id: string;
  bank_description: string;
  bank_amount: string;
  bank_date: string;
  match_status: string;
  amount_diff: string;
  date_diff_days: number;
}

export interface ReconciliationRunResponse {
  total_tickets: number;
  total_bank_transactions: number;
  perfect_matches: number;
  manual_review: number;
  discrepancies: number;
  unmatched_tickets: number;
  unmatched_bank_transactions: number;
  matches: ReconciliationMatchDetail[];
}

export interface AccountingMapping {
  id: string;
  company_id: string;
  software_name: string;
  column_mappings: Record<string, string>;
  created_at: string;
}

export interface AccountingMappingCreate {
  company_id: string;
  software_name: string;
  column_mappings: Record<string, string>;
}

// ---------------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------------
//
// Las formas del dashboard viven en `types/dashboard.ts`, no aqui. Se movieron
// cuando se reescribio la pantalla: la version anterior metia en este archivo un
// `PeriodStats` con doce campos que la pantalla nueva ya no pide, y dejarlo
// описaba un API que no existe. Un tipo que describe una respuesta vieja hace
// que un cambio en el servidor parezca un bug en el cliente.

// ---------------------------------------------------------------------------
// Caja chica y huella fiscal
// ---------------------------------------------------------------------------
//
// Espejo de `app/schemas/caja_chica.py`. Los importes siguen siendo `string`:
// vienen de `Decimal`, y el saldo de una caja se decide en centavos. El front
// NO suma movimientos ni calcula `saldo_bajo_umbral`: los dos los afirma el
// backend, y dos clientes calculando el umbral por su cuenta podrian defender
// dos verdades distintas con el mismo saldo.

export type EstadoCaja = 'abierta' | 'en_revision' | 'cerrada';
export type TipoMovimientoCaja = 'apertura' | 'reposicion' | 'gasto_ticket' | 'ajuste' | 'cierre';
export type OrigenFondo = 'efectivo' | 'banco';

export interface CajaChicaResponse {
  id: string;
  company_id: string;
  responsable_id: string;
  nombre: string;
  monto_inicial: string;
  saldo_actual: string;
  umbral_alerta: string;
  estado: EstadoCaja;
  opened_at: string;
  closed_at: string | null;
  /** Conteo de una persona y diferencia calculada en servidor. `null` no es
   *  cero: es \"se cerro sin contar\". */
  efectivo_contado: string | null;
  diferencia_cierre: string | null;
  /** `@computed_field` del servidor. No se re calcula aqui. */
  saldo_bajo_umbral: boolean;
}

export interface CajaChicaCreate {
  company_id: string;
  responsable_id: string;
  nombre: string;
  monto_inicial: string;
  umbral_alerta?: string;
}

export interface CajaChicaUpdate {
  nombre?: string;
  umbral_alerta?: string;
  responsable_id?: string;
}

export interface MovimientoCajaCreate {
  company_id?: string;
  tipo: TipoMovimientoCaja;
  monto: string;
  origen_fondo?: OrigenFondo;
  banco_nombre?: string;
  referencia_bancaria?: string;
  ticket_id?: string;
  notas?: string;
  /** Instante ISO. Solo lo exige el backend en un movimiento de `cierre`. */
  closed_at?: string;
  /** `ajuste` no tiene signo propio: el signo vive aqui. */
  resta?: boolean;
}

export interface MovimientoCajaResponse {
  id: string;
  company_id: string;
  caja_chica_id: string;
  ticket_id: string | null;
  tipo: TipoMovimientoCaja;
  origen_fondo: OrigenFondo | null;
  banco_nombre: string | null;
  referencia_bancaria: string | null;
  monto: string;
  notas: string | null;
  created_by: string;
  created_at: string;
}

export interface CajaChicaConMovimientos extends CajaChicaResponse {
  movimientos: MovimientoCajaResponse[];
}

export interface CierreCajaRequest {
  closed_at?: string;
  /** El servidor calcula la diferencia; el navegador solo la muestra. */
  efectivo_contado?: string;
}

/** Una reposicion desde banco y, si existe, el cargo que la explica. */
export interface ReposicionCruzada {
  movimiento_id: string;
  fecha: string;
  monto: string;
  banco_nombre: string | null;
  referencia_bancaria: string | null;
  bank_transaction_id: string | null;
  fecha_banco: string | null;
  descripcion_banco: string | null;
  resultado: 'CRUZADA' | 'SIN_CRUCE';
}

/** Solo lectura: no es la conciliacion de tickets ni marca el banco. */
export interface ConciliacionCajaResponse {
  company_id: string;
  caja_chica_id: string;
  reposiciones: ReposicionCruzada[];
  cruzadas: number;
  sin_cruzar: number;
  total_cruzado: string;
  total_sin_cruzar: string;
  advertencia: string | null;
}

export interface BuscarDuplicadoRequest {
  company_id: string;
  provider_tax_id?: string;
  folio?: string;
  expense_date: string;
  total_amount: string;
  excluir_ticket_id?: string;
}

export interface DuplicadoFiscalItem {
  ticket_id: string;
  company_id: string;
  provider_name: string;
  provider_tax_id: string | null;
  folio: string | null;
  expense_date: string;
  total_amount: string;
  hash_duplicado: string | null;
  estado_conciliacion: string | null;
  source_file: string | null;
  created_at: string | null;
}

export interface DuplicadoFiscalResponse {
  es_duplicado: boolean;
  hash_duplicado: string | null;
  candidatos: DuplicadoFiscalItem[];
  mensaje: string;
}

export interface GrupoDuplicados {
  hash_duplicado: string | null;
  /** El primero es el original; el resto no cuenta dos veces. */
  tickets: DuplicadoFiscalItem[];
  monto_total: string;
}

export interface ResumenDuplicados {
  company_id: string;
  grupos: GrupoDuplicados[];
  /** El backend ya descontó los reenvíos. No se vuelve a sumar aqui. */
  total_conciliado_sin_duplicados: string;
  advertencia: string | null;
}