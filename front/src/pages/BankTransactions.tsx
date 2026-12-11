import { useState, useEffect, useCallback } from 'react';
import {
  bankTransactionsApi, bancosApi, estadosCuentaApi, paymentSourcesApi,
  type BankTransaction, type BankTransactionCreate,
  type BankTransactionClassificationUpdate,
  type BankTransactionRow, type ConciliacionCajaResponse,
  type Banco, type BancoCreate, type CuentaBancaria, type CuentaCreate,
  type CuentaUpdate, type EstadoCuentaPreview, type FilaConfirmada,
  type PaymentSource, type PaymentSourceCreate, type TipoFuentePago,
  type TipoMovimientoBancario,
} from '../services/api';
import {
  Button, Input, Select, Modal, Table, Card, Badge, Loading, EmptyState, FileUpload,
  Paginacion, POR_PAGINA, alternarOrden, type OrdenTabla,
} from '../components/ui';
import { BotonAccion } from '../components/BotonAccion';
import { dinero, fecha } from '../utils/format';
import { AvisoSinEmpresa } from '../contextos/Empresa';
import { useEmpresa, usePermisos } from '../contextos/EmpresaContexto';
import { useNavegacion } from '../contextos/NavegacionContexto';
import { cajaChicaApi, type CajaChica } from '../services/cajaChica';

/** Los cuatro 422 que puede devolver `CuentaCreate`, dichos antes de gastar la
 * peticion. El servidor sigue siendo la autoridad: esto solo evita enviar un
 * cuerpo que ya sabemos que va a ser rechazado, y dice por que. */
export function validarCuenta(
  datos: CuentaCreate,
  modo: 'crear' | 'editar' = 'crear',
): string | null {
  if (modo === 'crear' && !datos.banco_id) return 'Seleccione un banco antes de registrar la cuenta.';
  if (!datos.alias.trim()) return 'Escriba un alias para la cuenta.';
  // En edicion el numero puede venir vacio: significa "conservar el actual".
  // El servidor no devuelve el numero completo, solo la mascara, asi que no se
  // puede precargar. Mandar la mascara como numero seria peor que no mandarlo.
  if (modo === 'crear' && datos.numero_cuenta.trim().length < 4) {
    return 'El número de cuenta debe tener al menos 4 caracteres.';
  }
  if (modo === 'editar' && datos.numero_cuenta.trim()) {
    const digitos = datos.numero_cuenta.replace(/\D/g, '');
    if (digitos.length < 4) return 'El número de cuenta debe tener al menos 4 dígitos.';
  }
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

/** Etiquetas de clasificación (3D). El servidor guarda el código en inglés;
 *  la pantalla muestra el texto en español. Un código que el servidor no
 *  reconoce se muestra tal cual, no se inventa una etiqueta. */
export const ETIQUETAS_TIPO_MOVIMIENTO: Record<string, string> = {
  cargo_operativo: 'Cargo operativo',
  abono_operativo: 'Abono operativo',
  transferencia_interna: 'Transferencia interna',
  pago_tarjeta: 'Pago de tarjeta',
  fondeo_caja_chica: 'Fondeo de caja chica',
  retiro_caja_chica: 'Retiro de caja chica',
  comision_bancaria: 'Comisión bancaria',
  interes_bancario: 'Interés bancario',
  impuesto_bancario: 'Impuesto bancario',
  ajuste_bancario: 'Ajuste bancario',
  pendiente_clasificar: 'Pendiente de clasificar',
};

export const TIPOS_MOVIMIENTO: TipoMovimientoBancario[] = [
  'cargo_operativo', 'abono_operativo', 'transferencia_interna', 'pago_tarjeta',
  'fondeo_caja_chica', 'retiro_caja_chica', 'comision_bancaria', 'interes_bancario',
  'impuesto_bancario', 'ajuste_bancario', 'pendiente_clasificar',
];

export const ETIQUETAS_TIPO_FUENTE: Record<TipoFuentePago, string> = {
  cuenta_bancaria: 'Cuenta bancaria',
  caja_chica: 'Caja chica',
  tarjeta_credito: 'Tarjeta de crédito',
  tarjeta_debito: 'Tarjeta de débito',
  efectivo: 'Efectivo',
  otro: 'Otro',
};

/** La coherencia tipo/referencia de una fuente de pago, antes de gastar la
 *  petición. Es la misma regla del servidor
 *  (`app/schemas/payment_source.py::_coherencia_tipo`): cuenta bancaria exige
 *  `bank_account_id` y prohíbe caja; caja chica al revés; el resto ninguno. */
export function validarFuentePago(
  datos: PaymentSourceCreate,
): string | null {
  if (!datos.nombre.trim()) return 'Escriba un nombre para la fuente de pago.';
  if (datos.tipo === 'cuenta_bancaria' && !datos.bank_account_id) {
    return 'Una fuente de cuenta bancaria requiere una cuenta bancaria.';
  }
  if (datos.tipo === 'cuenta_bancaria' && datos.caja_chica_id) {
    return 'Una fuente de cuenta bancaria no debe llevar caja chica.';
  }
  if (datos.tipo === 'caja_chica' && !datos.caja_chica_id) {
    return 'Una fuente de caja chica requiere una caja chica.';
  }
  if (datos.tipo === 'caja_chica' && datos.bank_account_id) {
    return 'Una fuente de caja chica no debe llevar cuenta bancaria.';
  }
  if (datos.tipo !== 'cuenta_bancaria' && datos.tipo !== 'caja_chica'
    && (datos.bank_account_id || datos.caja_chica_id)) {
    return 'Este tipo de fuente no debe llevar cuenta bancaria ni caja chica.';
  }
  return null;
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
  modo = 'crear',
  numeroActual,
}: {
  bancos: Banco[];
  cuentaForm: CuentaCreate;
  onChange: (datos: CuentaCreate) => void;
  error: string | null;
  submitting: boolean;
  onSubmit: (e: React.FormEvent) => void;
  onCancel: () => void;
  modo?: 'crear' | 'editar';
  /** Mascara del numero guardado, solo para decir que se conserva si se deja vacio. */
  numeroActual?: string | null;
}) {
  const editando = modo === 'editar';
  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <AvisoErrorDelModal mensaje={error} />
      <Select
        label="Banco"
        value={cuentaForm.banco_id}
        onChange={e => onChange({ ...cuentaForm, banco_id: e.target.value })}
        options={[
          { value: '', label: 'Seleccione un banco' },
          // En edicion se incluye el banco actual aunque este dado de baja: si
          // no, el selector mostraria el primer banco como elegido y guardaria
          // una cuenta en un banco que nadie eligio.
          ...bancos
            .filter((b) => b.activo || b.id === cuentaForm.banco_id)
            .map((b) => ({ value: b.id, label: b.nombre })),
        ]}
        disabled={editando}
        required
      />
      <Input label="Alias" value={cuentaForm.alias} onChange={e => onChange({ ...cuentaForm, alias: e.target.value })} required />
      <Input
        label={editando ? 'Número de cuenta (corregir)' : 'Número de cuenta'}
        value={cuentaForm.numero_cuenta}
        onChange={e => onChange({ ...cuentaForm, numero_cuenta: e.target.value })}
        placeholder={editando ? `Dejar en blanco para conservar ${numeroActual ?? 'el actual'}` : undefined}
        required={!editando}
      />
      {editando && (
        <p className="text-sm text-gray-600">
          El servidor nunca devuelve el número completo, así que no se puede precargar.
          Escriba el número correcto solo si hay que corregirlo; el listado volverá a mostrar
          los últimos cuatro dígitos nuevos. El banco no se puede cambiar: para eso registre
          otra cuenta y dé de baja esta.
        </p>
      )}
      <Input label="CLABE (opcional)" value={cuentaForm.clabe ?? ''} onChange={e => onChange({ ...cuentaForm, clabe: e.target.value })} placeholder={editando ? 'Dejar en blanco para conservar la actual' : undefined} />
      <p className="text-sm text-gray-600">
        El número completo y la CLABE se usan para cotejar el estado y nunca se muestran en el listado.
      </p>
      <div className="flex justify-end gap-3 pt-4 border-t">
        <Button variant="secondary" type="button" onClick={onCancel}>Cancelar</Button>
        <Button type="submit" disabled={submitting}>
          {submitting ? 'Guardando...' : editando ? 'Guardar cambios' : 'Registrar'}
        </Button>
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
  // `null` = alta; un banco = edicion. El mismo modal sirve para las dos cosas
  // porque los campos son los mismos; lo que cambia es el verbo y la ruta.
  const [bancoEditando, setBancoEditando] = useState<Banco | null>(null);
  const [showCuentaModal, setShowCuentaModal] = useState(false);
  const [cuentaForm, setCuentaForm] = useState<CuentaCreate>({
    banco_id: '', alias: '', numero_cuenta: '', clabe: '',
  });
  const [cuentaEditando, setCuentaEditando] = useState<CuentaBancaria | null>(null);

  // Fuentes de pago de la empresa activa (3D). Se cargan con el catálogo de
  // bancos y cuentas porque el formulario las necesita como selectores.
  const [fuentesPago, setFuentesPago] = useState<PaymentSource[]>([]);
  const [showFuenteModal, setShowFuenteModal] = useState(false);
  const [fuenteEditando, setFuenteEditando] = useState<PaymentSource | null>(null);
  const [fuenteForm, setFuenteForm] = useState<PaymentSourceCreate>({
    tipo: 'cuenta_bancaria', nombre: '', moneda: 'MXN',
    bank_account_id: null, caja_chica_id: null, referencia_masked: null,
  });
  const [fuenteError, setFuenteError] = useState<string | null>(null);

  // Clasificación de un movimiento (3D). `excluir` es texto para poder
  // distinguir los tres estados: '' = automático del servidor (null),
  // 'true' = excluir, 'false' = no excluir.
  const [clasificarTx, setClasificarTx] = useState<BankTransaction | null>(null);
  const [clasificarForm, setClasificarForm] = useState<{
    movement_kind: TipoMovimientoBancario;
    excluir: '' | 'true' | 'false';
    related_payment_source_id: string;
    related_caja_chica_id: string;
    classification_notes: string;
  }>({
    movement_kind: 'cargo_operativo', excluir: '', related_payment_source_id: '',
    related_caja_chica_id: '', classification_notes: '',
  });
  const [contraparteId, setContraparteId] = useState('');
  const [clasificarError, setClasificarError] = useState<string | null>(null);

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
      setFuentesPago([]);
      return;
    }
    try {
      // `true` en los dos: un banco o una cuenta dados de baja tienen que
      // seguir viendose para poder reactivarlos. Sin esto, "dar de baja" los
      // hacia desaparecer y la unica salida era la base de datos.
      const [b, c, fuentes] = await Promise.all([
        bancosApi.listar(true), bancosApi.cuentas(true), paymentSourcesApi.list(true),
      ]);
      setBancos(b);
      setCuentas(c);
      setFuentesPago(fuentes);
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

  const abrirEditarBanco = (banco: Banco) => {
    setError(null);
    setBancoEditando(banco);
    setBancoForm({ nombre: banco.nombre, alias: banco.alias });
    setShowBancoModal(true);
  };

  const cerrarModalBanco = () => {
    setShowBancoModal(false);
    setBancoEditando(null);
    setBancoForm({ nombre: '', alias: '' });
  };

  const handleGuardarBanco = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      if (bancoEditando) {
        await bancosApi.actualizar(bancoEditando.id, {
          nombre: bancoForm.nombre,
          alias: bancoForm.alias ?? '',
        });
      } else {
        await bancosApi.crear(bancoForm);
      }
      cerrarModalBanco();
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al guardar el banco');
    } finally {
      setSubmitting(false);
    }
  };

  // El catalogo de bancos es GLOBAL: el nombre y los alias se usan para
  // reconocer el banco en los documentos de todas las empresas. Por eso la
  // confirmacion lo dice antes de tocar nada, en vez de dejar creer que la
  // baja solo afecta a la empresa activa.
  const desactivarBanco = async (banco: Banco) => {
    const aviso = `¿Dar de baja el banco "${banco.nombre}"?\n\n` +
      'El catálogo de bancos es compartido: dejará de reconocerse en los documentos de todas las empresas. ' +
      'Las cuentas y los movimientos ya importados se conservan.';
    if (!confirm(aviso)) return;
    try {
      setSubmitting(true);
      await bancosApi.desactivar(banco.id);
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al dar de baja el banco');
    } finally {
      setSubmitting(false);
    }
  };

  const reactivarBanco = async (banco: Banco) => {
    try {
      setSubmitting(true);
      await bancosApi.activar(banco.id);
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al reactivar el banco');
    } finally {
      setSubmitting(false);
    }
  };

  const abrirEditarCuenta = (cuenta: CuentaBancaria) => {
    setError(null);
    setCuentaEditando(cuenta);
    // El numero y la CLABE no se pueden precargar: el servidor solo devuelve
    // la mascara. Vacio significa "conservar el actual", y el formulario lo
    // dice; mandar `****6789` como numero seria inventar una cuenta.
    setCuentaForm({ banco_id: cuenta.banco_id, alias: cuenta.alias, numero_cuenta: '', clabe: '' });
    setShowCuentaModal(true);
  };

  const cerrarModalCuenta = () => {
    setShowCuentaModal(false);
    setCuentaEditando(null);
    setCuentaForm({ banco_id: '', alias: '', numero_cuenta: '', clabe: '' });
  };

  const handleGuardarCuenta = async (e: React.FormEvent) => {
    e.preventDefault();
    // El navegador ya bloquea el `required`, pero el formulario tambien puede
    // enviarse desde codigo. Sin esta guardia el servidor responde 422 y el
    // operador no ve por que.
    const motivo = validarCuenta(cuentaForm, cuentaEditando ? 'editar' : 'crear');
    if (motivo) {
      setError(motivo);
      return;
    }
    try {
      setSubmitting(true);
      if (cuentaEditando) {
        const cambios: CuentaUpdate = { alias: cuentaForm.alias.trim() };
        const numero = cuentaForm.numero_cuenta.trim();
        if (numero) cambios.numero_cuenta = numero;
        const clabe = cuentaForm.clabe?.trim();
        if (clabe) cambios.clabe = clabe;
        await bancosApi.actualizarCuenta(cuentaEditando.id, cambios);
      } else {
        await bancosApi.crearCuenta(cuentaForm);
      }
      cerrarModalCuenta();
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al guardar la cuenta');
    } finally {
      setSubmitting(false);
    }
  };

  const desactivarCuenta = async (cuenta: CuentaBancaria) => {
    const aviso = `¿Dar de baja la cuenta "${cuenta.alias}"?\n\n` +
      'Deja de ofrecerse para leer estados de cuenta, pero los movimientos ya importados se conservan ' +
      'y se puede reactivar después.';
    if (!confirm(aviso)) return;
    try {
      setSubmitting(true);
      await bancosApi.desactivarCuenta(cuenta.id);
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al dar de baja la cuenta');
    } finally {
      setSubmitting(false);
    }
  };

  const reactivarCuenta = async (cuenta: CuentaBancaria) => {
    try {
      setSubmitting(true);
      await bancosApi.activarCuenta(cuenta.id);
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al reactivar la cuenta');
    } finally {
      setSubmitting(false);
    }
  };

  // --- Fuentes de pago (3D) -------------------------------------------------
  const abrirCrearFuente = () => {
    setFuenteError(null);
    setFuenteEditando(null);
    setFuenteForm({
      tipo: 'cuenta_bancaria', nombre: '', moneda: 'MXN',
      bank_account_id: null, caja_chica_id: null, referencia_masked: null,
    });
    setShowFuenteModal(true);
  };

  const abrirEditarFuente = (fuente: PaymentSource) => {
    setFuenteError(null);
    setFuenteEditando(fuente);
    setFuenteForm({
      tipo: fuente.tipo, nombre: fuente.nombre, moneda: fuente.moneda,
      bank_account_id: fuente.bank_account_id, caja_chica_id: fuente.caja_chica_id,
      referencia_masked: fuente.referencia_masked,
    });
    setShowFuenteModal(true);
  };

  const handleGuardarFuente = async (e: React.FormEvent) => {
    e.preventDefault();
    const motivo = validarFuentePago(fuenteForm);
    if (motivo) { setFuenteError(motivo); return; }
    try {
      setSubmitting(true);
      setFuenteError(null);
      if (fuenteEditando) {
        // El tipo y las referencias no se cambian en edición: el servidor no
        // acepta `tipo` en PaymentSourceUpdate y cambiar la cuenta de una
        // fuente con asignaciones rompería la trazabilidad del origen.
        await paymentSourcesApi.update(fuenteEditando.id, {
          nombre: fuenteForm.nombre.trim(),
          moneda: (fuenteForm.moneda ?? 'MXN').trim().toUpperCase() || 'MXN',
          referencia_masked: fuenteForm.referencia_masked?.trim() || null,
        });
      } else {
        await paymentSourcesApi.create({
          ...fuenteForm,
          nombre: fuenteForm.nombre.trim(),
          moneda: (fuenteForm.moneda ?? 'MXN').trim().toUpperCase() || 'MXN',
          referencia_masked: fuenteForm.referencia_masked?.trim() || null,
        });
      }
      setShowFuenteModal(false);
      setFuenteEditando(null);
      await loadCatalogo();
    } catch (err) {
      setFuenteError(err instanceof Error ? err.message : 'Error al guardar la fuente de pago');
    } finally {
      setSubmitting(false);
    }
  };

  const cambiarEstadoFuente = async (fuente: PaymentSource) => {
    try {
      setSubmitting(true);
      if (fuente.activo) await paymentSourcesApi.desactivar(fuente.id);
      else await paymentSourcesApi.reactivar(fuente.id);
      await loadCatalogo();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error al cambiar la fuente de pago');
    } finally {
      setSubmitting(false);
    }
  };

  // --- Clasificación de movimientos (3D) -----------------------------------
  const abrirClasificar = (tx: BankTransaction) => {
    setClasificarError(null);
    setContraparteId('');
    setClasificarTx(tx);
    setClasificarForm({
      movement_kind: (tx.movement_kind as TipoMovimientoBancario) || 'pendiente_clasificar',
      excluir: tx.exclude_from_reconciliation === true ? 'true'
        : tx.exclude_from_reconciliation === false ? 'false' : '',
      related_payment_source_id: tx.related_payment_source_id ?? '',
      related_caja_chica_id: tx.related_caja_chica_id ?? '',
      classification_notes: tx.classification_notes ?? '',
    });
  };

  const handleGuardarClasificacion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!clasificarTx) return;
    try {
      setSubmitting(true);
      setClasificarError(null);
      const datos: BankTransactionClassificationUpdate = {
        movement_kind: clasificarForm.movement_kind,
        exclude_from_reconciliation: clasificarForm.excluir === '' ? null : clasificarForm.excluir === 'true',
        related_payment_source_id: clasificarForm.related_payment_source_id || null,
        related_caja_chica_id: clasificarForm.related_caja_chica_id || null,
        classification_notes: clasificarForm.classification_notes.trim() || null,
      };
      await bankTransactionsApi.clasificar(clasificarTx.id, datos);
      setClasificarTx(null);
      await loadData();
    } catch (err) {
      setClasificarError(err instanceof Error ? err.message : 'Error al clasificar el movimiento');
    } finally {
      setSubmitting(false);
    }
  };

  const handleVincularTransferencia = async () => {
    if (!clasificarTx || !contraparteId) return;
    try {
      setSubmitting(true);
      setClasificarError(null);
      await bankTransactionsApi.vincularTransferencia(clasificarTx.id, {
        counterparty_transaction_id: contraparteId,
        notes: clasificarForm.classification_notes.trim() || null,
      });
      setClasificarTx(null);
      setContraparteId('');
      await loadData();
    } catch (err) {
      setClasificarError(err instanceof Error ? err.message : 'Error al vincular la transferencia');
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
        <p className="font-medium text-gray-900">Bancos y cuentas registradas</p>
        <p className="mt-1 text-sm text-gray-600">
          Un estado solo se lee si el banco está registrado y el documento nombra una cuenta de esta empresa.
        </p>
        {bancos.length === 0 && (
          <p className="mt-2 text-sm text-amber-700">No hay bancos registrados. Regístrelos antes de subir un estado.</p>
        )}

        {/* Una sola rejilla: el encabezado y cada fila comparten el mismo
            `px-3`, así que los botones de alta y los de cada fila caen en la
            misma columna derecha. Antes el encabezado estaba en un flex aparte
            y la lista vivía en su columna izquierda: los botones de fila
            quedaban 13px más adentro y, con pocas filas, a media tarjeta. */}
        <div className="mt-3 overflow-hidden rounded-lg border border-gray-200">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-200 bg-slate-100 px-3 py-2">
            <span className="text-sm font-medium text-gray-700">Registrados</span>
            {puede('administrar') && selectedCompany && (
              <div className="flex shrink-0 gap-2">
                {/* `size="sm"`, el mismo que las acciones de cada fila: con el
                    tamano por omision estos dos botones median 40px y los de la
                    columna derecha 32px, asi que la columna se leia como dos
                    bloques desalineados aunque el borde derecho coincidiera. */}
                <Button size="sm" variant="secondary" onClick={() => { setError(null); setBancoEditando(null); setBancoForm({ nombre: '', alias: '' }); setShowBancoModal(true); }}>
                  Registrar banco
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => { setError(null); setCuentaEditando(null); setCuentaForm({ banco_id: '', alias: '', numero_cuenta: '', clabe: '' }); setShowCuentaModal(true); }}
                  disabled={bancos.length === 0}
                >
                  Registrar cuenta
                </Button>
              </div>
            )}
          </div>

          {bancos.length > 0 && (
            <p className="border-b border-gray-100 bg-slate-50 px-3 py-1 text-xs font-semibold uppercase tracking-wide text-gray-500">
              Bancos
            </p>
          )}
          {bancos.map((banco) => (
            <div
              key={banco.id}
              className="flex items-center justify-between gap-3 border-b border-gray-100 px-3 py-2 text-sm last:border-b-0"
            >
              <div className="min-w-0 text-gray-700">
                <span className="font-medium">{banco.nombre}</span>
                {banco.alias && <span className="text-gray-500"> · alias: {banco.alias}</span>}
                {!banco.activo && (
                  <span className="ml-2 text-amber-700">inactivo (no se reconoce en documentos nuevos)</span>
                )}
              </div>
              {puede('administrar') && (
                <div className="flex shrink-0 gap-2">
                  <BotonAccion accion="editar" size="sm" onClick={() => abrirEditarBanco(banco)}>
                    Editar
                  </BotonAccion>
                  {banco.activo ? (
                    <BotonAccion accion="dar-de-baja" size="sm" onClick={() => desactivarBanco(banco)} disabled={submitting}>
                      Dar de baja
                    </BotonAccion>
                  ) : (
                    <BotonAccion accion="activar" size="sm" onClick={() => reactivarBanco(banco)} disabled={submitting}>
                      Activar
                    </BotonAccion>
                  )}
                </div>
              )}
            </div>
          ))}

          {cuentas.length > 0 && (
            <p className="border-b border-gray-100 bg-slate-50 px-3 py-1 text-xs font-semibold uppercase tracking-wide text-gray-500">
              Cuentas
            </p>
          )}
          {cuentas.map((cuenta) => (
            <div
              key={cuenta.id}
              className="flex items-center justify-between gap-3 border-b border-gray-100 px-3 py-2 text-sm last:border-b-0"
            >
              <div className="min-w-0 text-gray-700">
                <span className="font-medium">{cuenta.alias}</span>
                <span className="text-gray-500">
                  {' '}· {cuenta.banco_nombre ?? '—'} · {cuenta.numero_cuenta_masked ?? `…${cuenta.ultimos4}`}
                </span>
                {!cuenta.activa && <span className="ml-2 text-amber-700">dada de baja</span>}
              </div>
              {puede('administrar') && (
                <div className="flex shrink-0 gap-2">
                  {/* Aqui esta la opcion que faltaba para corregir el
                      numero de cuenta: el modal deja el campo vacio y
                      "Dejar en blanco para conservar" evita mandar la
                      mascara como si fuera el numero. */}
                  <BotonAccion accion="editar" size="sm" onClick={() => abrirEditarCuenta(cuenta)}>
                    Editar
                  </BotonAccion>
                  {cuenta.activa ? (
                    <BotonAccion accion="dar-de-baja" size="sm" onClick={() => desactivarCuenta(cuenta)} disabled={submitting}>
                      Dar de baja
                    </BotonAccion>
                  ) : (
                    <BotonAccion accion="reactivar" size="sm" onClick={() => reactivarCuenta(cuenta)} disabled={submitting}>
                      Reactivar
                    </BotonAccion>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      </Card>

      {/* Fuentes de pago de la empresa activa (3D). Son el origen del dinero
          con el que se liquidan los tickets: sin una fuente activa no se puede
          registrar una asignación de pago. La baja es lógica (desactivar) y se
          puede revertir; el servidor audita ambos cambios. */}
      <Card>
        <p className="font-medium text-gray-900">Fuentes de pago</p>
        <p className="mt-1 text-sm text-gray-600">
          Origen del dinero para liquidar tickets. Una fuente inactiva no se puede usar en asignaciones nuevas.
        </p>
        <div className="mt-3 overflow-hidden rounded-lg border border-gray-200">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-200 bg-slate-100 px-3 py-2">
            <span className="text-sm font-medium text-gray-700">Registradas</span>
            {puede('administrar') && selectedCompany && (
              <Button size="sm" variant="secondary" onClick={abrirCrearFuente}>
                Registrar fuente de pago
              </Button>
            )}
          </div>
          {fuentesPago.length === 0 ? (
            <p className="px-3 py-2 text-sm text-gray-500">No hay fuentes de pago registradas en esta empresa.</p>
          ) : fuentesPago.map((fuente) => (
            <div
              key={fuente.id}
              className="flex items-center justify-between gap-3 border-b border-gray-100 px-3 py-2 text-sm last:border-b-0"
            >
              <div className="min-w-0 text-gray-700">
                <span className="font-medium">{fuente.nombre}</span>
                <span className="text-gray-500">
                  {' '}· {ETIQUETAS_TIPO_FUENTE[fuente.tipo] ?? fuente.tipo} · {fuente.moneda}
                  {fuente.cuenta_bancaria_masked ? ` · ${fuente.cuenta_bancaria_masked}` : ''}
                  {fuente.caja_chica_nombre ? ` · caja: ${fuente.caja_chica_nombre}` : ''}
                  {fuente.referencia_masked ? ` · ${fuente.referencia_masked}` : ''}
                </span>
                {!fuente.activo && <span className="ml-2 text-amber-700">inactiva</span>}
              </div>
              {puede('administrar') && (
                <div className="flex shrink-0 gap-2">
                  <BotonAccion accion="editar" size="sm" onClick={() => abrirEditarFuente(fuente)}>
                    Editar
                  </BotonAccion>
                  {fuente.activo ? (
                    <BotonAccion accion="dar-de-baja" size="sm" onClick={() => void cambiarEstadoFuente(fuente)} disabled={submitting}>
                      Dar de baja
                    </BotonAccion>
                  ) : (
                    <BotonAccion accion="activar" size="sm" onClick={() => void cambiarEstadoFuente(fuente)} disabled={submitting}>
                      Activar
                    </BotonAccion>
                  )}
                </div>
              )}
            </div>
          ))}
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
                // Clasificación (3D): el tipo lo decide el servidor o una
                // persona; `exclude_from_reconciliation` dice si el movimiento
                // entra en la conciliación. Un movimiento excluido no es un
                // gasto duplicado: es una transferencia, una comisión o un
                // impuesto que no debe cruzarse con un ticket.
                { key: 'movement_kind', header: 'Clasificación', render: (t: BankTransaction) => (
                  <span>
                    <Badge variant={t.movement_kind === 'pendiente_clasificar' ? 'warning' : 'default'}>
                      {ETIQUETAS_TIPO_MOVIMIENTO[t.movement_kind ?? ''] ?? (t.movement_kind || 'Pendiente de clasificar')}
                    </Badge>
                    {t.exclude_from_reconciliation && (
                      <span className="ml-2"><Badge variant="info">Excluido</Badge></span>
                    )}
                  </span>
                ) },
                { key: 'cuenta', header: 'Cuenta', render: (t: BankTransaction) => (
                  t.cuenta_masked ? <span className="text-sm text-gray-600">{t.cuenta_masked}</span>
                    : t.cuenta_ultimos4 ? <span className="text-sm text-gray-600">…{t.cuenta_ultimos4}</span>
                    : <span className="text-gray-400">-</span>
                ) },
                { key: 'reference', header: 'Referencia', render: (t: BankTransaction) => t.reference ? <code className="text-sm">{t.reference}</code> : <span className="text-gray-400">-</span> },
                { key: 'actions', header: 'Acciones', render: (t: BankTransaction) => (
                  <div className="flex gap-2">
                    {puede('conciliar') && (
                      <BotonAccion accion="editar" size="sm" onClick={(e) => { e.stopPropagation(); abrirClasificar(t); }}>Clasificar</BotonAccion>
                    )}
                    {puede('editar') && (
                      <BotonAccion accion="editar" size="sm" onClick={(e) => { e.stopPropagation(); openEditModal(t); }}>Editar</BotonAccion>
                    )}
                    {puede('borrar') && (
                      <BotonAccion accion="eliminar" size="sm" onClick={(e) => { e.stopPropagation(); handleDelete(t.id); }}>Eliminar</BotonAccion>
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

      {/* Mantenedor de bancos: el mismo modal registra y edita */}
      <Modal
        isOpen={showBancoModal}
        onClose={cerrarModalBanco}
        title={bancoEditando ? 'Editar banco' : 'Registrar banco'}
      >
        <form onSubmit={handleGuardarBanco} className="space-y-4">
          <AvisoErrorDelModal mensaje={error} />
          <Input label="Nombre" value={bancoForm.nombre} onChange={e => setBancoForm({ ...bancoForm, nombre: e.target.value })} required />
          <Input
            label="Alias (separados por coma)"
            value={bancoForm.alias}
            onChange={e => setBancoForm({ ...bancoForm, alias: e.target.value })}
            placeholder="BBVA, Bancomer, BBVA Bancomer"
          />
          <p className="text-sm text-gray-600">Los alias se usan solo para identificar el banco en el documento.</p>
          {bancoEditando && (
            <p className="text-sm text-amber-800">
              El catálogo de bancos es compartido: cambiar el nombre o los alias afecta cómo se
              reconoce este banco en los documentos de <strong>todas</strong> las empresas.
            </p>
          )}
          <div className="flex justify-end gap-3 pt-4 border-t">
            <Button variant="secondary" type="button" onClick={cerrarModalBanco}>Cancelar</Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? 'Guardando...' : bancoEditando ? 'Guardar cambios' : 'Registrar'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Mantenedor de cuentas de la empresa: registra y edita */}
      <Modal
        isOpen={showCuentaModal}
        onClose={cerrarModalCuenta}
        title={cuentaEditando ? 'Editar cuenta' : 'Registrar cuenta'}
      >
        <FormularioCuenta
          bancos={bancos}
          cuentaForm={cuentaForm}
          onChange={setCuentaForm}
          error={error}
          submitting={submitting}
          onSubmit={handleGuardarCuenta}
          onCancel={cerrarModalCuenta}
          modo={cuentaEditando ? 'editar' : 'crear'}
          numeroActual={
            cuentaEditando
              ? cuentaEditando.numero_cuenta_masked ?? `…${cuentaEditando.ultimos4}`
              : null
          }
        />
      </Modal>

      {/* Mantenedor de fuentes de pago (3D): registra y edita. El tipo y las
          referencias solo se eligen al crear; en edición solo cambian nombre,
          moneda y referencia, como permite el servidor. */}
      <Modal
        isOpen={showFuenteModal}
        onClose={() => { setShowFuenteModal(false); setFuenteEditando(null); setFuenteError(null); }}
        title={fuenteEditando ? 'Editar fuente de pago' : 'Registrar fuente de pago'}
      >
        <form onSubmit={handleGuardarFuente} className="space-y-4">
          <AvisoErrorDelModal mensaje={fuenteError} />
          <Select
            label="Tipo"
            value={fuenteForm.tipo}
            onChange={e => setFuenteForm({ ...fuenteForm, tipo: e.target.value as TipoFuentePago })}
            options={(Object.keys(ETIQUETAS_TIPO_FUENTE) as TipoFuentePago[]).map((t) => ({ value: t, label: ETIQUETAS_TIPO_FUENTE[t] }))}
            disabled={Boolean(fuenteEditando)}
            required
          />
          <Input label="Nombre" value={fuenteForm.nombre} onChange={e => setFuenteForm({ ...fuenteForm, nombre: e.target.value })} required />
          <Input label="Moneda" value={fuenteForm.moneda} onChange={e => setFuenteForm({ ...fuenteForm, moneda: e.target.value.toUpperCase() })} placeholder="MXN" required />
          {fuenteForm.tipo === 'cuenta_bancaria' && (
            <Select
              label="Cuenta bancaria"
              value={fuenteForm.bank_account_id ?? ''}
              onChange={e => setFuenteForm({ ...fuenteForm, bank_account_id: e.target.value || null })}
              options={[
                { value: '', label: 'Seleccione una cuenta' },
                ...cuentas.filter((c) => c.activa).map((c) => ({
                  value: c.id, label: `${c.alias} · ${c.numero_cuenta_masked ?? `…${c.ultimos4}`}`,
                })),
              ]}
              disabled={Boolean(fuenteEditando)}
              required
            />
          )}
          {fuenteForm.tipo === 'caja_chica' && (
            <Select
              label="Caja chica"
              value={fuenteForm.caja_chica_id ?? ''}
              onChange={e => setFuenteForm({ ...fuenteForm, caja_chica_id: e.target.value || null })}
              options={[
                { value: '', label: 'Seleccione una caja' },
                ...cajasAbiertas.map((c) => ({ value: c.id, label: c.nombre })),
              ]}
              disabled={Boolean(fuenteEditando)}
              required
            />
          )}
          <Input label="Referencia enmascarada (opcional)" value={fuenteForm.referencia_masked ?? ''} onChange={e => setFuenteForm({ ...fuenteForm, referencia_masked: e.target.value || null })} placeholder="**** 1234" />
          <div className="flex justify-end gap-3 pt-4 border-t">
            <Button variant="secondary" type="button" onClick={() => { setShowFuenteModal(false); setFuenteEditando(null); setFuenteError(null); }}>Cancelar</Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? 'Guardando...' : fuenteEditando ? 'Guardar cambios' : 'Registrar'}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Clasificar un movimiento (3D). `exclude_from_reconciliation` en
          "Automático" deja que el servidor decida: excluye comisiones,
          intereses, impuestos, pagos de tarjeta y fondeos/retiros, y una
          transferencia interna solo si ya tiene contraparte. Vincular una
          transferencia clasifica AMBOS movimientos y los excluye. */}
      <Modal
        isOpen={clasificarTx !== null}
        onClose={() => { setClasificarTx(null); setClasificarError(null); setContraparteId(''); }}
        title={clasificarTx ? `Clasificar movimiento · ${clasificarTx.description}` : 'Clasificar movimiento'}
      >
        {clasificarTx && (
          <form onSubmit={handleGuardarClasificacion} className="space-y-4">
            <AvisoErrorDelModal mensaje={clasificarError} />
            <p className="text-sm text-gray-600">
              {fecha(clasificarTx.transaction_date)} · {dinero(clasificarTx.amount)} · {clasificarTx.reference ?? 'sin referencia'}
            </p>
            <Select
              label="Tipo de movimiento"
              value={clasificarForm.movement_kind}
              onChange={e => setClasificarForm({ ...clasificarForm, movement_kind: e.target.value as TipoMovimientoBancario })}
              options={TIPOS_MOVIMIENTO.map((t) => ({ value: t, label: ETIQUETAS_TIPO_MOVIMIENTO[t] }))}
              required
            />
            <Select
              label="Excluir de la conciliación"
              value={clasificarForm.excluir}
              onChange={e => setClasificarForm({ ...clasificarForm, excluir: e.target.value as '' | 'true' | 'false' })}
              options={[
                { value: '', label: 'Automático (lo decide el servidor)' },
                { value: 'true', label: 'Sí, excluir' },
                { value: 'false', label: 'No, incluir' },
              ]}
            />
            <Select
              label="Fuente de pago relacionada (opcional)"
              value={clasificarForm.related_payment_source_id}
              onChange={e => setClasificarForm({ ...clasificarForm, related_payment_source_id: e.target.value })}
              options={[
                { value: '', label: 'Ninguna' },
                ...fuentesPago.filter((f) => f.activo).map((f) => ({
                  value: f.id, label: `${f.nombre} · ${ETIQUETAS_TIPO_FUENTE[f.tipo] ?? f.tipo}`,
                })),
              ]}
            />
            <Select
              label="Caja chica relacionada (opcional)"
              value={clasificarForm.related_caja_chica_id}
              onChange={e => setClasificarForm({ ...clasificarForm, related_caja_chica_id: e.target.value })}
              options={[
                { value: '', label: 'Ninguna' },
                ...cajasAbiertas.map((c) => ({ value: c.id, label: c.nombre })),
              ]}
            />
            <Input label="Notas de clasificación (opcional)" value={clasificarForm.classification_notes} onChange={e => setClasificarForm({ ...clasificarForm, classification_notes: e.target.value })} />
            {clasificarForm.movement_kind === 'transferencia_interna' && (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-3">
                <p className="text-sm font-medium text-gray-700">Vincular transferencia interna</p>
                <p className="text-sm text-gray-600">
                  La contraparte debe tener el monto opuesto exacto y una fecha a no más de 2 días.
                  Al vincular, ambos movimientos quedan como transferencia interna y excluidos.
                </p>
                <Select
                  label="Movimiento contraparte"
                  value={contraparteId}
                  onChange={e => setContraparteId(e.target.value)}
                  options={[
                    { value: '', label: 'Seleccione la contraparte' },
                    ...transactions
                      .filter((t) => t.id !== clasificarTx.id && Number(t.amount) === -Number(clasificarTx.amount))
                      .map((t) => ({
                        value: t.id,
                        label: `${fecha(t.transaction_date)} · ${dinero(t.amount)} · ${t.description}`,
                      })),
                  ]}
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!contraparteId || submitting}
                  onClick={() => void handleVincularTransferencia()}
                >
                  Vincular transferencia
                </Button>
              </div>
            )}
            <div className="flex justify-end gap-3 pt-4 border-t">
              <Button variant="secondary" type="button" onClick={() => { setClasificarTx(null); setClasificarError(null); setContraparteId(''); }}>Cancelar</Button>
              <Button type="submit" disabled={submitting}>
                {submitting ? 'Guardando...' : 'Guardar clasificación'}
              </Button>
            </div>
          </form>
        )}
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

            {(estadoPreview.seleccion_requerida || estadoPreview.requiere_confirmacion_cuenta) && puede('administrar') && (
              <div className="rounded-lg border border-slate-200 bg-white p-3 text-sm text-slate-700">
                <p>Si la cuenta correcta no está registrada, regístrala y vuelve a leer el estado de cuenta.</p>
                <div className="mt-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => { setEstadoPreview(null); setEstadoFile(null); setFilasEstado([]); setFilasOmitidas([]); setCuentaEditando(null); setCuentaForm({ banco_id: '', alias: '', numero_cuenta: '', clabe: '' }); setShowCuentaModal(true); }}
                  >
                    Registrar cuenta
                  </Button>
                </div>
              </div>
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