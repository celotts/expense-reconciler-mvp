/** Mantenedor de cuentas de gasto.
 *
 *  La taxonomia deja de vivir en `app/core/categorias.py`: la persona que lleva
 *  el negocio crea, renombra y da de baja sus propias cuentas. El ticket no
 *  guarda un texto suelto sino `tipo_gasto_id`, asi que dos gastos de la misma
 *  cuenta apuntan a la misma fila y el cierre puede contarlos.
 *
 *  La lista se pagina en el servidor con los mismos 10 que el resto de tablas.
 *  El total se cuenta en la base y no se adivina con `data.length`.
 */

import { useState, useEffect, useCallback } from 'react';
import {
  Button, Card, Input, Modal, Paginacion, POR_PAGINA, Table, Badge, EmptyState, Loading,
  alternarOrden, type OrdenTabla,
} from '../components/ui';
import { useEmpresa, usePermisos } from '../contextos/EmpresaContexto';
import { BotonAccion } from '../components/BotonAccion';
import {
  tiposGastoApi, type TipoGasto, type TipoGastoCreate,
} from '../services/tiposGasto';

type Forma = { clave: string; nombre: string; variable: boolean };

const VACIO: Forma = { clave: '', nombre: '', variable: true };

/** `itemsIniciales` / `totalInicial` existen para el verificador de pantalla.
 *
 *  `renderToStaticMarkup` no corre `useEffect`, asi que sin estas props la
 *  pantalla se queda en `Cargando...` y no se puede mirar el HTML de la tabla.
 *  En la aplicacion se monta sin props y las filas llegan del servidor. Es el
 *  mismo patron que `Mantenimiento.tsx` y `Cierre.tsx`.
 */
export function Categorias({ itemsIniciales = null, totalInicial = 0 }: {
  itemsIniciales?: TipoGasto[] | null;
  totalInicial?: number;
} = {}) {
  const { puede } = usePermisos();
  const { empresaActiva } = useEmpresa();
  const [items, setItems] = useState<TipoGasto[]>(itemsIniciales ?? []);
  const [total, setTotal] = useState(totalInicial);
  const [pagina, setPagina] = useState(0);
  const [incluirInactivas, setIncluirInactivas] = useState(false);
  const [orden, setOrden] = useState<OrdenTabla | undefined>({ campo: 'nombre', direccion: 'asc' });
  const [cargando, setCargando] = useState(itemsIniciales === null);
  const [error, setError] = useState<string | null>(null);
  const [modal, setModal] = useState<TipoGasto | 'nueva' | null>(null);
  const [forma, setForma] = useState<Forma>(VACIO);
  const [guardando, setGuardando] = useState(false);

  const cargar = useCallback(async () => {
    try {
      setCargando(true);
      // La pagina se corta en la BD. Un `slice` aqui traeria el catalogo entero
      // al navegador para pintar 10 filas, que es exactamente lo que se quiere
      // evitar en una tabla que crece con la empresa.
      const respuesta = await tiposGastoApi.list(incluirInactivas, {
        skip: pagina * POR_PAGINA,
        limit: POR_PAGINA,
      }, { orden });
      setItems(respuesta.items);
      setTotal(respuesta.total);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al cargar las cuentas');
    } finally {
      setCargando(false);
    }
  }, [incluirInactivas, pagina, orden]);

  useEffect(() => { cargar(); }, [cargar]);

  // Cambiar el filtro de bajas devuelve la tabla a la primera pagina en el mismo
  // render en que se pide: pedir la pagina 3 del filtro nuevo mostraria datos de
  // una consulta que la persona ya no esta viendo.
  useEffect(() => {
    setPagina(0);
  }, [empresaActiva?.company_id]);

  const alternarInactivas = (activo: boolean) => {
    setIncluirInactivas(activo);
    setPagina(0);
  };

  // Cambiar la columna vuelve a la primera pagina: seguir en la 4 con otro
  // criterio mostraria una pagina que ya no es la primera del nuevo orden.
  const cambiarOrden = (campo: string) => {
    setOrden(alternarOrden(orden, campo));
    setPagina(0);
  };

  const abrir = (tipo: TipoGasto | 'nueva') => {
    setForma(tipo === 'nueva' ? VACIO : { clave: tipo.clave, nombre: tipo.nombre, variable: tipo.variable });
    setModal(tipo);
  };

  const guardar = async () => {
    try {
      setGuardando(true);
      const datos: TipoGastoCreate = {
        clave: forma.clave.trim().toUpperCase(),
        nombre: forma.nombre.trim(),
        variable: forma.variable,
      };
      if (modal === 'nueva') await tiposGastoApi.create(datos);
      else if (modal) await tiposGastoApi.update(modal.id, {
        nombre: datos.nombre,
        variable: datos.variable,
      });
      setModal(null);
      await cargar();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al guardar la cuenta');
    } finally {
      setGuardando(false);
    }
  };

  const darDeBaja = async (tipo: TipoGasto) => {
    if (!window.confirm(`¿Dar de baja la cuenta "${tipo.clave} - ${tipo.nombre}"? Ya no se podrá seleccionar en tickets nuevos.`)) {
      return;
    }
    try {
      await tiposGastoApi.update(tipo.id, { activo: false });
      await cargar();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al dar de baja la cuenta');
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Categorías de gasto</h1>
          <p className="text-sm text-gray-500 mt-1">
            Cuentas de esta empresa. El ticket guarda la cuenta elegida, no texto libre.
          </p>
        </div>
        {puede('administrar') && <Button onClick={() => abrir('nueva')}>Nueva categoría</Button>}
      </div>

      {error && <div className="bg-red-50 text-red-700 border border-red-200 rounded-lg p-3 text-sm">{error}</div>}

      <Card>
        <label className="flex items-center gap-2 text-sm text-gray-600 mb-3 cursor-pointer">
          <input
            type="checkbox"
            checked={incluirInactivas}
            onChange={(e) => alternarInactivas(e.target.checked)}
            className="w-4 h-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500 cursor-pointer"
          />
          Mostrar dadas de baja
        </label>

        {cargando ? <Loading message="Cargando cuentas..." /> : items.length === 0 ? (
          <EmptyState message="No hay cuentas todavía" />
        ) : (
          <>
            <Table
              columns={[
                { key: 'clave', header: 'Clave', ordenable: true, render: (t: TipoGasto) => <span className="font-mono">{t.clave}</span> },
                { key: 'nombre', header: 'Nombre', ordenable: true },
                {
                  key: 'variable', header: 'Tipo',
                  render: (t: TipoGasto) => <Badge variant={t.variable ? 'info' : 'default'}>{t.variable ? 'Variable' : 'Fija'}</Badge>,
                },
                { key: 'gastos', header: 'Gastos' },
                { key: 'productos', header: 'Productos' },
                {
                  key: 'activo', header: 'Estado', ordenable: true,
                  render: (t: TipoGasto) => <Badge variant={t.activo ? 'success' : 'warning'}>{t.activo ? 'Activa' : 'Dada de baja'}</Badge>,
                },
                {
                  key: 'acciones', header: 'Acciones',
                  render: (t: TipoGasto) => puede('administrar') && (
                    <div className="flex gap-2">
                      {/* El color no se elige aqui: `BotonAccion` traduce
                          "editar" a ambar y "dar de baja" a rojo, las mismas
                          dos clases que usa el resto del front. En una columna
                          de acciones, un boton transparente se lee como un dato
                          mas de la fila y no dice cual la retira. */}
                      <BotonAccion accion="editar" size="sm" onClick={() => abrir(t)}>Editar</BotonAccion>
                      {t.activo && t.gastos + t.productos === 0 && (
                        <BotonAccion accion="dar-de-baja" size="sm" onClick={() => darDeBaja(t)}>Dar de baja</BotonAccion>
                      )}
                    </div>
                  ),
                },
              ]}
              data={items}
              keyField="id"
              orden={orden}
              onOrden={cambiarOrden}
            />
            <Paginacion pagina={pagina} total={total} onCambiar={setPagina} etiqueta="categorías" />
          </>
        )}
      </Card>

      <Modal
        isOpen={modal !== null}
        onClose={() => setModal(null)}
        title={modal === 'nueva' ? 'Nueva categoría' : 'Editar categoría'}
      >
        <div className="space-y-4">
          {modal === 'nueva' && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">Clave</label>
              <Input
                value={forma.clave}
                onChange={(e) => setForma({ ...forma, clave: e.target.value.toUpperCase() })}
                placeholder="Ej. PAPELERIA"
                maxLength={50}
              />
              <p className="text-xs text-gray-500 mt-1">Es el código que agrupa el cierre; no se puede cambiar después.</p>
            </div>
          )}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Nombre</label>
            <Input
              value={forma.nombre}
              onChange={(e) => setForma({ ...forma, nombre: e.target.value })}
              placeholder="Ej. Papelería y oficina"
              maxLength={120}
            />
          </div>
          <label className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
            <input
              type="checkbox"
              checked={forma.variable}
              onChange={(e) => setForma({ ...forma, variable: e.target.checked })}
              className="w-4 h-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500 cursor-pointer"
            />
            Gasto variable (sube con la actividad)
          </label>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setModal(null)}>Cancelar</Button>
            <Button onClick={guardar} disabled={guardando || !forma.nombre.trim() || (modal === 'nueva' && !forma.clave.trim())}>
              {guardando ? 'Guardando...' : 'Guardar'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
