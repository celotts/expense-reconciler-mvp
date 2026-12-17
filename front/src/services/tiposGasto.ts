/** El catalogo de cuentas de gasto, controlado por la base.
 *
 *  Antes el desplegable de Tickets salia de una lista escrita en codigo y el
 *  ticket guardaba texto libre. Dos problemas: una cuenta nueva pedia despliegue
 *  y dos tickets "iguales" podian llevar dos textos distintos. Ahora la clave y
 *  el nombre viven en `tipos_gasto` y el ticket guarda `tipo_gasto_id`.
 *
 *  No hay `delete`: dar de baja es `activo=false` (regla 24). Un gasto ya
 *  contabilizado apunta a la cuenta para siempre y borrarla dejaría un cierre
 *  cerrado sin poder decir en qué cuenta estaba.
 */

import { fetchApi, fetchPagina } from './api';

export interface TipoGasto {
  id: string;
  company_id: string;
  clave: string;
  nombre: string;
  variable: boolean;
  activo: boolean;
  gastos: number;
  productos: number;
}

export interface TipoGastoCreate {
  clave: string;
  nombre: string;
  variable: boolean;
}

export interface TipoGastoUpdate {
  nombre?: string;
  variable?: boolean;
  activo?: boolean;
}

export const tiposGastoApi = {
  /** Las de la empresa activa. El total lo cuenta la BD, no `items.length`. */
  list: (
    incluirInactivas = false,
    pagina?: { skip: number; limit: number },
    opciones?: {
      buscar?: string;
      orden?: { campo: string; direccion: 'asc' | 'desc' };
    },
  ): Promise<{ items: TipoGasto[]; total: number }> => {
    const q = new URLSearchParams();
    if (incluirInactivas) q.append('incluir_inactivas', 'true');
    if (pagina) {
      q.append('skip', String(pagina.skip));
      q.append('limit', String(pagina.limit));
    }
    if (opciones?.buscar) q.append('q', opciones.buscar);
    if (opciones?.orden) {
      q.append('ordenar_por', opciones.orden.campo);
      q.append('direccion', opciones.orden.direccion);
    }
    const sufijo = q.toString();
    return fetchPagina<TipoGasto>(`/tipos-gasto${sufijo ? `?${sufijo}` : ''}`);
  },

  create: (datos: TipoGastoCreate): Promise<TipoGasto> =>
    fetchApi<TipoGasto>('/tipos-gasto', { method: 'POST', body: JSON.stringify(datos) }),

  update: (id: string, datos: TipoGastoUpdate): Promise<TipoGasto> =>
    fetchApi<TipoGasto>(`/tipos-gasto/${id}`, { method: 'PATCH', body: JSON.stringify(datos) }),

  /** Asignar la cuenta a varios tickets de una vez. `null` desclasifica. */
  asignarLote: (ticketIds: string[], tipoGastoId: string | null): Promise<{ actualizados: number; pedidos: number }> =>
    fetchApi('/tipos-gasto/tickets/cuenta', {
      method: 'PUT',
      body: JSON.stringify({ ticket_ids: ticketIds, tipo_gasto_id: tipoGastoId }),
    }),

  asignar: (ticketId: string, tipoGastoId: string | null): Promise<void> =>
    fetchApi<void>(`/tipos-gasto/tickets/${ticketId}/cuenta`, {
      method: 'PUT',
      body: JSON.stringify({ tipo_gasto_id: tipoGastoId }),
    }),
};
