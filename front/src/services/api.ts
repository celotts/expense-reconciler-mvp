// API Service Layer
import type {
  Company, CompanyCreate, CompanyUpdate,
  Ticket, TicketCreate, TicketUpdate, TicketReviewQueue, TicketReviewRequest,
  SpotCheckQueue, SpotCheckItem, SpotCheckRequest, SpotCheckStatus,
  ReporteExactitud,
  BankTransaction, BankTransactionCreate, BankTransactionUpdate, BankTransactionRow,
  BankTransactionClassificationUpdate, BankTransferLinkRequest,
  PaymentSource, PaymentSourceCreate, PaymentSourceUpdate, TipoFuentePago,
  PaymentAllocation, PaymentAllocationApplyRequest, PaymentAllocationRevertRequest,
  PaymentAllocationResult,
  Banco, CuentaBancaria, CuentaCreate, BancoCreate, BancoUpdate, CuentaUpdate,
  EstadoCuentaPreview, ConfirmarEstadoCuentaRequest, ConfirmarEstadoCuentaResponse,
  TicketExtractionResult,
  Reconciliation, ReconciliationRunRequest, ReconciliationRunResponse,
  AccountingMapping, AccountingMappingCreate,
  ReporteCierreMensual,
} from '../types/api';
import type { Categoria, DashboardResponse } from '../types/dashboard';
import type {
  DigitalizacionDirectorio,
  ScanConfig, ScanCorrida, ScanFileDetail, ScanFilePage, ScanIaEstado, ScanItem, ScanOcrEstado,
  ScanRequest, ScanResultado, ScanStats, ScanStatus,
} from '../types/scan';
import { estaVencido, leerToken, notificarCaducidad, SesionVencida } from './sesion';

const API_BASE = import.meta.env.VITE_API_URL || '/api/v1';

const CLAVE_EMPRESA_ACTIVA = 'empresa_activa_id';

/** Un solo sitio para la empresa activa del cliente.
 *
 *  El backend exige `X-Company-ID` en caja y duplicados y lo valida contra las
 *  membresias de la BD. Si el header lo pusiera cada pantalla, una pantalla
 *  nueva nacería sin el y el fallo se vería como un 409 inexplicable; si el
 *  navegador guardara la empresa en cada componente, dos pestañas podrían
 *  defender empresas distintas con el mismo token. Por eso el valor vive aqui
 *  y `fetchApi` lo inyecta en un solo punto.
 *
 *  `localStorage` se lee con cuidado: los verificadores corren en Node y no
 *  tienen esa API, y un almacenamiento bloqueado no puede impedir que la app
 *  arranque. Guardar es una comodidad (recordar la eleccion al recargar), no
 *  la defensa: la defensa la hace el servidor en cada peticion.
 */
let empresaActivaEnMemoria: string | null = null;

function empresaGuardada(): string | null {
  if (empresaActivaEnMemoria) return empresaActivaEnMemoria;
  try {
    return typeof localStorage === 'undefined'
      ? null
      : localStorage.getItem(CLAVE_EMPRESA_ACTIVA);
  } catch {
    return null;
  }
}

export function fijarEmpresaActiva(companyId: string | null): void {
  empresaActivaEnMemoria = companyId;
  try {
    if (typeof localStorage === 'undefined') return;
    if (companyId) localStorage.setItem(CLAVE_EMPRESA_ACTIVA, companyId);
    else localStorage.removeItem(CLAVE_EMPRESA_ACTIVA);
  } catch {
    // Almacenamiento sin espacio o deshabilitado: la memoria de esta pestaña
    // basta mientras dure. Al recargar, el contexto volvera a elegir.
  }
}

export function empresaActivaGuardada(): string | null {
  return empresaGuardada();
}

function cabeceraDeEmpresa(): Record<string, string> {
  const companyId = empresaGuardada();
  return companyId ? { 'X-Company-ID': companyId } : {};
}

/** Lo que hay que aadirle a una peticion que no es solo metodo y cuerpo. */
interface OpcionesPeticion extends RequestInit {
  /** Esta peticion NO espera token.
   *
   *  La usa el login, y la unica razon de que exista es el 401: un 401 de
   *  "correos y contrasena incorrectos" y un 401 de "la sesion termino" son el
   *  mismo numero y la misma pantalla, pero significan cosas opuestas. Si el
   *  login usara el camino normal, un contrasena equivocado expulsaria al
   *  usuario de la pantalla de entrar y lo mandaria a una pantalla de
   *  "vuelve a entrar" que no tiene sentido porque nunca entro. */
  sinToken?: boolean;
  /** La contrasena de quien administra, para las operaciones que comprometen
   *  a otra cuenta. NO se guarda: solo viaja en este header, en esta peticion.
   *  Un campo en el cuerpo habria que declararlo en cada schema y acabaria en
   *  un log; aqui sale del mismo sitio que el token. */
  contrasenaActual?: string;
  /** Esta peticion ES el cierre de sesion, asi que un 401 no es una caducidad
   *  que haya que avisar: significa que el token ya no servia, que es justo lo
   *  que se queria. Sin esto, pulsar "Salir" con un token viejo mostraria el
   *  aviso de "no se guardo nada" de una transaccion que nadie intento. */
  sinAviso401?: boolean;
}

/** La cabecera de autorizacion, o `null` si no hay token que mandar.
 *
 *  `null` y no `Bearer ` a secas: mandar "Bearer" sin token hace que el
 *  servidor responda "el token no es valido" en vez de "falta el token", que
 *  son diagnosticos distintos y el segundo es el que dice la verdad. */
function cabeceraDeAutorizacion(): Record<string, string> {
  const token = leerToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** La peticion cruda, con token y con manejo de 401.
 *
 *  Se exporta para que `auth.ts` la use, y es la unica via de salida: el login
 *  tiene que pasar por aqui en vez de por un `fetch` suelto, porque es aqui
 *  donde se decide que es un 401 de "sesion caduco" y donde se tira el token. Un
 *  `fetch` suelto en el login se saltaria las dos cosas, y un 401 ahi se
 *  leeria como credenciales malas, que es la unica mentira que este flujo no
 *  debe contar. */
async function peticion<T>(endpoint: string, options: OpcionesPeticion = {}): Promise<{ datos: T; cabeceras: Headers }> {
  const { sinToken, contrasenaActual, sinAviso401, ...resto } = options;

  // Un `FormData` NO lleva `Content-Type`. El navegador tiene que ponerlo
  // porque es el unico que sabe donde va el boundary que separa las partes del
  // multipart; si se lo pone uno a mano, sin ese boundary, el servidor no
  // encuentra el archivo y responde 422 a una subida que el navegador si
  // mando. Por eso la decision se toma con `instanceof` y no "poniendo un
  // header vacio": un `Content-Type: ''` tambien lo rompe.
  const esFormulario = typeof FormData !== 'undefined' && resto.body instanceof FormData;

  const cabeceras: Record<string, string> = {
    ...(esFormulario ? {} : { 'Content-Type': 'application/json' }),
    ...(sinToken ? {} : cabeceraDeAutorizacion()),
    ...(resto.headers as Record<string, string> | undefined),
    // La contrasena de firma se pone DESPUES de los headers sueltos: una
    // pantalla no puede decidir por su cuenta que ya está verificada.
    ...(sinToken || !contrasenaActual ? {} : { 'X-Contrasena-Actual': contrasenaActual }),
    // La empresa va AL FINAL a proposito: un `headers` suelto en una pantalla
    // no puede decidir por su cuenta que empresa esta activa. El servidor
    // validationaria el header, pero la interfaz podria seguir mostrando otra.
    ...(sinToken ? {} : cabeceraDeEmpresa()),
  };

  // Comprobacion anticipada: si el token ya caduco localmente, no se manda
  // la peticion. Cae en el mismo aviso de caducidad que un 401 del servidor,
  // sin gap de ir y volver, y sobre todo sin que la transaccion caiga en un
  // estado a medio guardar. Modo guardar datos.
  if (!sinToken && !sinAviso401) {
    const token = leerToken();
    if (estaVencido(token)) {
      void import('./sesion').then(m => m.notificarCaducidad(resto.method !== undefined && resto.method !== 'GET'));
      throw new SesionVencida(resto.method !== undefined && resto.method !== 'GET');
    }
  }

  const response = await fetch(`${API_BASE}${endpoint}`, {
    ...resto,
    headers: cabeceras,
  });

  if (response.status === 401 && !sinToken && !sinAviso401) {
    // Se avisa a la puerta de sesion y ADEMAS se lanza, porque hacen falta las
    // dos cosas y para cosas distintas: el aviso saca el login, y el error le
    // dice a la pantalla que esta fallando que no fue un fallo suyo y que su
    // `catch` no ofrezca "Reintentar", que es la instruccion que hace repetir la
    // transaccion y terminar con dos tickets.
    //
    // Si la peticion no era un GET, ademas se marca como transaccion intentada:
    // el archivo ya se consumio del selector y el trabajo no quedo guardado, y
    // el aviso tiene que decirlo o el usuario solo ve "vuelve a entrar" y
    // asume que si se guardo.
    //
    // El token no se borra aqui. Lo borra la puerta, en un solo sitio: si cada
    // peticion lo hiciera por su cuenta, cada una tendria su propio criterio
    // sobre cuando hacerlo, y dos peticiones que fallan a la vez dejarian un
    // estado que ninguna sabe explicar.
    const transaccionIntentada = resto.method !== undefined && resto.method !== 'GET';
    notificarCaducidad(transaccionIntentada);
    throw new SesionVencida(transaccionIntentada);
  }

  if (!response.ok) {
    // El cuerpo NO siempre es JSON: un 500 de uvicorn responde `text/plain`
    // ("Internal Server Error") y `response.json()` revienta. Antes eso se
    // convertia en "Error desconocido", que no dice ni el codigo ni que el
    // servidor cayo: quien lo lee cree que el front no supo que paso y repite
    // la operacion. Se lee como TEXTO y se intenta parsear; si no es JSON, el
    // codigo y el texto son lo unico que hay, y se muestran los dos.
    const texto = await response.text().catch(() => '');
    let detail: unknown;
    try {
      detail = texto ? JSON.parse(texto)?.detail : undefined;
    } catch {
      detail = undefined;
    }
    let mensaje = `Error ${response.status}`;
    if (typeof detail === 'string') {
      mensaje = detail;
    } else if (Array.isArray(detail)) {
      mensaje = detail.map(d => d.msg || d.detail || JSON.stringify(d)).join('; ');
    } else if (detail && typeof detail === 'object') {
      mensaje = (detail as { msg?: string; message?: string }).msg ||
        (detail as { message?: string }).message || JSON.stringify(detail);
    } else if (texto.trim()) {
      mensaje = `${mensaje}: ${texto.trim().slice(0, 200)}`;
    }
    throw new Error(mensaje);
  }

  if (response.status === 204) {
    return { datos: undefined as T, cabeceras: response.headers };
  }

  return { datos: await response.json() as T, cabeceras: response.headers };
}

/** `fetchApi` con el counter del servidor al lado.
 *
 *  El total NO se cuenta aqui: se lee de `X-Total-Count`, que el backend calcula
 *  con los MISMOS filtros que la consulta paginada. Contar lo que vino en la
 *  pagina daria "1 de 1" aunque hubiera 200 filas, y es exactamente el fallo
 *  que la paginacion viene a corregir. Si un endpoint todavia no manda el
 *  header, se usa el largo de la pagina como total honesto: al menos no miente
 *  diciendo que hay mas paginas de las que se pueden recorrer.
 */
export async function fetchApi<T>(endpoint: string, options: OpcionesPeticion = {}): Promise<T> {
  const { datos } = await peticion<T>(endpoint, options);
  return datos;
}

export async function fetchPagina<T>(endpoint: string, options: OpcionesPeticion = {}): Promise<{ items: T[]; total: number }> {
  const { datos, cabeceras } = await peticion<T[]>(endpoint, options);
  const delServidor = Number(cabeceras.get('X-Total-Count'));
  return {
    items: datos,
    total: cabeceras.has('X-Total-Count') && Number.isFinite(delServidor) ? delServidor : datos.length,
  };
}

/** El comprobante original de un ticket, como Blob.
 *
 *  Va aparte de `fetchApi` por la misma razon que `fetchArchivo`: el resultado
 *  son bytes, no JSON, y `response.json()` sobre un PDF revienta.
 *
 *  Devuelve un Blob y no una URL, a proposito. La URL que da el backend es
 *  relativa y sin token, asi que no se puede poner en un `<img src>` ni en un
 *  `iframe`: el endpoint exige cabecera `Authorization` y un `src` no la manda.
 *  Con un `<img src={documento_url}>` el revisor ve un recuadro vacio y no sabe
 *  si el documento no esta o si la peticion fallo, que son dos cosas que se
 *  comprueban de forma distinta.
 *
 *  El backend decide el `Content-Type` que devuelve, y siempre es de una lista
 *  cerrada de tipos que el navegador no puede ejecutar. Por eso el Blob se puede
 *  mostrar sin miedo: lo que el backend decided servir no es codigo. Ver
 *  `app/models/ticket_document.py`.
 *
 *  MEDIDO: hace falta tambien el `Content-Disposition`. El backend sirve un HEIC
 *  como `application/octet-stream` —esta fuera de su lista cerrada de tipos
 *  servibles, a proposito: ningun navegador lo pinta—, asi que para el front un
 *  HEIC y un `.zip` llegan IGUALES y el `type` no los distingue. El nombre del
 *  archivo es lo unico que dice cual es, y sin el quien revisa no puede leer
 *  "esto es una foto de iPhone", que es justo lo que necesita para contrastar
 *  contra el papel. */
export type BlobDocumento = Blob & { disposition: string | null };

export async function fetchDocumento(ticketId: string): Promise<BlobDocumento> {
  const response = await fetch(`${API_BASE}/tickets/${ticketId}/documento`, {
    headers: { ...cabeceraDeAutorizacion() },
  });

  if (response.status === 401) {
    notificarCaducidad(false);
    throw new SesionVencida(false);
  }

  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detalle = error && typeof error.detail === 'string' ? error.detail : null;
    throw new Error(detalle || `Error ${response.status}`);
  }

  const blob = await response.blob();
  // El `Content-Disposition` se pega al `Blob` porque un `Blob` pelado no lo
  // trae, y sin el no hay forma de distinguir un HEIC de cualquier otro octet
  // (ver el docstring de `BlobDocumento`).
  return Object.assign(blob, {
    disposition: response.headers.get('content-disposition'),
  });
}

/** La vista previa del comprobante: el mismo papel en un formato que el
 *  navegador SI pinta.
 *
 *  MEDIDO: un HEIC de iPhone se sirve como `application/octet-stream` (esta fuera
 *  de la lista cerrada de tipos servibles, a proposito), y el navegador no lo
 *  pinta. El muestreo de exactitud consiste en contrastar la lectura contra el
 *  papel, asi que un papel invisible se revisa a ciegas: justo lo contrario de lo
 *  que el producto promete.
 *
 *  El backend convierte a JPEG SOLO para mostrar. El archivo guardado sigue
 *  siendo el HEIC original, byte por byte, y la descarga lo sigue dando: por eso
 *  son dos endpoints y no uno con un parametro. */
export async function fetchVistaPrevia(ticketId: string): Promise<Blob> {
  const response = await fetch(`${API_BASE}/tickets/${ticketId}/documento/vista-previa`, {
    headers: { ...cabeceraDeAutorizacion() },
  });

  if (response.status === 401) {
    notificarCaducidad(false);
    throw new SesionVencida(false);
  }

  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detalle = error && typeof error.detail === 'string' ? error.detail : null;
    throw new Error(detalle || `Error ${response.status}`);
  }

  return response.blob();
}

/** El archivo escaneado de la carpeta, como Blob, y su vista previa.
 *
 *  El mismo patron que `fetchDocumento` / `fetchVistaPrevia`, pero sobre el
 *  registro del escaner (`GET /scan/files/{id}/documento`) y no sobre un
 *  ticket: un archivo "omitido" no tiene ticket y por eso no tenia documento
 *  que mostrar. Los bytes son el original tal como esta en el disco, sin
 *  modificarlo; la vista previa solo convierte HEIC/HEIF a JPEG para poder
 *  pintarlo, igual que la de tickets. */
export async function fetchDocumentoArchivo(fileId: string): Promise<BlobDocumento> {
  const response = await fetch(`${API_BASE}/scan/files/${fileId}/documento`, {
    headers: { ...cabeceraDeAutorizacion() },
  });

  if (response.status === 401) {
    notificarCaducidad(false);
    throw new SesionVencida(false);
  }

  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detalle = error && typeof error.detail === 'string' ? error.detail : null;
    throw new Error(detalle || `Error ${response.status}`);
  }

  const blob = await response.blob();
  return Object.assign(blob, {
    disposition: response.headers.get('content-disposition'),
  });
}

export async function fetchVistaPreviaArchivo(fileId: string): Promise<Blob> {
  const response = await fetch(`${API_BASE}/scan/files/${fileId}/documento/vista-previa`, {
    headers: { ...cabeceraDeAutorizacion() },
  });

  if (response.status === 401) {
    notificarCaducidad(false);
    throw new SesionVencida(false);
  }

  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detalle = error && typeof error.detail === 'string' ? error.detail : null;
    throw new Error(detalle || `Error ${response.status}`);
  }

  return response.blob();
}

/** La descarga de un archivo, que no es JSON.
 *
 *  Va aparte de `fetchApi` porque el resultado es un `Blob` y no un objeto, y
 *  porque necesita la MISMA cabecera de autorizacion: una descarga sin token es
 *  un 401 que se ve como "el Excel sale vacio", no como "hay que entrar". */
async function fetchArchivo(endpoint: string, params: URLSearchParams): Promise<Blob> {
  const response = await fetch(`${API_BASE}${endpoint}?${params.toString()}`, {
    headers: {
      Accept: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      ...cabeceraDeAutorizacion(),
    },
  });

  if (response.status === 401) {
    notificarCaducidad(true);
    throw new SesionVencida(true);
  }

  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detalle = error && typeof error.detail === 'string' ? error.detail : null;
    throw new Error(detalle || `Error ${response.status}`);
  }

  return response.blob();
}

// Companies API
export const companiesApi = {
  // Por omision solo activas: la plantilla no ofrece empresas cerradas. El
  // listado con inactivas existe para poder reactivar una baja reversible.
  list: (incluirInactivas = false) => fetchApi<Company[]>(
    incluirInactivas ? '/companies/?incluir_inactivas=true' : '/companies/',
  ),
  create: (data: CompanyCreate) => fetchApi<Company>('/companies/', {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  update: (id: string, data: CompanyUpdate) => fetchApi<Company>(`/companies/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  }),
  desactivar: (id: string, motivo?: string) => fetchApi<Company>(`/companies/${id}/desactivar`, {
    method: 'POST',
    body: motivo ? JSON.stringify({ motivo }) : undefined,
  }),
  activar: (id: string) => fetchApi<Company>(`/companies/${id}/activar`, { method: 'POST' }),
  // Soft delete: la fila y su evidencia siguen en la base.
  eliminar: (id: string) => fetchApi<Company>(`/companies/${id}/eliminar`, { method: 'POST' }),
  delete: (id: string) => fetchApi<void>(`/companies/${id}`, { method: 'DELETE' }),
};

// Tickets API
export const ticketsApi = {
  list: (
    companyId?: string,
    filters?: {
      onlyOpen?: boolean;
      extractionStatus?: string;
      /** Solo los que no tienen categoria. La barra gris del tablero. */
      sinCategoria?: boolean;
      conCategoria?: boolean;
      categoria?: string;
      /** Filas a saltar. El total lo da el servidor en `X-Total-Count`. */
      skip?: number;
      limit?: number;
      /** Orden de la tabla, aplicado en el servidor antes de paginar. */
      orden?: { campo: string; direccion: 'asc' | 'desc' };
    },
  ) => {
    const params = new URLSearchParams();
    if (companyId) params.append('company_id', companyId);
    if (filters?.onlyOpen) params.append('only_open', 'true');
    if (filters?.extractionStatus) params.append('extraction_status', filters.extractionStatus);
    if (filters?.sinCategoria) params.append('sin_categoria', 'true');
    if (filters?.conCategoria) params.append('con_categoria', 'true');
    if (filters?.categoria) params.append('categoria', filters.categoria);
    if (filters?.skip) params.append('skip', String(filters.skip));
    if (filters?.limit) params.append('limit', String(filters.limit));
    if (filters?.orden) {
      params.append('ordenar_por', filters.orden.campo);
      params.append('direccion', filters.orden.direccion);
    }
    const qs = params.toString();
    return fetchPagina<Ticket>(`/tickets/${qs ? `?${qs}` : ''}`);
  },
  get: (id: string) => fetchApi<Ticket>(`/tickets/${id}`),
  create: (data: TicketCreate) => fetchApi<Ticket>('/tickets/', {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  update: (id: string, data: TicketUpdate) => fetchApi<Ticket>(`/tickets/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  }),
  delete: (id: string) => fetchApi<void>(`/tickets/${id}`, { method: 'DELETE' }),

  // Clasifica varios de golpe. Va en un solo PATCH y no en uno por ticket: la
  // barra gris puede ser de 200 y a uno por uno son 200 viajes de ida y vuelta.
  clasificarLote: (ticketIds: string[], category: string | null): Promise<{ actualizados: number; pedidos: number }> =>
    fetchApi('/tickets/categoria', {
      method: 'PATCH',
      body: JSON.stringify({ ticket_ids: ticketIds, category }),
    }),

  // La taxonomia la pide al servidor y no la trae escrita. La lista de este
  // archivo seria una segunda copia, y clasificar con una categoria que el
  // servidor no reconoce no daria error: el ticket se guardaria y no apareceria
  // en ninguna barra del reparto.
  categorias: () => fetchApi<Categoria[]>('/categorias'),

  // Cola de revision. Los conteos que devuelve son globales aunque se filtre,
  // para que el encabezado no salte de 40 a 3 al cambiar el filtro.
  reviewQueue: (companyId?: string, status?: string): Promise<TicketReviewQueue> => {
    const params = new URLSearchParams();
    if (companyId) params.append('company_id', companyId);
    if (status) params.append('status', status);
    const qs = params.toString();
    return fetchApi<TicketReviewQueue>(`/tickets/review-queue${qs ? `?${qs}` : ''}`);
  },

  // `approve` con datos que siguen rotos devuelve 422: la opinion de una
  // persona no puede saltarse los checks. Hay que corregir y volver a intentar.
  review: (id: string, data: TicketReviewRequest) => fetchApi<Ticket>(`/tickets/${id}/review`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  }),

  // -------------------------------------------------------------------------
  // Muestreo de exactitud
  // -------------------------------------------------------------------------

  // Sin `status` devuelve solo lo PENDIENTE, que es el trabajo. Los conteos
  // son globales: no bajan al filtrar, para que el encabezado no salte de 200
  // a 3 y deje de informar.
  spotCheckQueue: (
    companyId?: string,
    status?: SpotCheckStatus,
    limit?: number,
  ): Promise<SpotCheckQueue> => {
    const params = new URLSearchParams();
    if (companyId) params.append('company_id', companyId);
    if (status) params.append('status', status);
    if (limit) params.append('limit', String(limit));
    const qs = params.toString();
    return fetchApi<SpotCheckQueue>(`/tickets/spot-check${qs ? `?${qs}` : ''}`);
  },

  // Registra el veredicto de la muestra. NO corrige el ticket: solo deja
  // constancia de si la lectura coincidia con el papel.
  registrarVeredicto: (id: string, data: SpotCheckRequest) =>
    fetchApi<SpotCheckItem>(`/tickets/${id}/spot-check`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),

  // El reporte se pide aparte de la cola. No es un dato derivado que se pueda
  // calcular en el navegador: el intervalo de confianza y el veredicto los
  // decide el servidor, con la misma aritmetica que los tests.
  reporteExactitud: (companyId?: string): Promise<ReporteExactitud> => {
    const qs = companyId ? `?company_id=${companyId}` : '';
    return fetchApi<ReporteExactitud>(`/tickets/accuracy${qs}`);
  },

  // Extract data from file (preview)
  extract: (file: File, fileType: 'pdf' | 'image' | 'text' = 'pdf'): Promise<TicketExtractionResult> => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('file_type', fileType);
    // Sin `headers`: el Content-Type del multipart lo pone `fetchApi` segun
    // ver si el cuerpo es un FormData. Ponerlo aqui a mano lo rompe.
    return fetchApi<TicketExtractionResult>('/tickets/extract', {
      method: 'POST',
      body: formData,
    });
  },

  // -------------------------------------------------------------------------
  // Escaner de carpeta
  // -------------------------------------------------------------------------

  /** Escanea la carpeta.
   *
   *  Sin `company_id` el escaneo SOLO inventaria los archivos y no crea
   *  tickets, y por eso los tres campos son opcionales aqui y no requeridos:
   *  la pantalla tiene dos botones distintos para las dos intenciones, y el
   *  body los distingue.
   *
   *  `archivar` viaja **explicito**, no omitido: sin el, el servidor usa el
   *  `.env`, que es global y no cambia entre corridas. Mandarlo por request es lo
   *  que permite a una casilla en la pantalla decidir corrida por corrida. */
  escanear: (data: ScanRequest = {}): Promise<ScanResultado> =>
    fetchApi<ScanResultado>('/scan/', {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  /** Las corridas recientes, y cuales siguen en marcha.
   *
   *  Es el canal de progreso: `POST /scan` es sincrono y con fotos tarda
   *  minutos, asi que el cliente necesita algo que consultar mientras espera. */
  scanRuns: (limite = 10): Promise<{ corridas: ScanCorrida[]; en_curso: string[] }> =>
    fetchApi<{ corridas: ScanCorrida[]; en_curso: string[] }>(`/scan/runs?limite=${limite}`),

  /** El registro de archivos, con `limit` y `offset` explicitos.
   *
   *  El backend tiene un tope de 200 por pagina y `limit` por omision es 50.
   *  Aqui se mandan siempre, para que la paginacion sea la misma sin importar
   *  desde donde se entro a la pantalla. */
  scanFiles: (params: { estado?: ScanStatus; companyId?: string; limit?: number; offset?: number } = {}): Promise<ScanFilePage> => {
    const q = new URLSearchParams();
    if (params.estado) q.append('estado', params.estado);
    if (params.companyId) q.append('company_id', params.companyId);
    if (params.limit !== undefined) q.append('limit', String(params.limit));
    if (params.offset !== undefined) q.append('offset', String(params.offset));
    const qs = q.toString();
    return fetchApi<ScanFilePage>(`/scan/files${qs ? `?${qs}` : ''}`);
  },

  scanFile: (id: string): Promise<ScanFileDetail> =>
    fetchApi<ScanFileDetail>(`/scan/files/${id}`),

  /** Relee UN archivo.
   *
   *  Es el UNICO camino que sobreescribe un ticket con correcciones humanas, y
   *  por eso lleva su propia funcion y no es un parametro del escaneo: quien lo
   *  pide quiere decir "relee ESTE", no "relee lo que haya cambiado". Si el
   *  archivo ya no esta en el disco el backend responde 409, no un exito. */
  reprocesarScanFile: (id: string, companyId?: string): Promise<{ archivo: ScanItem; forzado: boolean }> => {
    const qs = companyId ? `?company_id=${companyId}` : '';
    return fetchApi<{ archivo: ScanItem; forzado: boolean }>(
      `/scan/files/${id}/reprocess${qs}`,
      { method: 'POST' },
    );
  },

  scanStats: (): Promise<ScanStats> => fetchApi<ScanStats>('/scan/stats'),

  scanConfig: (): Promise<ScanConfig> => fetchApi<ScanConfig>('/scan/config'),

  scanOcr: (): Promise<ScanOcrEstado> => fetchApi<ScanOcrEstado>('/scan/ocr'),

  /** Que modelo esta CONFIGURADO y si esta DISPONIBLE. Son dos preguntas y por eso
   *  son dos mitades de la respuesta: un booleano diria "la IA funciona" con la
   *  mitad de la verdad. Es el mismo motivo que `scanOcr`. */
  scanIa: (): Promise<ScanIaEstado> => fetchApi<ScanIaEstado>('/scan/ia'),

  /** El comprobante original, como Blob.
   *
   *  Devuelve bytes y no una URL porque el endpoint pide token: un `<img src>`
   *  contra la URL del backend se veria vacio, sin error visible, y el revisor
   *  no distinguiria "el documento no esta" de "la peticion fallo". */
  documento: (ticketId: string): Promise<BlobDocumento> => fetchDocumento(ticketId),
  vistaPrevia: (ticketId: string): Promise<Blob> => fetchVistaPrevia(ticketId),
  /** El archivo escaneado tal como esta en la carpeta, aunque no tenga ticket. */
  documentoArchivo: (fileId: string): Promise<BlobDocumento> => fetchDocumentoArchivo(fileId),
  vistaPreviaArchivo: (fileId: string): Promise<Blob> => fetchVistaPreviaArchivo(fileId),

  /** Vuelve a subir el comprobante de un ticket que ya existe.
   *
   *  Es lo que hace recuperable un documento que no se pudo leer: los bytes se
   *  pueden volver a subir sobre el ticket que ya esta, y no se crea un gasto
   *  nuevo. */
  subirDocumento: (ticketId: string, file: File): Promise<Ticket> => {
    const formData = new FormData();
    formData.append('file', file);
    // Sin `headers`: el `Content-Type` del multipart lo pone `fetchApi` segun
    // vea que el cuerpo es un FormData. Ponerlo aqui a mano rompe el boundary.
    return fetchApi<Ticket>(`/tickets/${ticketId}/documento`, {
      method: 'PUT',
      body: formData,
    });
  },

  // Extract and create in one step
  extractAndCreate: (file: File, companyId: string, fileType: 'pdf' | 'image' | 'text' = 'pdf'): Promise<Ticket> => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('file_type', fileType);
    formData.append('company_id', companyId);
    return fetchApi<Ticket>('/tickets/extract-and-create', {
      method: 'POST',
      body: formData,
    });
  },

  /** Digitaliza un LOTE de una sola vez, sea PDF, JPG, HEIC, TIFF o XML.
   *
   *  Es el mismo `POST /expenses/upload-batch` que usa la coleccion de
   *  Insomnia y la MISMA captura que `/scan`: el router no elige el lector
   *  por la extension, lo decide el backend por los bytes. Por eso aqui no
   *  hay `file_type`, y por eso una carpeta mezclada entra entera.
   *
   *  Cada archivo se manda con la clave `files` (el nombre del parametro del
   *  router). Un `FormData` con varios `append` de la misma clave es lo que
   *  FastAPI lee como `list[UploadFile]`.
   *
   *  Quien firma el override NO se manda: `autorizado_por` sale del token
   *  en el backend. Aqui solo se pide el motivo, que es la decision humana. */
  uploadBatch: (
    files: File[],
    companyId: string,
    opciones: { override?: boolean; motivo?: string } = {},
  ): Promise<ScanItem[]> => {
    const formData = new FormData();
    files.forEach(archivo => formData.append('files', archivo));
    formData.append('company_id', companyId);
    formData.append('periodo_cerrado_override', String(opciones.override ?? false));
    if (opciones.motivo) formData.append('periodo_cerrado_motivo', opciones.motivo);
    return fetchApi<ScanItem[]>('/expenses/upload-batch', {
      method: 'POST',
      body: formData,
    });
  },

  /** Digitaliza una carpeta del SERVIDOR. `carpeta` vacia = la configurada.
   *
   *  No es un `folder_path` cualquiera: el servidor solo acepta rutas dentro
   *  de su lista blanca, y devuelve 400 si se intenta salir de ella. La lista
   *  de archivos no permitidos llega en la respuesta con sus nombres. */
  digitalizarDirectorio: (
    companyId: string,
    opciones: { carpeta?: string; override?: boolean; motivo?: string } = {},
  ): Promise<DigitalizacionDirectorio> => {
    const formData = new FormData();
    formData.append('company_id', companyId);
    if (opciones.carpeta) formData.append('carpeta', opciones.carpeta);
    formData.append('periodo_cerrado_override', String(opciones.override ?? false));
    if (opciones.motivo) formData.append('periodo_cerrado_motivo', opciones.motivo);
    return fetchApi<DigitalizacionDirectorio>('/expenses/digitalizar-directorio', {
      method: 'POST',
      body: formData,
    });
  },
};

// Bank Transactions API
export const bankTransactionsApi = {
  list: (
    companyId?: string,
    pagina?: { skip: number; limit: number },
    orden?: { campo: string; direccion: 'asc' | 'desc' },
  ) => {
    const q = new URLSearchParams();
    if (companyId) q.append('company_id', companyId);
    if (pagina) {
      q.append('skip', String(pagina.skip));
      q.append('limit', String(pagina.limit));
    }
    if (orden) {
      q.append('ordenar_por', orden.campo);
      q.append('direccion', orden.direccion);
    }
    const params = q.toString();
    return fetchPagina<BankTransaction>(`/bank-transactions/${params ? `?${params}` : ''}`);
  },
  create: (data: BankTransactionCreate) => fetchApi<BankTransaction>('/bank-transactions/', {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  update: (id: string, data: BankTransactionUpdate) => fetchApi<BankTransaction>(`/bank-transactions/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  }),
  delete: (id: string) => fetchApi<void>(`/bank-transactions/${id}`, { method: 'DELETE' }),

  /** Clasifica un movimiento (3D). `exclude_from_reconciliation: null` es
   *  "automático": el servidor excluye salvo transferencia interna sin
   *  contraparte. La empresa sale de `X-Company-ID`, no del cuerpo. */
  clasificar: (id: string, datos: BankTransactionClassificationUpdate) =>
    fetchApi<BankTransaction>(`/bank-transactions/${id}/classification`, {
      method: 'PATCH',
      body: JSON.stringify(datos),
    }),

  /** Vincula dos movimientos como transferencia interna (3D). El servidor
   *  clasifica AMBOS como `transferencia_interna` y los excluye de la
   *  conciliación; exige montos opuestos exactos y fechas a ≤2 días (409). */
  vincularTransferencia: (id: string, datos: BankTransferLinkRequest) =>
    fetchApi<BankTransaction>(`/bank-transactions/${id}/link-transfer`, {
      method: 'POST',
      body: JSON.stringify(datos),
    }),

  // Preview CSV import
  importCsvPreview: (file: File, options: {
    date_column?: string;
    amount_column?: string;
    description_column?: string;
    reference_column?: string;
    date_format?: string;
    decimal_separator?: string;
    thousands_separator?: string;
    encoding?: string;
    separator?: string;
  } = {}): Promise<BankTransactionRow[]> => {
    const formData = new FormData();
    formData.append('file', file);
    Object.entries(options).forEach(([key, value]) => {
      if (value) formData.append(key, value);
    });
    return fetchApi<BankTransactionRow[]>('/bank-transactions/import-csv', {
      method: 'POST',
      body: formData,
    });
  },

  // Import CSV and create
  importCsvAndCreate: (file: File, companyId: string, options: {
    date_column?: string;
    amount_column?: string;
    description_column?: string;
    reference_column?: string;
    date_format?: string;
    decimal_separator?: string;
    thousands_separator?: string;
    encoding?: string;
    separator?: string;
  } = {}): Promise<BankTransaction[]> => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('company_id', companyId);
    Object.entries(options).forEach(([key, value]) => {
      if (value) formData.append(key, value);
    });
    return fetchApi<BankTransaction[]>('/bank-transactions/import-csv-and-create', {
      method: 'POST',
      body: formData,
    });
  },
};

// Fuentes de pago (3D, backend 3C). La empresa activa la inyecta `fetchApi`
// en X-Company-ID; no se manda en el cuerpo ni en la query. La escritura
// pasa por la guardia global del backend (`/payment-sources` => ADMINISTRAR),
// así que en UI se esconde tras `puede('administrar')`, igual que bancos.
export const paymentSourcesApi = {
  list: (incluirInactivas = false, tipo?: TipoFuentePago) => {
    const q = new URLSearchParams();
    if (incluirInactivas) q.append('incluir_inactivas', 'true');
    if (tipo) q.append('tipo', tipo);
    const params = q.toString();
    return fetchApi<PaymentSource[]>(`/payment-sources/${params ? `?${params}` : ''}`);
  },
  create: (datos: PaymentSourceCreate) => fetchApi<PaymentSource>('/payment-sources/', {
    method: 'POST',
    body: JSON.stringify(datos),
  }),
  update: (id: string, datos: PaymentSourceUpdate) => fetchApi<PaymentSource>(`/payment-sources/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(datos),
  }),
  desactivar: (id: string) => fetchApi<PaymentSource>(`/payment-sources/${id}/desactivar`, {
    method: 'POST',
  }),
  reactivar: (id: string) => fetchApi<PaymentSource>(`/payment-sources/${id}/reactivar`, {
    method: 'POST',
  }),
};

// Asignaciones de pago en tickets (3D, backend 3B/3C). La empresa sale de
// X-Company-ID, nunca del cuerpo: el schema del servidor lo prohibe
// (`extra="forbid"` en PaymentAllocationApplyIn).
export const paymentAllocationsApi = {
  /** Aplica un pago a un ticket. La clave de idempotencia la genera el cliente
   *  cuando no viene: sin ella, reintentar tras un error de red crearía una
   *  segunda asignación. Viaja en el body (el servidor también acepta el
   *  header `Idempotency-Key`, que debe coincidir si ambos vienen). */
  aplicar: (datos: PaymentAllocationApplyRequest) => {
    const clave = datos.idempotency_key
      ?? (typeof crypto !== 'undefined' && 'randomUUID' in crypto
        ? crypto.randomUUID()
        : `pago-${Date.now()}-${Math.floor(Math.random() * 1e9)}`);
    return fetchApi<PaymentAllocationResult>('/payment-allocations/', {
      method: 'POST',
      body: JSON.stringify({ ...datos, idempotency_key: clave }),
    });
  },
  list: (filtros?: { ticket_id?: string; status?: 'aplicado' | 'revertido' }) => {
    const q = new URLSearchParams();
    if (filtros?.ticket_id) q.append('ticket_id', filtros.ticket_id);
    if (filtros?.status) q.append('status', filtros.status);
    const params = q.toString();
    return fetchApi<PaymentAllocation[]>(`/payment-allocations/${params ? `?${params}` : ''}`);
  },
  porTicket: (ticketId: string) =>
    fetchApi<PaymentAllocation[]>(`/payment-allocations/by-ticket/${ticketId}`),
  /** Revierte una asignación. El `allocation_id` del body debe coincidir con
   *  la ruta (409 si no). Revertir dos veces es idempotente en el servidor. */
  revertir: (allocationId: string, motivo?: string) =>
    fetchApi<PaymentAllocationResult>(`/payment-allocations/${allocationId}/revert`, {
      method: 'POST',
      body: JSON.stringify({ allocation_id: allocationId, reason: motivo ?? null } satisfies PaymentAllocationRevertRequest),
    }),
};

// Catalogo de bancos y cuentas de la empresa.
// La empresa activa la inyecta `fetchApi` en X-Company-ID; no se manda en el
// cuerpo ni en la query, igual que en el resto de pantallas.
export const bancosApi = {
  listar: (incluirInactivos = false) =>
    fetchApi<Banco[]>(`/bancos/?${incluirInactivos ? 'incluir_inactivos=true' : ''}`),
  crear: (datos: BancoCreate) => fetchApi<Banco>('/bancos/', {
    method: 'POST',
    body: JSON.stringify(datos),
  }),
  desactivar: (id: string) => fetchApi<Banco>(`/bancos/${id}/desactivar`, {
    method: 'POST',
  }),
  actualizar: (id: string, datos: BancoUpdate) => fetchApi<Banco>(`/bancos/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(datos),
  }),
  activar: (id: string) => fetchApi<Banco>(`/bancos/${id}`, {
    method: 'PATCH',
    body: JSON.stringify({ activo: true }),
  }),
  cuentas: (incluirInactivas = false) =>
    fetchApi<CuentaBancaria[]>(`/bancos/cuentas${incluirInactivas ? '?incluir_inactivas=true' : ''}`),
  crearCuenta: (datos: CuentaCreate) => fetchApi<CuentaBancaria>('/bancos/cuentas', {
    method: 'POST',
    body: JSON.stringify(datos),
  }),
  actualizarCuenta: (id: string, datos: CuentaUpdate) =>
    fetchApi<CuentaBancaria>(`/bancos/cuentas/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(datos),
    }),
  activarCuenta: (id: string) => fetchApi<CuentaBancaria>(`/bancos/cuentas/${id}`, {
    method: 'PATCH',
    body: JSON.stringify({ activa: true }),
  }),
  desactivarCuenta: (id: string) => fetchApi<CuentaBancaria>(`/bancos/cuentas/${id}/desactivar`, {
    method: 'POST',
  }),
};

// Lectura de estados de cuenta: preview (sin escribir) y confirmacion firmada.
export const estadosCuentaApi = {
  preview: (
    file: File,
    opciones: {
      cuenta_id?: string;
      decimal_separator?: string;
      thousands_separator?: string;
    } = {},
  ) => {
    const formData = new FormData();
    formData.append('file', file);
    Object.entries(opciones).forEach(([clave, valor]) => {
      if (valor) formData.append(clave, valor);
    });
    return fetchApi<EstadoCuentaPreview>('/estados-cuenta/preview', {
      method: 'POST',
      body: formData,
    });
  },
  confirmar: (datos: ConfirmarEstadoCuentaRequest) =>
    fetchApi<ConfirmarEstadoCuentaResponse>('/estados-cuenta/confirmar', {
      method: 'POST',
      body: JSON.stringify(datos),
    }),
};

// Reconciliations API
export const reconciliationsApi = {
  list: (companyId?: string, matchStatus?: string) => {
    const params = new URLSearchParams();
    if (companyId) params.append('company_id', companyId);
    if (matchStatus) params.append('match_status', matchStatus);
    return fetchApi<Reconciliation[]>(`/reconciliations/?${params.toString()}`);
  },

  // Run reconciliation engine
  run: (data: ReconciliationRunRequest): Promise<ReconciliationRunResponse> =>
    fetchApi<ReconciliationRunResponse>('/reconciliations/run', {
      method: 'POST',
      body: JSON.stringify(data),
    }),

  // Exports
  exportExcel: (companyId: string, options?: { date_from?: string; date_to?: string; only_reconciled?: boolean }): Promise<Blob> => {
    const params = new URLSearchParams({ company_id: companyId });
    if (options?.date_from) params.append('date_from', options.date_from);
    if (options?.date_to) params.append('date_to', options.date_to);
    if (options?.only_reconciled !== undefined) params.append('only_reconciled', String(options.only_reconciled));

    return fetchArchivo('/reconciliations/export/excel', params);
  },

  exportContpaqi: (companyId: string, options?: {
    date_from?: string;
    date_to?: string;
    only_reconciled?: boolean;
    mapping_id?: string
  }): Promise<Blob> => {
    const params = new URLSearchParams({ company_id: companyId });
    if (options?.date_from) params.append('date_from', options.date_from);
    if (options?.date_to) params.append('date_to', options.date_to);
    if (options?.only_reconciled !== undefined) params.append('only_reconciled', String(options.only_reconciled));
    if (options?.mapping_id) params.append('mapping_id', options.mapping_id);

    return fetchArchivo('/reconciliations/export/contpaqi', params);
  },

  exportGeneric: (companyId: string, options?: {
    date_from?: string;
    date_to?: string;
    only_reconciled?: boolean;
    columns?: string
  }): Promise<Blob> => {
    const params = new URLSearchParams({ company_id: companyId });
    if (options?.date_from) params.append('date_from', options.date_from);
    if (options?.date_to) params.append('date_to', options.date_to);
    if (options?.only_reconciled !== undefined) params.append('only_reconciled', String(options.only_reconciled));
    if (options?.columns) params.append('columns', options.columns);

    return fetchArchivo('/reconciliations/export/generic', params);
  },

  // Accounting Mappings
  createMapping: (data: AccountingMappingCreate) => fetchApi<AccountingMapping>('/reconciliations/mappings', {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  listMappings: (companyId?: string) => {
    const params = companyId ? `?company_id=${companyId}` : '';
    return fetchApi<AccountingMapping[]>(`/reconciliations/mappings${params}`);
  },
};

// Dashboard API
export const dashboardApi = {
  /** La empresa la elige `X-Company-ID`, no un parametro suelto.
   *
   *  `companyId` sigue en la firma solo para no romper llamadores viejos, pero
   *  NO se manda: dos sitios decidiendo la empresa producen un 409, y el
   *  tablero es justo la pantalla donde se nota al cambiar de empresa. */
  get: (_companyId?: string, meses = 12) => {
    const params = new URLSearchParams({ meses: String(meses) });
    return fetchApi<DashboardResponse>(`/dashboard/?${params.toString()}`);
  },
};

// Caja chica y duplicados viven en `services/cajaChica.ts`. Se sacaron de aqui
// porque sus rutas comparten la empresa activa: dejar dos clientes con la misma
// URL es la forma mas barata de que uno se olvide del header.

// ---------------------------------------------------------------------------
// Informe de cierre mensual
// ---------------------------------------------------------------------------

export const reportsApi = {
  /** El informe en JSON, que es el objeto del preview.
   *
   *  `periodo` va SIEMPRE explicito, tambien en el mes en curso. El backend lo
   *  exige (`required: true`) y su regex es `^\d{4}-(0[1-9]|1[0-2])$`: un
   *  `2026-13` o un `2026-1` son un 422, no un mesdefault. */
  cierreMensual: (companyId: string, periodo: string) => {
    const params = new URLSearchParams({ company_id: companyId, periodo });
    return fetchApi<ReporteCierreMensual>(`/reports/cierre-mensual?${params.toString()}`);
  },

  /** El PDF, como Blob.
   *
   *  Va aparte de `fetchArchivo` por una razon concreta: ese helper manda
   *  `Accept: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`,
   *  que es la cabecera de un XLSX. Mandarla pidiendo un PDF no lo rompe (el
   *  backend no mira el `Accept`), pero es una peticion que se contradice a si
   *  misma y que un dia cambiara de comportamiento sin que nadie lo note.
   *
   *  El PDF sale del MISMO objeto que este JSON (contrato §5.2): el backend no
   *  recalcula nada al maquetar, y por eso dos descargas del mismo periodo dan
   *  bytes identicos (R4). */
  cierreMensualPdf: (companyId: string, periodo: string): Promise<Blob> => {
    const params = new URLSearchParams({ company_id: companyId, periodo });
    return fetch(`${API_BASE}/reports/cierre-mensual.pdf?${params.toString()}`, {
      headers: {
        Accept: 'application/pdf',
        ...cabeceraDeAutorizacion(),
      },
    }).then(async (response) => {
      if (response.status === 401) {
        notificarCaducidad(true);
        throw new SesionVencida(true);
      }
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        const detalle = error && typeof error.detail === 'string' ? error.detail : null;
        throw new Error(detalle || `Error ${response.status}`);
      }
      return response.blob();
    });
  },
};

// Re-export types
export type { 
  Company, CompanyCreate, CompanyUpdate,
  Ticket, TicketCreate, TicketUpdate, TicketReviewQueue, TicketReviewRequest,
  LineaTicketUpdate,
  BankTransaction, BankTransactionCreate, BankTransactionUpdate, BankTransactionRow,
  BankTransactionClassificationUpdate, BankTransferLinkRequest,
  PaymentSource, PaymentSourceCreate, PaymentSourceUpdate, TipoFuentePago,
  PaymentAllocation, PaymentAllocationApplyRequest, PaymentAllocationRevertRequest,
  PaymentAllocationResult, EstadoPagoTicket, EstadoAsignacionPago, TipoMovimientoBancario,
  Banco, CuentaBancaria, CuentaCreate, BancoCreate, BancoUpdate, CuentaUpdate,
  FilaPropuesta, CandidatoCuenta, EstadoCuentaPreview, FilaConfirmada,
  ConfirmarEstadoCuentaRequest, ConfirmarEstadoCuentaResponse,
  TicketExtractionResult,
  SpotCheckQueue, SpotCheckItem, SpotCheckRequest, SpotCheckStatus,
  SpotCheckField, ExactitudPorOrigen, ReporteExactitud, Veredicto,
  Reconciliation, ReconciliationRunRequest, ReconciliationRunResponse, ReconciliationMatchDetail,
  AccountingMapping, AccountingMappingCreate,
  ReporteCierreMensual, EstadoPeriodo, ResumenGasto, ComparativoMes, Hallazgo,
  SeccionConciliacion, SeccionLectura, SeccionVerificacionHumana, SeccionPendientes,
  CajaChicaResponse, CajaChicaCreate, CajaChicaUpdate, CajaChicaConMovimientos,
  MovimientoCajaCreate, MovimientoCajaResponse, CierreCajaRequest,
  ConciliacionCajaResponse, ReposicionCruzada,
  BuscarDuplicadoRequest, DuplicadoFiscalItem, DuplicadoFiscalResponse,
  GrupoDuplicados, ResumenDuplicados, EstadoCaja, TipoMovimientoCaja, OrigenFondo,
} from '../types/api';

// El dashboard tiene sus propias formas en `types/dashboard.ts` y se reexporta
// aqui para que quien lo consume no tenga que saber de donde vino. La pantalla
// lo importa de los dos lados segun le convenga; lo que no se hace es tener dos
// copias del mismo tipo, que es como una empieza a mentir sobre la otra.
export type {
  DashboardResponse, ResumenPeriodo, CategoriaGasto, MesGasto, ProveedorGasto, EstadoBanco,
} from '../types/dashboard';

export type { ExtractionStatus, ConfidenceSource, SourceType } from '../types/api';