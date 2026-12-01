import { useState, useEffect, useCallback } from 'react';
import {
  bankTransactionsApi, bancosApi, estadosCuentaApi,
  type BankTransaction, type BankTransactionCreate,
  type BankTransactionRow, type ConciliacionCajaResponse,
  type Banco, type BancoCreate, type CuentaBancaria, type CuentaCreate,
  type EstadoCuentaPreview, type FilaConfirmada,
} from '../services/api';
import {
  Button, Input, Select, Modal, Table, Card, Badge, Loading, EmptyState, FileUpload,
  Paginacion, POR_PAGINA, alternarOrden, type OrdenTabla,
} from '../components/ui';
import { fecha } from '../utils/format';
import { AvisoSinEmpresa } from '../contextos/Empresa';
import { useEmpresa, usePermisos } from '../contextos/EmpresaContexto';
import { useNavegacion } from '../contextos/NavegacionContexto';
import { cajaChicaApi, type CajaChica } from '../services/cajaChica';

/** Los cuatro 422 que puede devolver `CuentaCreate`, dichos antes de gastar la
 * peticion. El servidor sigue siendo la autoridad: esto solo evita enviar un
 * cuerpo que ya sabemos que va a ser rechazado, y dice por que. */
export function validarCuenta(datos: CuentaCreate): string | null {
  if (!datos.banco_id) return 'Seleccione un banco antes de registrar la cuenta.';
  if (!datos.alias.trim()) return 'Escriba un alias para la cuenta.';
  if (datos.numero_cuenta.trim().length < 4) return 'El número de cuenta debe tener al menos 4 caracteres.';
  if (datos.clabe && datos.clabe.trim().length > 18) return 'La CLABE no puede tener más de 18 caracteres.';
  return null;
}

/** El error se pinta DENTRO del modal: el banner de la pagina queda detras del
 * overlay `z-50`, y un 422 que solo se ve al cerrar el modal no se ve. */
export function AvisoErrorDelModal({ mensaje }: { mensaje: string | null }) {
  if (!mensaje) return null;
  return (
    <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
      {mensaje}
    </div>
  );
}

/** El selector lleva una opcion VACIA. Sin ella, el estado arranca en `''`
 * pero el navegador muestra el primer banco como elegido: el formularioparece
 * completo y el servidor responde 422 por un UUID de longitud 0. */
export function FormularioCuenta({
  bancos,
  cuentaForm,
  onChange,
  error,
  submitting,
  onSubmit,
  onCancel,
}: {
  bancos: Banco[];
  cuentaForm: CuentaCreate;
  onChange: (datos: CuentaCreate) => void;
  error: string | null;
  submitting: boolean;
  onSubmit: (e: React.FormEvent) => void;
  onCancel: () => void;
}) {
  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <AvisoErrorDelModal mensaje={error} />
      <Select
        label="Banco"
        value={cuentaForm.banco_id}
        onChange={e => onChange({ ...cuentaForm, banco_id: e.target.value })}
        options={[
          { value: '', label: 'Seleccione un banco' },
          ...bancos.filter((b) => b.activo).map((b) => ({ value: b.id, label: b.nombre })),
        ]}
        required
      />
      <Input label="Alias" value={cuentaForm.alias} onChange={e => onChange({ ...cuentaForm, alias: e.target.value })} required />
      <Input
        label="Número de cuenta"
        value={cuentaForm.numero_cuenta}
        onChange={e => onChange({ ...cuentaForm, numero_cuenta: e.target.value })}
        required
      />
      <Input label="CLABE (opcional)" value={cuentaForm.clabe ?? ''} onChange={e => onChange({ ...cuentaForm, clabe: e.target.value })} />
      <p className="text-sm text-gray-600">
        El número completo y la CLABE se usan para cotejar el estado y nunca se muestran en el listado.
      </p>
      <div className="flex justify-end gap-3 pt-4 border-t">
        <Button variant="secondary" type="button" onClick={onCancel}>Cancelar</Button>
        <Button type="submit" disabled={submitting}>{submitting ? 'Guardando...' : 'Registrar'}</Button>
      </div>
    </form>
  );
}

export function BankTransactions() {
  const [transactions, setTransactions] = useState<BankTransaction[]>([]);
  const [pagina, setPagina] = useState(0);
  const [total, setTotal] = useState(0);
  const [orden, setOrden] = useState<OrdenTabla | undefined>({ campo: 'transaction_date', direccion: 'desc' });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Una sola empresa activa, la del contexto. Un selector aqui permitiria ver
  // cargos de una empresa mientras el header autoriza otra.
  const { empresaActiva } = useEmpresa();
  const { puede } = usePermisos();
  const { irA } = useNavegacion();
  const selectedCompany = empresaActiva?.company_id ?? '';
  const [cajasAbiertas, setCajasAbiertas] = useState<CajaChica[]>([]);
  const [conciliacionCaja, setConciliacionCaja] = useState<ConciliacionCajaResponse | null>(null);
  const [showModal, setShowModal] = useState(false);
  const [editingTx, setEditingTx] = useState<BankTransaction | null>(null);
  const [formData, setFormData] = useState<BankTransactionCreate>({ 
    company_id: '', transaction_date: '', amount: '', description: '' 
  });
  const [submitting, setSubmitting] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [previewData, setPreviewData] = useState<BankTransactionRow[]>([]);
  const [showPreviewModal, setShowPreviewModal] = useState(false);
  const [importing, setImporting] = useState(false);

  // Catalogo y lectura de estados. Las cuentas llegan enmascaradas: este
  // componente nunca tiene el numero completo ni la CLABE para mostrar.
  const [bancos, setBancos] = useState<Banco[]>([]);
  const [cuentas, setCuentas] = useState<CuentaBancaria[]>([]);
  const [estadoPreview, setEstadoPreview] = useState<EstadoCuentaPreview | null>(null);
  const [estadoFile, setEstadoFile] = useState<File | null>(null);
  const [filasEstado, setFilasEstado] = useState<FilaConfirmada[]>([]);
  const [filasOmitidas, setFilasOmitidas] = useState<number[]>([]);
  const [cuentaElegida, setCuentaElegida] = useState('');
  const [cuentaConfirmada, setCuentaConfirmada] = useState(false);
  const [procesandoEstado, setProcesandoEstado] = useState(false);
  const [showBancoModal, setShowBancoModal] = useState(false);
  const [bancoForm, setBancoForm] = useState<BancoCreate>({ nombre: '', alias: '' });
  const [showCuentaModal, setShowCuentaModal] = useState(false);
  const [cuentaForm, setCuentaForm] = useState<CuentaCreate>({
    banco_id: '', alias: '', numero_cuenta: '', clabe: '',
  });

  // `useCallback` no es adorno: el efecto de abajo solo debe recargar cuando
  // cambia la empresa, no en cada render. Sin el, poner `loadData` en las
  // dependencias (como exige eslint) disparaba una peticion nueva por cada
  // tecla del formulario.
  const loadData = useCallback(async () => {
    try {
      setLoading(true);
      const [txData, cajas] = await Promise.all([
        selectedCompany
          ? bankTransactionsApi.list(selectedCompany, {
              skip: pagina * POR_PAGINA, limit: POR_PAGINA,
            }, orden)
          : Promise.resolve({ items: [] as BankTransaction[], total: 0 }),
        selectedCompany ? cajaChicaApi.list() : Promise.resolve([]),
      ]);
      setTransactions(txData.items);
      setTotal(txData.total);
      const abiertas = cajas.filter((c) => c.estado !== 'cerrada');
      setCajasAbiertas(abiertas);
      const primera = abiertas[0];
      setConciliacionCaja(
        primera ? await cajaChicaApi.conciliacionBancaria(primera.id) : null
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al cargar datos');
    } finally {
      setLoading(false);
    }
  }, [selectedCompany, pagina, orden]);

  const loadCatalogo = useCallback(async () => {
    if (!selectedCompany) {
      setBancos([]);
      setCuentas([]);
      return;
    }
    try {
      const [b, c] = await Promise.all([bancosApi.listar(), bancosApi.cuentas()]);
      setBancos(b);
      setCuentas(c);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al cargar bancos y cuentas');
    }
  }, [selectedCompany]);

  useEffect(() => {
    setPagina(0);
  }, [selectedCompany]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    loadCatalogo();
  }, [loadCatalogo]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      if (editingTx) {
        await bankTransactionsApi.update(editingTx.id, formData);
      } else {
        await bankTransactionsApi.create(formData);
      }
      setShowModal(false);
      resetForm();
      loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al guardar');
    } finally {
      setSubmitting(false);
    }
  };

  const resetForm = () => {
    setFormData({ 
      company_id: selectedCompany || '', 
      transaction_date: new Date().toISOString().split('T')[0],
      amount: '', 
      description: '', 
      reference: '' 
    });
    setEditingTx(null);
  };

  const openCreateModal = () => {
    resetForm();
    setShowModal(true);
  };

  const openEditModal = (tx: BankTransaction) => {
    setFormData({
      company_id: tx.company_id,
      transaction_date: tx.transaction_date,
      amount: tx.amount,
      description: tx.description,
      reference: tx.reference || '',
    });
    setEditingTx(tx);
    setShowModal(true);
  };

  const handleDelete = async (id: string) => {
    if (!confirm('¿Eliminar este movimiento?')) return;
    try {
      await bankTransactionsApi.delete(id);
      loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al eliminar');
    }
  };

  /**
   * MEDIDO el 2026-10-10: el boton "Importar y Guardar" hacia
   * `handleImportCsv(previewData[0] as any)`.
   *
   * `previewData[0]` es una fila YA parseada (`{transaction_date, amount, ...}`),
   * y `handleImportCsv` espera un `File`. `FormData.append` con un objeto plano
   * lo convierte en la cadena `"[object Object]"`, el backend recibe texto donde
   * espera `UploadFile` y contesta 422. **El boton no podia funcionar nunca.**
   *
   * Y no era un `as any` de una linea: `handlePreviewCsv` recibia el `File`, lo
   * usaba para el preview y lo dejaba ir. No habia nada que reenviar. Por eso
   * aqui se retiene el archivo en el estado en vez de intentar adivinarlo desde
   * la previsualizacion.
   */
  const [csvFile, setCsvFile] = useState<File | null>(null);

  // ## POR QUE NO SE MANDAN NOMBRES DE COLUMNA NI FORMATO DE FECHA
  //
  // MEDIDO el 2026-10-12: este bloque mandaba `fecha`/`importe`/`concepto` y
  // `%d/%m/%Y` FIJOS, y con eso tres de cuatro CSVs reales de banco mexicano
  // daban 400. Un banco exporta `Fecha`, `Importe`, `Descripcion`; otro
  // `05/10/2026`; otro `2026-10-05` con punto y coma. Los cuatro son el mismo
  // archivo con distinta forma, y el unico que no podia leerlos era el que
  // exigia una forma exacta.
  //
  // Ahora NO se mandan: el backend detecta el separador y el formato de la
  // fecha sobre el contenido real, y dice cuales columnas encontró si falta
  // alguna. Mandarlos desde aqui fijaba el problema en el cliente, que es donde
  // no se puede ver el archivo.
  //
  // Los separadores de decimal y de miles SI se quedan, porque dependen de COMO
  // esta escrito el numero en ese banco y no se deducen del encabezado:
  //
  //   1,234.56  -> decimal '.', miles ','   (estilo中美)
  //   1.234,56  -> decimal ',', miles '.'   (estilo europeo)
  //
  // Mandar solo uno de los dos es peor que no mandar ninguno, porque convierte
  // 1.234,56 en 1.234 — cien veces el importe real, sin error ni aviso.
  const handlePreviewCsv = async (file: File) => {
    try {
      setPreviewing(true);
      const data = await bankTransactionsApi.importCsvPreview(file, {});
      setPreviewData(data);
      // El archivo se retiene para el paso de guardar. Sin esto, el unico
      // "archivo" disponible es una fila de la previsualizacion, y eso no es
      // un archivo.
      setCsvFile(file);
      setShowPreviewModal(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al previsualizar CSV');
    } finally {
      setPreviewing(false);
    }
  };

  const handleImportCsv = async (file: File) => {
    if (!selectedCompany) { setError('Selecciona una empresa primero'); return; }
    try {
      setImporting(true);
      // Sin columnas ni formato: los detecta el backend. Ver la razon en
      // `handlePreviewCsv`, que es donde se explica por que NO se mandan.
      await bankTransactionsApi.importCsvAndCreate(file, selectedCompany, {});
      setShowPreviewModal(false);
      loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al importar CSV');
    } finally {
      setImporting(false);
    }
  };

  const handleCrearBanco = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      await bancosApi.crear(bancoForm);
      setShowBancoModal(false);
      setBancoForm({ nombre: '', alias: '' });
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al registrar banco');
    } finally {
      setSubmitting(false);
    }
  };

  const handleCrearCuenta = async (e: React.FormEvent) => {
    e.preventDefault();
    // El navegador ya bloquea el `required`, pero el formulario tambien puede
    // enviarse desde codigo. Sin esta guardia el servidor responde 422 y el
    // operador no ve por que.
    const motivo = validarCuenta(cuentaForm);
    if (motivo) {
      setError(motivo);
      return;
    }
    try {
      setSubmitting(true);
      await bancosApi.crearCuenta(cuentaForm);
      setShowCuentaModal(false);
      setCuentaForm({ banco_id: '', alias: '', numero_cuenta: '', clabe: '' });
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al registrar cuenta');
    } finally {
      setSubmitting(false);
    }
  };

  const handlePreviewEstado = async (file: File, cuentaId?: string) => {
    if (!selectedCompany) { setError('Selecciona una empresa primero'); return; }
    try {
      setProcesandoEstado(true);
      const respuesta = await estadosCuentaApi.preview(file, cuentaId ? { cuenta_id: cuentaId } : {});
      setEstadoFile(file);
      setEstadoPreview(respuesta);
      setCuentaElegida(respuesta.cuenta_id);
      setCuentaConfirmada(false);
      setFilasOmitidas(respuesta.filas.filter((f) => f.requiere_revision).map((f) => f.indice));
      setFilasEstado(respuesta.filas.map((f) => ({
        indice: f.indice,
        transaction_date: f.transaction_date,
        amount: f.amount,
        description: f.description,
        reference: f.reference,
      })));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al leer el estado de cuenta');
    } finally {
      setProcesandoEstado(false);
    }
  };

  // Cambiar de candidato no cambia el cuerpo de la confirmacion: vuelve a pedir
  // el preview para que el servidor firme un token con la cuenta elegida.
  const handleCambiarCuenta = async (cuentaId: string) => {
    setCuentaElegida(cuentaId);
    setCuentaConfirmada(false);
    if (estadoFile) await handlePreviewEstado(estadoFile, cuentaId);
  };

  const actualizarFila = (indice: number, campo: keyof FilaConfirmada, valor: string) => {
    setFilasEstado((actuales) => actuales.map((fila) => {
      if (fila.indice !== indice) return fila;
      if (campo === 'indice') return fila;
      return { ...fila, [campo]: valor };
    }));
  };

  const alternarFila = (indice: number) => {
    setFilasOmitidas((actuales) => actuales.includes(indice)
      ? actuales.filter((i) => i !== indice)
      : [...actuales, indice]);
  };

  const handleConfirmarEstado = async () => {
    if (!estadoPreview) return;
    try {
      setProcesandoEstado(true);
      const respuesta = await estadosCuentaApi.confirmar({
        preview_token: estadoPreview.preview_token,
        cuenta_confirmada: cuentaConfirmada,
        filas: filasEstado.filter((f) => !filasOmitidas.includes(f.indice)),
      });
      setEstadoPreview(null);
      setEstadoFile(null);
      setFilasEstado([]);
      setFilasOmitidas([]);
      setError(null);
      await loadData();
      await loadCatalogo();
      alert(`Importadas ${respuesta.creadas} filas. Duplicadas: ${respuesta.omitidas_duplicadas}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al confirmar el estado');
    } finally {
      setProcesandoEstado(false);
    }
  };

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Movimientos Bancarios</h1>
          <p className="text-gray-500">Importa y gestiona tus extractos bancarios</p>
        </div>
        {puede('crear') && (
          <Button onClick={openCreateModal} disabled={!selectedCompany}>
            Nuevo Movimiento
          </Button>
        )}
      </div>

      <AvisoSinEmpresa mensaje="Elige una empresa activa en la barra lateral. El extracto no se puede importar sin saber a qué empresa pertenece." />

      {(cajasAbiertas.length > 0 || conciliacionCaja) && (
        <Card>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="font-medium text-gray-900">Caja chica y reposiciones</p>
              <p className="mt-1 text-sm text-gray-600">
                {cajasAbiertas.length === 0
                  ? 'No hay cajas abiertas en esta empresa.'
                  : `Abiertas: ${cajasAbiertas.map((c) => c.nombre).join(' · ')}`}
              </p>
              {conciliacionCaja && (
                <p className="mt-1 text-sm text-gray-600">
                  {conciliacionCaja.sin_cruzar} reposición(es) sin cargo que cuadre.{' '}
                  {conciliacionCaja.advertencia ?? ''}
                </p>
              )}
              <p className="mt-1 text-xs text-gray-500">
                El cruce es solo lectura: no marca el cargo como reconciliado.
              </p>
            </div>
            <Button variant="secondary" onClick={() => irA('cajachica')}>Ver caja chica</Button>
          </div>
        </Card>
      )}

      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="font-medium text-gray-900">Bancos y cuentas registradas</p>
            <p className="mt-1 text-sm text-gray-600">
              Un estado solo se lee si el banco está registrado y el documento nombra una cuenta de esta empresa.
            </p>
            {bancos.length === 0 && (
              <p className="mt-2 text-sm text-amber-700">No hay bancos registrados. Regístrelos antes de subir un estado.</p>
            )}
            {bancos.map((banco) => (
              <p key={banco.id} className="mt-1 text-sm text-gray-700">
                <span className="font-medium">{banco.nombre}</span>
                {banco.alias && <span className="text-gray-500"> · alias: {banco.alias}</span>}
                {!banco.activo && <span className="ml-2 text-amber-700">inactivo</span>}
              </p>
            ))}
            {cuentas.map((cuenta) => (
              <p key={cuenta.id} className="mt-1 text-sm text-gray-700">
                {cuenta.alias} · {cuenta.banco_nombre ?? '—'} · {cuenta.numero_cuenta_masked ?? `…${cuenta.ultimos4}`}
                {!cuenta.activa && <span className="ml-2 text-amber-700">dada de baja</span>}
              </p>
            ))}
          </div>
          {puede('administrar') && selectedCompany && (
            <div className="flex gap-2">
              <Button variant="secondary" onClick={() => { setError(null); setShowBancoModal(true); }}>Registrar banco</Button>
              <Button variant="secondary" onClick={() => { setError(null); setShowCuentaModal(true); }} disabled={bancos.length === 0}>
                Registrar cuenta
              </Button>
            </div>
          )}
        </div>
      </Card>

      <Card>
        <div className="flex flex-wrap gap-4 items-end">
          <div className="flex-1 min-w-[200px]">
            <p className="text-sm font-medium text-gray-700 mb-1">Estado de cuenta (PDF o imagen)</p>
            <p className="text-sm text-gray-600">
              El banco y la cuenta se identifican en el servidor. Verá las filas propuestas antes de guardar.
            </p>
          </div>
          {selectedCompany && puede('crear') && (
            <FileUpload
              accept=".pdf,.png,.jpg,.jpeg,.heic"
              onChange={files => files[0] && handlePreviewEstado(files[0])}
              label="Leer estado de cuenta"
              disabled={procesandoEstado}
            />
          )}
        </div>
      </Card>

      <Card>
        <div className="flex flex-wrap gap-4 items-end">
          <div className="flex-1 min-w-[200px]">
            <p className="text-sm font-medium text-gray-700 mb-1">Empresa activa</p>
            <p className="text-sm text-gray-900">{empresaActiva?.name ?? 'Sin empresa activa'}</p>
          </div>
          {selectedCompany && (
            <FileUpload
              accept=".csv"
              onChange={files => files[0] && handlePreviewCsv(files[0])}
              label="Previsualizar CSV"
              disabled={previewing}
            />
          )}
        </div>
      </Card>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center justify-between">
          <span>{error}</span>
          <Button variant="ghost" size="sm" onClick={() => setError(null)}>×</Button>
        </div>
      )}

      {selectedCompany ? (
        <Card>
          {loading ? (
            <Loading message="Cargando movimientos..." />
          ) : transactions.length === 0 ? (
            <EmptyState 
              message="No hay movimientos. Crea uno manualmente o importa un CSV."
              icon={<svg className="w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>}
            />
          ) : (
            <Table
              columns={[
                // `fecha()`, no `new Date(...)`. MEDIDO el 2026-10-12: un movimiento con
                // `transaction_date = "2026-10-01"` se mostraba `30/9/2026`, porque
                // `new Date('2026-10-01')` es medianoche UTC y Mexico es UTC-6.
                // Y en una conciliación esa fecha es la que cruza el gasto con el
                // banco. Ver `utils/format.ts`.
                { key: 'transaction_date', header: 'Fecha', ordenable: true, render: (t: BankTransaction) => fecha(t.transaction_date) },
                { key: 'amount', header: 'Monto', ordenable: true, render: (t: BankTransaction) => (
                  <span className={`font-medium ${Number(t.amount) >= 0 ? 'text-green-700' : 'text-red-700'}`}>
                    ${Number(t.amount).toLocaleString('es-MX', {minimumFractionDigits: 2})}
                  </span>
                )},
                { key: 'description', header: 'Descripción', ordenable: true, render: (t: BankTransaction) => <span className="max-w-xs truncate block">{t.description}</span> },
                { key: 'is_reconciled', header: 'Conciliado', ordenable: true, render: (t: BankTransaction) =>
                  t.is_reconciled ? <Badge variant="success">Sí</Badge> : <Badge variant="warning">No</Badge>
                },
                { key: 'reference', header: 'Referencia', render: (t: BankTransaction) => t.reference ? <code className="text-sm">{t.reference}</code> : <span className="text-gray-400">-</span> },
                { key: 'actions', header: 'Acciones', render: (t: BankTransaction) => (
                  <div className="flex gap-2">
                    {puede('editar') && (
                      <Button variant="edit" size="sm" onClick={(e) => { e.stopPropagation(); openEditModal(t); }}>Editar</Button>
                    )}
                    {puede('borrar') && (
                      <Button variant="danger" size="sm" onClick={(e) => { e.stopPropagation(); handleDelete(t.id); }}>Eliminar</Button>
                    )}
                  </div>
                )},
              ]}
              data={transactions}
              keyField="id"
              orden={orden}
              onOrden={(campo) => {
                setOrden(alternarOrden(orden, campo));
                setPagina(0);
              }}
            />
          )}
          <Paginacion
            pagina={pagina}
            total={total}
            onCambiar={setPagina}
            etiqueta="movimientos"
          />
        </Card>
      ) : (
        <Card>
          <EmptyState 
            message="Selecciona una empresa para ver y gestionar sus movimientos bancarios"
            icon={<svg className="w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z" /></svg>}
          />
        </Card>
      )}

      {/* Modal Crear/Editar Movimiento */}
      <Modal isOpen={showModal} onClose={() => { setShowModal(false); resetForm(); }} title={editingTx ? 'Editar Movimiento' : 'Nuevo Movimiento'}>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <Input label="Empresa" disabled value={formData.company_id} />
            <Input label="Fecha" type="date" value={formData.transaction_date} onChange={e => setFormData({...formData, transaction_date: e.target.value})} required />
          </div>
          <Input label="Monto (negativo = gasto)" type="number" step="0.01" value={formData.amount} onChange={e => setFormData({...formData, amount: e.target.value})} required placeholder="-125.50" />
          <Input label="Descripción" value={formData.description} onChange={e => setFormData({...formData, description: e.target.value})} required />
          <Input label="Referencia" value={formData.reference} onChange={e => setFormData({...formData, reference: e.target.value})} placeholder="REF001" />
          <div className="flex justify-end gap-3 pt-4 border-t">
            <Button variant="secondary" type="button" onClick={() => { setShowModal(false); resetForm(); }}>Cancelar</Button>
            <Button type="submit" disabled={submitting}>{submitting ? 'Guardando...' : (editingTx ? 'Actualizar' : 'Crear')}</Button>
          </div>
        </form>
      </Modal>

      {/* Modal Preview CSV */}
      <Modal isOpen={showPreviewModal} onClose={() => { setShowPreviewModal(false); setPreviewData([]); }} title="Previsualizar CSV" className="max-w-4xl">
        <div className="space-y-4">
          {previewData.length > 0 ? (
            <>
              <p className="text-sm text-gray-600">{previewData.length} transacciones detectadas</p>
              <div className="max-h-96 overflow-auto">
                <Table
                  columns={[
                    { key: 'transaction_date', header: 'Fecha', render: (t: BankTransactionRow) => t.transaction_date },
                    { key: 'amount', header: 'Monto', render: (t: BankTransactionRow) => <span className={Number(t.amount) >= 0 ? 'text-green-700' : 'text-red-700'}>${Number(t.amount).toLocaleString('es-MX', {minimumFractionDigits: 2})}</span> },
                    { key: 'description', header: 'Descripción', render: (t: BankTransactionRow) => t.description },
                    { key: 'reference', header: 'Referencia', render: (t: BankTransactionRow) => t.reference || '-' },
                  ]}
                  data={previewData.slice(0, 20)}
                  keyField="transaction_date"
                />
              </div>
              {previewData.length > 20 && <p className="text-sm text-gray-500 text-center">Mostrando 20 de {previewData.length} transacciones</p>}
              <div className="flex justify-end gap-3 pt-4 border-t">
                <Button variant="secondary" onClick={() => { setShowPreviewModal(false); setPreviewData([]); setCsvFile(null); }}>Cancelar</Button>
                <Button
                  onClick={() => csvFile && handleImportCsv(csvFile)}
                  disabled={importing || !selectedCompany || !csvFile}
                >{importing ? 'Importando...' : 'Importar y Guardar'}</Button>
              </div>
            </>
          ) : (
            <p className="text-gray-500 text-center py-8">No se pudieron detectar transacciones válidas en el archivo.</p>
          )}
        </div>
      </Modal>

      {/* Mantenedor de bancos */}
      <Modal isOpen={showBancoModal} onClose={() => setShowBancoModal(false)} title="Registrar banco">
        <form onSubmit={handleCrearBanco} className="space-y-4">
          <AvisoErrorDelModal mensaje={error} />
          <Input label="Nombre" value={bancoForm.nombre} onChange={e => setBancoForm({ ...bancoForm, nombre: e.target.value })} required />
          <Input
            label="Alias (separados por coma)"
            value={bancoForm.alias}
            onChange={e => setBancoForm({ ...bancoForm, alias: e.target.value })}
            placeholder="BBVA, Bancomer, BBVA Bancomer"
          />
          <p className="text-sm text-gray-600">Los alias se usan solo para identificar el banco en el documento.</p>
          <div className="flex justify-end gap-3 pt-4 border-t">
            <Button variant="secondary" type="button" onClick={() => setShowBancoModal(false)}>Cancelar</Button>
            <Button type="submit" disabled={submitting}>{submitting ? 'Guardando...' : 'Registrar'}</Button>
          </div>
        </form>
      </Modal>

      {/* Mantenedor de cuentas de la empresa */}
      <Modal isOpen={showCuentaModal} onClose={() => setShowCuentaModal(false)} title="Registrar cuenta">
        <FormularioCuenta
          bancos={bancos}
          cuentaForm={cuentaForm}
          onChange={setCuentaForm}
          error={error}
          submitting={submitting}
          onSubmit={handleCrearCuenta}
          onCancel={() => setShowCuentaModal(false)}
        />
      </Modal>

      {/* Preview de estado: la cuenta la firma el token, las filas se revisan */}
      <Modal
        isOpen={estadoPreview !== null}
        onClose={() => { setEstadoPreview(null); setEstadoFile(null); setFilasEstado([]); setFilasOmitidas([]); }}
        title="Revisar estado de cuenta"
        className="max-w-6xl"
      >
        {estadoPreview && (
          <div className="space-y-4">
            <div className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
              <p><strong>Banco detectado:</strong> {estadoPreview.banco_detectado ?? estadoPreview.banco_nombre}</p>
              <p><strong>Cuenta:</strong> {estadoPreview.cuenta_numero_masked ?? `…${estadoPreview.ultimos4}`} · coincidencia: {estadoPreview.coincidencia}</p>
              <p><strong>Fuente:</strong> {estadoPreview.fuente} · SHA-256: <code>{estadoPreview.documento_sha256.slice(0, 16)}…</code></p>
            </div>

            {estadoPreview.seleccion_requerida && estadoPreview.candidatos.length > 1 && (
              <Select
                label="Cuenta propuesta (elija la correcta)"
                value={cuentaElegida}
                onChange={e => handleCambiarCuenta(e.target.value)}
                options={estadoPreview.candidatos.map((c) => ({
                  value: c.cuenta_id,
                  label: `${c.banco_nombre} · ${c.cuenta_numero_masked ?? `…${c.ultimos4}`} · ${c.coincidencia}`,
                }))}
              />
            )}

            {estadoPreview.requiere_confirmacion_cuenta && (
              <label className="flex items-start gap-2 text-sm text-amber-800">
                <input
                  type="checkbox"
                  checked={cuentaConfirmada}
                  onChange={e => setCuentaConfirmada(e.target.checked)}
                  className="mt-1"
                />
                <span>El documento solo muestra los últimos 4 dígitos. Confirmo que la cuenta propuesta es la correcta.</span>
              </label>
            )}

            <div className="max-h-96 overflow-auto">
              <table className="min-w-full divide-y divide-gray-200 text-sm">
                <thead className="bg-slate-100 text-slate-700">
                  <tr>
                    <th className="px-2 py-2 text-left">Incluir</th>
                    <th className="px-2 py-2 text-left">Fecha</th>
                    <th className="px-2 py-2 text-left">Monto</th>
                    <th className="px-2 py-2 text-left">Concepto</th>
                    <th className="px-2 py-2 text-left">Referencia</th>
                    <th className="px-2 py-2 text-left">Lectura</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {estadoPreview.filas.map((f) => {
                    const propuesta = estadoPreview.filas.find((p) => p.indice === f.indice);
                    return (
                      <tr key={f.indice}>
                        <td className="px-2 py-1">
                          <input
                            type="checkbox"
                            checked={!filasOmitidas.includes(f.indice)}
                            onChange={() => alternarFila(f.indice)}
                          />
                        </td>
                        <td className="px-2 py-1">
                          <input
                            type="date"
                            value={f.transaction_date}
                            onChange={e => actualizarFila(f.indice, 'transaction_date', e.target.value)}
                            className="border rounded px-2 py-1"
                          />
                        </td>
                        <td className="px-2 py-1">
                          <input
                            type="number"
                            step="0.01"
                            value={f.amount}
                            onChange={e => actualizarFila(f.indice, 'amount', e.target.value)}
                            className="w-28 border rounded px-2 py-1"
                          />
                        </td>
                        <td className="px-2 py-1">
                          <input
                            value={f.description}
                            onChange={e => actualizarFila(f.indice, 'description', e.target.value)}
                            className="w-64 border rounded px-2 py-1"
                          />
                        </td>
                        <td className="px-2 py-1">
                          <input
                            value={f.reference ?? ''}
                            onChange={e => actualizarFila(f.indice, 'reference', e.target.value)}
                            className="w-32 border rounded px-2 py-1"
                          />
                        </td>
                        <td className="px-2 py-1">
                          {propuesta?.requiere_revision
                            ? <Badge variant="warning">Revisar</Badge>
                            : <Badge variant="success">{propuesta?.confianza}</Badge>}
                          {propuesta?.motivos.length ? (
                            <span className="block text-xs text-gray-500">{propuesta.motivos.join('; ')}</span>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="flex justify-end gap-3 pt-4 border-t">
              <Button
                variant="secondary"
                onClick={() => { setEstadoPreview(null); setEstadoFile(null); setFilasEstado([]); setFilasOmitidas([]); }}
              >
                Cancelar
              </Button>
              <Button
                onClick={handleConfirmarEstado}
                disabled={procesandoEstado || filasEstado.length - filasOmitidas.length === 0}
              >
                {procesandoEstado ? 'Guardando...' : 'Confirmar movimientos'}
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}