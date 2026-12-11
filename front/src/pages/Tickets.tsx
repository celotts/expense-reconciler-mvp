import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  ticketsApi, paymentSourcesApi, paymentAllocationsApi,
  type Ticket, type TicketCreate, type TicketExtractionResult, type Company,
  type PaymentSource, type PaymentAllocation, type EstadoPagoTicket,
} from '../services/api';
import { AvisoSinEmpresa } from '../contextos/Empresa';
import { useEmpresa, usePermisos } from '../contextos/EmpresaContexto';
import { useNavegacion } from '../contextos/NavegacionContexto';
import { cajaChicaApi, type CajaChica } from '../services/cajaChica';
import { tiposGastoApi, type TipoGasto } from '../services/tiposGasto';
import {
  Button, Input, Modal, Table, Card, Badge, Loading, EmptyState, FileUpload, CameraCapture,
  Paginacion, POR_PAGINA, Select, alternarOrden, type OrdenTabla,
} from '../components/ui';
import {
  validateTicketForm, hasErrors, normalizeTicketForm,
  type TicketFormErrors, UNKNOWN_PROVIDER,
} from '../utils/validation';
import { dinero, fecha } from '../utils/format';
import { VeredictoTicket } from '../components/VeredictoTicket';
import { BotonAccion } from '../components/BotonAccion';
import { ComprobanteAlLado } from '../components/ComprobanteAlLado';

/** Como se filtra esta pantalla.
 *
 *  `sinClasificar` existe por el camino que llega desde el tablero: la barra
 *  gris a la que se le da clic. Es un filtro mas y no una pantalla aparte, y a
 *  proposito: clasificar un ticket es editarlo, y tener dos pantallas para lo
 *  mismo obliga a mantener dos listas, dos tablas y dos caminos para el mismo
 *  PATCH. */
type Filtro = 'todos' | 'sinClasificar' | 'clasificados';

/** Estado de pago (3D). Lo calcula el servidor al aplicar/revertir una
 *  asignación y viene en el ticket (`paid_amount`, `payment_status`): la
 *  pantalla solo lo pinta, no recalcula el cuadre. Un ticket sin esos campos
 *  (respuesta vieja) se lee como pendiente, sin pagar nada. */
export const ETIQUETAS_ESTADO_PAGO: Record<EstadoPagoTicket, string> = {
  pendiente_pago: 'Pendiente',
  parcialmente_pagado: 'Parcial',
  pagado: 'Pagado',
  // El servidor rechaza el sobrepago con 409, así que no debería verse; la
  // etiqueta existe solo porque el tipo lo contempla y el mapa debe cubrirlo.
  sobrepagado: 'Sobrepagado',
};

export function estadoPagoDe(t: Ticket): EstadoPagoTicket {
  return (t.payment_status as EstadoPagoTicket) || 'pendiente_pago';
}

export function pagadoDe(t: Ticket): number {
  return Number(t.paid_amount ?? 0) || 0;
}

export function Tickets({ filtroInicial }: { filtroInicial?: Filtro }) {
  // La empresa activa es la misma que usan Escáner y Caja Chica. Un selector
  // local aqui permitiria ver tickets de una empresa y crear gasto en otra; el
  // backend rechazaria el cruce con 409, pero la pantalla ya habia mostrado
  // datos ajenos antes de que llegara el error.
  const { empresaActiva, empresas } = useEmpresa();
  const { puede } = usePermisos();
  const { irA } = useNavegacion();
  const companies: Array<Pick<Company, 'id' | 'name' | 'tax_id'>> = empresas.map((m) => ({
    id: m.company_id,
    name: m.name,
    tax_id: m.tax_id,
  }));
  const selectedCompany = empresaActiva?.company_id ?? '';
  const [cajasAbiertas, setCajasAbiertas] = useState<CajaChica[]>([]);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  // El total lo cuenta el servidor con los MISMOS filtros del `select`. Contar
  // las filas que vinieron en la pagina daria siempre "1 de 1" aunque hubiera
  // 200 tickets, y no habria forma de llegar al resto.
  const [totalTickets, setTotalTickets] = useState(0);
  const [pagina, setPagina] = useState(0);
  // Las cuentas vienen del catalogo de la BD, buscadas en el servidor. Un
  // `select` con 500 opciones traia el catalogo entero en cada carga de tickets.
  const [categorias, setCategorias] = useState<TipoGasto[]>([]);
  const [buscaCategoria, setBuscaCategoria] = useState('');
  const [orden, setOrden] = useState<OrdenTabla | undefined>({ campo: 'expense_date', direccion: 'desc' });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filtro, setFiltro] = useState<Filtro>(filtroInicial ?? 'todos');
  // Que se abre en la pantalla que se acaba de llegar. Se sincroniza con
  // `filtroInicial` para que el clic en la barra gris del tablero abra aqui en
  // modo "sin clasificar" y no en la lista completa, que es lo que pasaria si
  // solo se usara el estado inicial: seLee una vez y nunca mas.
  useEffect(() => {
    if (filtroInicial) setFiltro(filtroInicial);
  }, [filtroInicial]);

  // Cambiar la columna ordena en el servidor y vuelve a la primera pagina.
  const cambiarOrden = (campo: string) => {
    setOrden(alternarOrden(orden, campo));
    setPagina(0);
  };

  // Seleccion multiple para clasificar en lote.
  const [seleccionados, setSeleccionados] = useState<Set<string>>(new Set());
  const [clasificando, setClasificando] = useState(false);
  const [categoriaLote, setCategoriaLote] = useState('');  // ID del catálogo; '' desclasifica

  const [showModal, setShowModal] = useState(false);
  const [editingTicket, setEditingTicket] = useState<Ticket | null>(null);
  const [formData, setFormData] = useState<TicketCreate>({
    company_id: '', provider_name: '', total_amount: '', expense_date: ''
  });
  const [submitting, setSubmitting] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [extractionResult, setExtractionResult] = useState<TicketExtractionResult | null>(null);
  // Aviso visible en el modal de extraccion cuando la IA no pudo leer un campo.
  const [extractionWarnings, setExtractionWarnings] = useState<string[]>([]);
  const [showExtractModal, setShowExtractModal] = useState(false);
  const [showCamera, setShowCamera] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Ticket | null>(null);

  // Pago del ticket (3D). El modal carga las fuentes activas de la empresa y
  // las asignaciones del ticket; aplicar y revertir recalculan el estado en
  // el servidor y la lista se vuelve a pedir para pintar el nuevo estado.
  const [pagoTicket, setPagoTicket] = useState<Ticket | null>(null);
  const [pagoAsignaciones, setPagoAsignaciones] = useState<PaymentAllocation[]>([]);
  const [pagoFuentes, setPagoFuentes] = useState<PaymentSource[]>([]);
  const [pagoForm, setPagoForm] = useState({
    payment_source_id: '', allocated_amount: '', allocation_date: '',
    notes: '', bank_transaction_id: '',
  });
  const [pagoError, setPagoError] = useState<string | null>(null);
  const [pagoCargando, setPagoCargando] = useState(false);
  const [revertirId, setRevertirId] = useState<string | null>(null);
  const [motivoRevertir, setMotivoRevertir] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [formErrors, setFormErrors] = useState<TicketFormErrors>({});
  // El archivo original del que salio la extraccion.
  //
  // Antes se perdia: handleExtract hacia la peticion de preview y luego soltaba
  // el File. El ticket se creaba despues por POST /tickets/, que es captura
  // manual y no guarda comprobante. Resultado: por la UI ningun ticket tenia el
  // original, y el muestreo de exactitud no tenia contra que contrastar.
  //
  // Se retiene aqui y se adjunta despues de crear, para no quitar el paso de
  // revision: el usuario confirma y corrige lo que leyó la IA antes de que exista
  // como registro contable.
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [avisoDocumento, setAvisoDocumento] = useState<string | null>(null);
  // Aviso de que editar cambia el significado del ticket. Sin el, elegir
  // "revisar y editar" parece la version menos completa de la misma accion.
  const [avisoEdicionManual, setAvisoEdicionManual] = useState<string | null>(null);
  // El veredicto del gate tras aceptar una lectura, para enseñarlo de inmediato.
  // Antes de esto el usuario creaba un ticket automatico y no se enteraba de que
  // habia pasado por el gate, ni de si habiaauto-aprobado o no.
  const [ultimoVeredicto, setUltimoVeredicto] = useState<Ticket | null>(null);

  // La carga depende de la empresa y del filtro, y solo de esos dos. Sin
  // `useCallback`, anadir `loadData` a las dependencias (lo que pide eslint)
  // haria que cada cambio del formulario volviera a pedir los 500 tickets.
  // La clave de consulta junta empresa y filtro. Cuando cambia, la pagina vuelve
  // a cero ANTES de pedir: si se pidiera la pagina 4 con el filtro nuevo y luego
  // se corrigiera a la 0, la tabla mostraria por un instante datos de una
  // consulta que ya no es la que el usuario eligio.
  const claveConsulta = `${selectedCompany}|${filtro}`;
  const claveAplicada = useRef(claveConsulta);

  const loadData = useCallback(async () => {
    const cambioDeConsulta = claveAplicada.current !== claveConsulta;
    const paginaEfectiva = cambioDeConsulta ? 0 : pagina;
    if (cambioDeConsulta) {
      claveAplicada.current = claveConsulta;
      setPagina(0);
    }
    try {
      setLoading(true);
      // El filtro se pide al servidor y no se filtra en el navegador. Traer 500
      // para descartar 400 era ademas una mentira: con un limite bajo, "no hay
      // sin clasificar" podia significar solo "no habia en la primera pagina".
      // Ahora el servidor cuenta con los mismos filtros y aqui se piden solo 10.
      const [ticketsPagina, cajas] = await Promise.all([
        selectedCompany
          ? ticketsApi.list(selectedCompany, {
              sinCategoria: filtro === 'sinClasificar',
              conCategoria: filtro === 'clasificados',
              skip: paginaEfectiva * POR_PAGINA,
              limit: POR_PAGINA,
              orden,
            })
          : Promise.resolve({ items: [] as Ticket[], total: 0 }),
        selectedCompany ? cajaChicaApi.list() : Promise.resolve([]),
      ]);
      setTickets(ticketsPagina.items);
      setTotalTickets(ticketsPagina.total);
      setCajasAbiertas(cajas.filter((caja) => caja.estado !== 'cerrada'));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al cargar datos');
    } finally {
      setLoading(false);
    }
  }, [selectedCompany, filtro, pagina, claveConsulta, orden]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // El desplegable busca en el servidor, con el mismo limite de 10. Buscar en
  // el navegador exigiria haber traido antes todas las cuentas.
  useEffect(() => {
    let vivo = true;
    if (!selectedCompany) {
      setCategorias([]);
      return;
    }
    tiposGastoApi.list(false, { skip: 0, limit: POR_PAGINA }, { buscar: buscaCategoria })
      .then((r) => { if (vivo) setCategorias(r.items); })
      .catch(() => { if (vivo) setCategorias([]); });
    return () => { vivo = false; };
  }, [selectedCompany, buscaCategoria]);

  // Al cambiar de filtro o de empresa, la seleccion se vacia. Sin esto, se
  // seleccionan cinco tickets en "sin clasificar", se cambia a "clasificados" y
  // la barra dice "5 seleccionados" sobre tickets que ya no estan en pantalla:
  // se clasifican cinco cosas que la persona no vio, y el resultado no se puede
  // explicar.
  useEffect(() => {
    setSeleccionados(new Set());
  }, [selectedCompany, filtro]);

  const alternarSeleccion = (id: string) => {
    setSeleccionados((prev) => {
      const siguiente = new Set(prev);
      if (siguiente.has(id)) siguiente.delete(id);
      else siguiente.add(id);
      return siguiente;
    });
  };

  const alternarTodos = () => {
    setSeleccionados((prev) =>
      prev.size === tickets.length ? new Set() : new Set(tickets.map((t) => t.id)),
    );
  };

  /** Clasifica lo seleccionado de golpe.
   *
   *  Se manda la categoria y nada mas: el endpoint no toca el estado de
   *  extraccion ni mete nada en la cola. Clasificar es un dato del gasto, no una
   *  aprobacion, y si se mezclaran las dos cosas "ya lo clasifique" pareceria
   *  una entrada mas de trabajo pendiente. */
  const clasificarSeleccion = async () => {
    if (seleccionados.size === 0) return;
    const ids = Array.from(seleccionados);
    // Cadena vacia = desclasificar. Se permite a proposito: corregir una
    // clasificacion equivocada tiene que ser tan facil como poner la correcta,
    // y si no hay salida, la gente deja de clasificar por miedo a equivocarse.
    const destino = categoriaLote === '' ? null : categoriaLote;

    try {
      setClasificando(true);
      setError(null);
      const r = await tiposGastoApi.asignarLote(ids, destino);
      // Si el servidor toco menos de los pedidos, se dice. Puede pasar sin que
      // haya un fallo: alguien borro un ticket entre que se abrio la pantalla
      // y se envio el PATCH. Decir "clasificados 200" cuando fueron 198 deja a
      // la persona creyendo que hay dos que se le quedaron, y no hay forma de
      // saber cuales.
      if (r.actualizados < r.pedidos) {
        setError(
          `Se clasificaron ${r.actualizados} de ${r.pedidos}: ` +
          `${r.pedidos - r.actualizados} ya no existían.`,
        );
      }
      setSeleccionados(new Set());
      setCategoriaLote('');
      await loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo clasificar');
    } finally {
      setClasificando(false);
    }
  };


  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const normalized = normalizeTicketForm(formData);
    const errors = validateTicketForm(normalized);
    setFormErrors(errors);
    if (hasErrors(errors)) return;  // no golpear la API con datos invalidos

    try {
      setSubmitting(true);
      setError(null);
      if (editingTicket) {
        await ticketsApi.update(editingTicket.id, normalized);
      } else {
        const creado = await ticketsApi.create(normalized);

        // El comprobante original se sube DESPUES de crear, y su fallo no
        // deshace el ticket. El backend guarda la fila y los bytes con un
        // SAVEPOINT separado justamente para esto: perder el archivo es
        // recuperable (se vuelve a subir con PUT /tickets/{id}/documento),
        // perder el gasto no lo es.
        if (pendingFile) {
          try {
            await ticketsApi.subirDocumento(creado.id, pendingFile);
            setAvisoDocumento(null);
          } catch (e) {
            setAvisoDocumento(
              'El ticket se guardó, pero el comprobante original no se pudo adjuntar. ' +
              'Vuelve a subirlo desde la ficha del ticket.'
            );
          }
        }
      }
      setShowModal(false);
      resetForm();
      await loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al guardar');
    } finally {
      setSubmitting(false);
    }
  };

  const resetForm = () => {
    setFormData({ 
      company_id: selectedCompany || '', 
      provider_name: '', 
      total_amount: '', 
      tax_amount: '0', 
      expense_date: new Date().toISOString().split('T')[0],
      category: '',
      tipo_gasto_id: null,
      raw_text: ''
    });
    setEditingTicket(null);
    setFormErrors({});
    // Sin esto, el comprobante del ticket anterior se adjuntaria al siguiente.
    setPendingFile(null);
    setExtractionResult(null);
  };

  const openCreateModal = () => {
    resetForm();
    setShowModal(true);
  };

  const openEditModal = (ticket: Ticket) => {
    setFormErrors({});
    setFormData({
      company_id: ticket.company_id,
      provider_name: ticket.provider_name,
      provider_tax_id: ticket.provider_tax_id || '',
      total_amount: ticket.total_amount,
      tax_amount: ticket.tax_amount,
      expense_date: ticket.expense_date,
      category: ticket.category || '',
      tipo_gasto_id: ticket.tipo_gasto_id ?? null,
      raw_text: ticket.raw_text || '',
    });
    setEditingTicket(ticket);
    setShowModal(true);
  };

  const requestDelete = (ticket: Ticket) => setDeleteTarget(ticket);

  // --- Pago del ticket (3D) -------------------------------------------------
  const cargarPago = async (ticket: Ticket) => {
    const [fuentes, asignaciones] = await Promise.all([
      paymentSourcesApi.list(false),
      paymentAllocationsApi.porTicket(ticket.id),
    ]);
    setPagoFuentes(fuentes);
    setPagoAsignaciones(asignaciones);
  };

  const abrirPago = async (ticket: Ticket) => {
    setPagoError(null);
    setRevertirId(null);
    setMotivoRevertir('');
    setPagoForm({
      payment_source_id: '', allocated_amount: '', allocation_date: ticket.expense_date,
      notes: '', bank_transaction_id: '',
    });
    setPagoTicket(ticket);
    setPagoCargando(true);
    try {
      await cargarPago(ticket);
    } catch (e) {
      setPagoError(e instanceof Error ? e.message : 'Error al cargar el pago');
    } finally {
      setPagoCargando(false);
    }
  };

  const handleAplicarPago = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pagoTicket) return;
    const monto = Number(pagoForm.allocated_amount);
    if (!Number.isFinite(monto) || monto <= 0) {
      setPagoError('Escriba un monto mayor que 0.');
      return;
    }
    try {
      setPagoCargando(true);
      setPagoError(null);
      const resultado = await paymentAllocationsApi.aplicar({
        ticket_id: pagoTicket.id,
        payment_source_id: pagoForm.payment_source_id,
        bank_transaction_id: pagoForm.bank_transaction_id || null,
        allocated_amount: pagoForm.allocated_amount,
        currency: 'MXN',
        allocation_date: pagoForm.allocation_date,
        notes: pagoForm.notes.trim() || null,
      });
      // El servidor devuelve el estado recalculado del ticket: se pinta en
      // la tabla volviendo a pedir la lista, no confiando en el cálculo local.
      setPagoForm((f) => ({ ...f, allocated_amount: '', notes: '' }));
      await cargarPago({ ...pagoTicket, paid_amount: String(resultado.ticket_paid_amount), payment_status: resultado.ticket_payment_status });
      setPagoTicket((t) => t ? { ...t, paid_amount: String(resultado.ticket_paid_amount), payment_status: resultado.ticket_payment_status } : t);
      await loadData();
    } catch (err) {
      setPagoError(err instanceof Error ? err.message : 'Error al aplicar el pago');
    } finally {
      setPagoCargando(false);
    }
  };

  const handleRevertirPago = async (allocationId: string) => {
    if (!pagoTicket) return;
    try {
      setPagoCargando(true);
      setPagoError(null);
      const resultado = await paymentAllocationsApi.revertir(allocationId, motivoRevertir.trim() || undefined);
      setRevertirId(null);
      setMotivoRevertir('');
      await cargarPago({ ...pagoTicket, paid_amount: String(resultado.ticket_paid_amount), payment_status: resultado.ticket_payment_status });
      setPagoTicket((t) => t ? { ...t, paid_amount: String(resultado.ticket_paid_amount), payment_status: resultado.ticket_payment_status } : t);
      await loadData();
    } catch (err) {
      setPagoError(err instanceof Error ? err.message : 'Error al revertir el pago');
    } finally {
      setPagoCargando(false);
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    try {
      setDeleting(true);
      await ticketsApi.delete(deleteTarget.id);
      setDeleteTarget(null);
      await loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al eliminar');
    } finally {
      setDeleting(false);
    }
  };

  const handleExtract = async (file: File, fileType: 'pdf' | 'image' = 'pdf') => {
    if (!selectedCompany) { setError('Selecciona una empresa primero'); return; }
    try {
      setExtracting(true);
      setError(null);
      setAvisoDocumento(null);
      const result = await ticketsApi.extract(file, fileType);
      setExtractionResult(result);
      setExtractionWarnings(collectExtractionWarnings(result));
      // Se retiene el archivo para adjuntarlo al ticket cuando el usuario
      // confirme. El endpoint de preview no persiste nada.
      setPendingFile(file);
      setShowExtractModal(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error al extraer datos');
    } finally {
      setExtracting(false);
    }
  };

  const handleCameraCapture = (file: File) => {
    setShowCamera(false);
    handleExtract(file, 'image');
  };

  /**
   * La IA no siempre logra leer todos los campos. Convertimos los fallos en
   * avisos visibles en vez de dejar que el usuario descubra el problema al
   * confirmar el ticket.
   */
  const collectExtractionWarnings = (r: TicketExtractionResult): string[] => {
    const warnings: string[] = [];
    const name = (r.provider_name ?? '').trim();
    if (!name || name === UNKNOWN_PROVIDER) {
      warnings.push('No se pudo identificar el proveedor. Escríbelo manualmente.');
    }
    const total = Number(r.total_amount);
    if (!Number.isFinite(total) || total === 0) {
      warnings.push('El total viene en 0. Revisa el monto antes de crear el ticket.');
    }
    if (!r.expense_date) {
      warnings.push('No se pudo detectar la fecha. Revísala antes de crear el ticket.');
    }
    return warnings;
  };

  /** Traduce la etiqueta que leyó el modelo a una fila del catálogo.
   *
   *  Si no hay coincidencia exacta se guarda el texto y el ID queda nulo: inventar
   *  una cuenta parecida haría que el cierre contara el gasto donde no debe.
   */
  const idDeCategoria = (nombre?: string | null): string | null => {
    const buscado = (nombre ?? '').trim().toLowerCase();
    if (!buscado) return null;
    return categorias.find(
      (c) => c.nombre.trim().toLowerCase() === buscado || c.clave.trim().toLowerCase() === buscado,
    )?.id ?? null;
  };

  const abrirFormularioConExtraccion = () => {
    if (!extractionResult) return;
    setFormErrors({});
    setFormData({
      company_id: selectedCompany,
      provider_name: extractionResult.provider_name,
      provider_tax_id: extractionResult.provider_tax_id || '',
      total_amount: extractionResult.total_amount,
      tax_amount: extractionResult.tax_amount,
      expense_date: extractionResult.expense_date,
      category: extractionResult.category || '',
      tipo_gasto_id: idDeCategoria(extractionResult.category),
      raw_text: extractionResult.raw_text,
    });
    setShowExtractModal(false);
    setShowModal(true);
  };

  /** Cierra el modal de extraccion dejando la pantalla como estaba. */
  const cerrarExtraccion = () => {
    setShowExtractModal(false);
    setShowCamera(false);
    setExtractionResult(null);
    setExtractionWarnings([]);
  };

  /**
   * Via 1: el usuario ACEPTA la lectura tal cual.
   *
   * Pasa por `POST /tickets/extract-and-create`, que corre el confidence gate de
   * verdad: el ticket nace con `confidence`, `confidence_source` y el veredicto
   * que la evidencia sostiene, y si sale AUTO_APROBADO entra al muestreo del 5%.
   * Eso es lo que hace medible el SLO de exactitud por el camino que la gente
   * usa, que antes no pasaba por aqui.
   *
   * Se elige con un boton explicito, no comparando el formulario contra la
   * extraccion. Un diff de strings se rompe por cosas que no son correccion:
   * "4094.80" contra "4094.8", una fecha con otro formato, un rfc con espacios.
   * Ademas el usuario tiene que saber que esta eligiendo, porque las dos vias
   * ended en tickets con significado distinto.
   *
   * Si esta via falla (4xx), se degrada a la manual en vez de dejar al usuario
   * sin ticket: un ticket guardado con su comprobante vale mas que una lectura
   * perfecta que se perdio.
   */
  const aceptarLecturaDeIA = async () => {
    if (!pendingFile || !selectedCompany) return;
    const file = pendingFile;
    const fileType: 'pdf' | 'image' = file.type.startsWith('image/') || /\.(png|jpe?g)$/i.test(file.name)
      ? 'image' : 'pdf';
    try {
      setSubmitting(true);
      setError(null);
      setAvisoDocumento(null);
      const creado = await ticketsApi.extractAndCreate(file, selectedCompany, fileType);
      setUltimoVeredicto(creado);
      cerrarExtraccion();
      setShowModal(false);
      resetForm();
      await loadData();
    } catch (e) {
      // No se pierde la lectura: se vuelve a la via manual con el formulario
      // ya lleno, que es exactamente lo que el usuario iba a hacer.
      setError(
        'No se pudo guardar la lectura automática (' +
        (e instanceof Error ? e.message : 'error desconocido') +
        '). Se.abre el formulario para que la revises y la guardes a mano.'
      );
      abrirFormularioConExtraccion();
    } finally {
      setSubmitting(false);
    }
  };

  /**
   * Via 2: el usuario quiere EDITAR antes de guardar.
   *
   * Se registra como captura manual a proposito. Si una persona corrige a la IA,
   * el resultado ya no es lectura automatica, y contarlo como si lo fuera
   * inflaria la exactitud medida con datos que el sistema no leyo solo. El
   * formulario lo dice, para que no parezca un fallo.
   */
  const editarAntesDeGuardar = () => {
    setAvisoEdicionManual(
      'Vas a corregir estos datos, así que el ticket se guardará como captura manual ' +
      'y no contará para la medición de exactitud de la IA.'
    );
    abrirFormularioConExtraccion();
  };

  // ¿Este modal tiene un comprobante que mostrar al lado? Solo al editar uno que
  // ya existe: al crear no hay papel todavia, y abrir el ancho del modal para
  // dejar una columna vacia seria una mudanza de diseno sin motivo.
  const conPapel = Boolean(editingTicket?.tiene_documento);

  const columns = [
    {
      key: 'seleccion',
      header: '',
      render: (t: Ticket) => (
        <input
          type="checkbox"
          checked={seleccionados.has(t.id)}
          onChange={() => alternarSeleccion(t.id)}
          onClick={(e) => e.stopPropagation()}
          className="w-4 h-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500 cursor-pointer"
          aria-label={`Seleccionar ${t.provider_name}`}
        />
      ),
    },
    { key: 'provider_name', header: 'Proveedor', ordenable: true, render: (t: Ticket) => (
      <span>
        <span className="font-medium">{t.provider_name}</span>
        {t.advertencia_duplicado_fiscal && (
          <span className="ml-2 text-xs text-amber-700" role="status" title={t.advertencia_duplicado_fiscal}>
            huella repetida
          </span>
        )}
      </span>
    ) },
    { key: 'provider_tax_id', header: 'RFC Proveedor', render: (t: Ticket) => t.provider_tax_id ? <code className="text-sm">{t.provider_tax_id}</code> : <span className="text-gray-400">-</span> },
    { key: 'total_amount', header: 'Total', ordenable: true, render: (t: Ticket) => <span className="font-medium text-green-700">{dinero(t.total_amount)}</span> },
    { key: 'tax_amount', header: 'IVA', render: (t: Ticket) => <span className="text-gray-600">{dinero(t.tax_amount)}</span> },
    // Pago (3D): el estado y el monto pagado los calcula el servidor; el
    // pendiente que se muestra es solo `total - pagado` para lectura, nunca
    // una regla de cuadre: el servidor rechaza el sobrepago con 409.
    { key: 'payment_status', header: 'Pago', render: (t: Ticket) => {
      const estado = estadoPagoDe(t);
      const pagado = pagadoDe(t);
      const total = Number(t.total_amount || 0);
      const pendiente = Math.max(total - pagado, 0);
      return (
        <span>
          <Badge variant={estado === 'pagado' ? 'success' : estado === 'parcialmente_pagado' ? 'warning' : 'default'}>
            {ETIQUETAS_ESTADO_PAGO[estado]}
          </Badge>
          <span className="block text-xs text-gray-600">
            {dinero(pagado)} pagado
            {estado !== 'pagado' && total > 0 ? ` · ${dinero(pendiente)} pendiente` : ''}
          </span>
        </span>
      );
    } },
    // `fecha()`, no `new Date(...).toLocaleDateString()`. El segundo pinta el
    // dia ANTERIOR en cualquier zona detras de UTC: un gasto del 1 de octubre
    // sale como 30 de septiembre. MEDIDO el 2026-10-12. Ver `utils/format.ts`.
    { key: 'expense_date', header: 'Fecha', ordenable: true, render: (t: Ticket) => fecha(t.expense_date) },
    { key: 'category', header: 'Categoría', ordenable: true, render: (t: Ticket) => t.category ? <Badge>{t.category}</Badge> : <span className="text-red-500 text-xs uppercase">SIN CLASIFICAR</span> },
    { key: 'actions', header: 'Acciones', render: (t: Ticket) => (
      <div className="flex gap-2">
        {puede('conciliar') && (
          <BotonAccion accion="editar" size="sm" onClick={(e) => { e.stopPropagation(); void abrirPago(t); }}>Pagar</BotonAccion>
        )}
        {puede('editar') && (
          <BotonAccion accion="editar" size="sm" onClick={(e) => { e.stopPropagation(); openEditModal(t); }}>Editar</BotonAccion>
        )}
        {puede('borrar') && (
          <BotonAccion accion="eliminar" size="sm" onClick={(e) => { e.stopPropagation(); requestDelete(t); }}>Eliminar</BotonAccion>
        )}
      </div>
    )},
  ];

  // Cuanto dinero esta seleccionado. Con solo el conteo, alguien puede clasificar
  // veinte comprobantes de 50 pesos sin saber que son 1,000. El monto va
  // porque la pregunta "que estoy a punto de cambiar" es de dinero.
  const montoSeleccionado = useMemo(
    () => tickets
      .filter((t) => seleccionados.has(t.id))
      .reduce((a, t) => a + Number(t.total_amount || 0), 0),
    [tickets, seleccionados],
  );

  const sinClasificarCount = tickets.filter((t) => !t.category || t.category.trim() === '').length;

  // Si el ticket ya tenia una cuenta que no aparece en la busqueda actual, se
  // conserva como opcion: dejar el <select> en "Sin clasificar" haria que abrir
  // y cerrar el formulario desclasificara un gasto sin que nadie lo pidiera.
  const opcionesCuenta = [...categorias];
  if (
    formData.tipo_gasto_id
    && !opcionesCuenta.some((c) => c.id === formData.tipo_gasto_id)
  ) {
    opcionesCuenta.unshift({
      id: formData.tipo_gasto_id,
      company_id: formData.company_id,
      clave: '',
      nombre: formData.category || 'Cuenta actual',
      variable: true,
      activo: true,
      gastos: 0,
      productos: 0,
    });
  }

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Tickets / Facturas</h1>
          <p className="text-gray-500">Registra y gestiona tus comprobantes fiscales</p>
        </div>
        {puede('crear') && <div className="flex gap-2">
          <Button
            variant="secondary"
            onClick={() => { setExtractionResult(null); setExtractionWarnings([]); setShowCamera(false); setShowExtractModal(true); }}
            disabled={!selectedCompany || extracting}
          >
            Extraer de PDF/Imagen
          </Button>
          <Button onClick={openCreateModal} disabled={!selectedCompany}>
            Nuevo Ticket
          </Button>
        </div>}
      </div>

      <AvisoSinEmpresa mensaje="Elige una empresa activa en la barra lateral. Sin ella esta pantalla no puede mostrar tickets ni crear comprobantes." />

      {cajasAbiertas.length > 0 && (
        <Card className="mb-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="font-medium text-gray-900">Cajas chicas abiertas</p>
              <p className="mt-1 text-sm text-gray-600">
                {cajasAbiertas.map((caja) => caja.nombre).join(' · ')}
              </p>
              <p className="mt-1 text-xs text-gray-500">
                Un gasto con huella fiscal repetida lleva un aviso en la columna Proveedor; no se bloquea la carga.
              </p>
            </div>
            <Button variant="secondary" onClick={() => irA('cajachica')}>Ver caja chica</Button>
          </div>
        </Card>
      )}

      <Card>
        <div className="flex flex-wrap gap-4 items-end">
          <div className="flex-1 min-w-[200px]">
            <p className="text-sm font-medium text-gray-700 mb-1">Empresa activa</p>
            <p className="text-sm text-gray-900" title={empresaActiva?.name}>
              {empresaActiva
                ? `${empresaActiva.name} (${empresaActiva.tax_id})`
                : 'Sin empresa activa'}
            </p>
          </div>

          {/* El filtro de clasificacion. Es lo que hace que la barra gris del
              tablero sea accionable en vez de decorativa. */}
          <div className="min-w-[240px]">
            <label className="block text-sm font-medium text-gray-700 mb-1">Mostrar</label>
            <div className="flex rounded-lg overflow-hidden border border-gray-300">
              {([
                { k: 'todos', l: 'Todos' },
                { k: 'sinClasificar', l: 'Sin clasificar' },
                { k: 'clasificados', l: 'Clasificados' },
              ] as const).map((o, i) => (
                <button
                  key={o.k}
                  onClick={() => setFiltro(o.k)}
                  // `py-3` en movil: medido 36px, luego 40 con `py-2.5`, y son tres botones de filtro
                  // que se pulsan en serie — el patron de uso mas frecuente de
                  // esta pantalla.
                  className={`px-3 py-3 sm:py-2 text-sm transition-colors ${
                    i > 0 ? 'border-l border-gray-300' : ''
                  } ${
                    filtro === o.k
                      ? 'bg-blue-600 text-white'
                      : 'bg-white text-gray-600 hover:bg-gray-50'
                  }`}
                >
                  {o.l}
                </button>
              ))}
            </div>
          </div>
        </div>
      </Card>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center justify-between">
          <span>{error}</span>
          <Button variant="ghost" size="sm" onClick={() => setError(null)}>×</Button>
        </div>
      )}

      {/* Distinto del error: el ticket SI se guardo. Por eso va en ambar y no en
          rojo, y por eso no se limpia con el error. */}
      {avisoDocumento && (
        <div className="bg-amber-50 border border-amber-200 text-amber-800 px-4 py-3 rounded-lg flex items-center justify-between">
          <span>{avisoDocumento}</span>
          <Button variant="ghost" size="sm" onClick={() => setAvisoDocumento(null)}>×</Button>
        </div>
      )}

      {/* Que va a pasar con la medicion, dicho antes de que pase y no despues. */}
      {avisoEdicionManual && (
        <div className="bg-amber-50 border border-amber-200 text-amber-800 px-4 py-3 rounded-lg flex items-center justify-between">
          <span>{avisoEdicionManual}</span>
          <Button variant="ghost" size="sm" onClick={() => setAvisoEdicionManual(null)}>×</Button>
        </div>
      )}

      {/* El veredicto del gate, apenas se acepta una lectura. Antes de esto se
          creaba un ticket automatico sin que nadie se enterara de si habia
          pasado la verificacion o no. */}
      {ultimoVeredicto && (
        <div className="space-y-2">
          <VeredictoTicket ticket={ultimoVeredicto} />
          <button
            type="button"
            onClick={() => setUltimoVeredicto(null)}
            className="text-sm text-gray-500 hover:text-gray-700 underline"
          >
            Entendido
          </button>
        </div>
      )}

      {/* La barra de lote. Solo aparece con algo seleccionado, porque una barra
          vacia con un desplegable de categorias es ruido en la pantalla de todos
          los dias. */}
      {seleccionados.size > 0 && (
        <div className="sticky top-0 z-20 bg-blue-50 border border-blue-200 rounded-lg px-4 py-3 flex flex-col sm:flex-row sm:items-center gap-3 justify-between">
          <div>
            <p className="text-sm font-medium text-blue-900">
              {seleccionados.size} {seleccionados.size === 1 ? 'ticket seleccionado' : 'tickets seleccionados'}
            </p>
            <p className="text-xs text-blue-700">
              {dinero(montoSeleccionado)} en total
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={categoriaLote}
              onChange={e => setCategoriaLote(e.target.value)}
              className="px-3 py-3 sm:py-2 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 bg-white"
            >
              <option value="">Sin clasificar (quitar categoría)</option>
              {categorias.map(c => (
                <option key={c.id} value={c.id}>{c.nombre}</option>
              ))}
            </select>
            <Button onClick={clasificarSeleccion} disabled={clasificando}>
              {clasificando ? 'Clasificando...' : 'Aplicar a seleccionados'}
            </Button>
            <Button variant="ghost" onClick={() => setSeleccionados(new Set())}>
              Cancelar
            </Button>
          </div>
        </div>
      )}

      {selectedCompany ? (
        <Card>
          {loading ? (
            <Loading message="Cargando tickets..." />
          ) : tickets.length === 0 ? (
            <EmptyState
              message={
                filtro === 'sinClasificar'
                  ? 'No queda nada sin clasificar. Todo el gasto de esta empresa está en una categoría.'
                  : filtro === 'clasificados'
                    ? 'Ninguno de los tickets de esta empresa está clasificado todavía.'
                    : 'No hay tickets. Crea uno manualmente o extrae datos de un PDF.'
              }
              action={
                filtro !== 'todos' ? { label: 'Ver todos', onClick: () => setFiltro('todos') } : undefined
              }
            />
          ) : (
            <>
              <div className="flex items-center justify-between mb-3">
                <label className="flex items-center gap-2 text-sm text-gray-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={seleccionados.size > 0 && seleccionados.size === tickets.length}
                    onChange={alternarTodos}
                    className="w-4 h-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500 cursor-pointer"
                  />
                  Seleccionar todos ({tickets.length})
                </label>
                {filtro === 'sinClasificar' && sinClasificarCount > 0 && (
                  <span className="text-xs text-amber-600">
                    {sinClasificarCount} sin categoría
                  </span>
                )}
              </div>
              <Table
                columns={columns}
                data={tickets}
                keyField="id"
                orden={orden}
                onOrden={cambiarOrden}
              />
              <Paginacion
                pagina={pagina}
                total={totalTickets}
                onCambiar={setPagina}
                etiqueta="tickets"
              />
            </>
          )}
        </Card>
      ) : (
        <Card>
          <EmptyState 
            message="Selecciona una empresa para ver y gestionar sus tickets"
            icon={<svg className="w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" /></svg>}
          />
        </Card>
      )}

      {/* Modal Crear/Editar Ticket
       *
       * EL COMPROBANTE VA AL LADO, NO COMO ENLACE
       * ---------------------------------------------
       * Antes este modal decia "Comprobante adjunto" y ponia un enlace que
       * abria el archivo en otra pestana. Es la peor de las dos formas: para
       * corregir un importe hay que cambiar de ventana, y la memoria de una
       * persona no aguanta 40 de esos viajes por lote.
       *
       * `ReviewQueue.tsx` ya lo hace bien con `ComprobanteAlLado`, y se REUSA
       * ese componente en vez de escribir uno aqui: el `Blob` autenticado, el
       * `<img>` en vez de `<object>` para PDF, el fallback y el limite de altura
       * son cosas que ya estan probadas, y duplicarlas es como se rompe.
       *
       * EL ANCHO SE ABRE SOLO CUANDO HAY PAPEL. Un modal de "Nuevo Ticket" —no
       * hay comprobante que ver porque todavia no existe— se queda en
       * `max-w-2xl`. Ensanchar siempre dejaria una columna vacia al lado de un
       * formulario normal, que es peor que un modal estrecho.
       *
       * Y el papel va a la IZQUIERDA, que es lo que ya hace `ReviewQueue` y lo
       * que dice el docstring de `ComprobanteAlLado`. Ver la nota de disposicion
       * dentro del formulario: la razon de que sea ahi y no a la derecha es que
       * las dos pantallas que revisan un importe tienen que enseñar lo mismo en
       * el mismo orden.
       */}
      <Modal
        isOpen={showModal}
        onClose={() => { setShowModal(false); resetForm(); }}
        title={editingTicket ? 'Editar Ticket' : 'Nuevo Ticket'}
        className={conPapel ? 'max-w-5xl' : ''}
      >
        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          {/* LA MISMA DISPOSICION QUE `ReviewQueue.tsx`, y esa es la razon de que
              * sea esta y no la que yo primero escribi.
              *
              * El componente `ComprobanteAlLado` dice en su docstring que "en
              * escritorio son dos columnas: el papel a la izquierda, los campos a
              * la derecha", y `ReviewQueue` lo cumple: el papel es `lg:order-1`.
              * Ponerlo a la derecha en este modal hacia que la MISMA tarea —leer
              * un importe contra el papel— tuviera dos disposiciones distintas en
              * dos pantallas, y aprender una sola vez es justo lo que hace rapido
              * un lote de 40.
              *
              * En movil el papel va SEGUNDO, que es lo que hace `ReviewQueue`
              * tambien: en un celu no caben dos columnas y el orden Util es
              * tocar el campo que ya esta en pantalla.
              */}
          <div className={conPapel ? 'grid grid-cols-1 lg:grid-cols-[400px_minmax(0,1fr)] gap-5' : ''}>
          {/* El comprobante, al lado de los campos que se corrigen.
              *
              * `ComprobanteAlLado` acota su propia altura con scroll interno y
              * amplia la imagen dentro del modal, asi que una foto de ticket
              * —que es alta— no estira el modal ni abre el original sin
              * convertir en una pestana. El modal tambien tiene
              * `max-h-[90vh] overflow-y-auto`, y los dos scrolls estan donde
              * toca, en el papel y en el formulario.
              *
              * Antes habia aqui un boton que abria el original "en grande": en
              * un HEIC el original es `application/octet-stream` y se
              * descargaba. El propio componente amplia ahora la vista previa
              * JPEG sobre el `Blob` que ya trae token, sin pedir el papel dos
              * veces ni abrir una pestana sin `Authorization`.
              *
              * `lg:sticky lg:self-start` es lo que hace que el papel NO se vaya
              * mientras se hace scroll en los campos: sin esto, corregir el ultimo
              * campo de la lista obliga a volver arriba a ver el papel, que es
              * el viaje que esta disposicion existe para evitar.
              */}
          {conPapel && editingTicket && (
            <div className="order-2 lg:order-1 lg:sticky lg:top-0 lg:self-start lg:border-r lg:border-gray-200 lg:pr-5">
              <ComprobanteAlLado ticket={editingTicket} />
            </div>
          )}
          <div className={conPapel ? 'order-1 lg:order-2' : ''}>
          {/* El veredicto de como se leyo este ticket. Solo al editar uno que ya
              existe: al crear, todavia no hay nada que veredicto. */}
          {editingTicket && <VeredictoTicket ticket={editingTicket} />}
          <div className="grid grid-cols-2 gap-4">
            <Input
              label="Empresa" disabled
              value={companies.find(c => c.id === formData.company_id)?.name || formData.company_id}
              error={formErrors.company_id}
            />
            <Input
              label="Fecha" type="date" value={formData.expense_date}
              onChange={e => setFormData({...formData, expense_date: e.target.value})}
              error={formErrors.expense_date} required
            />
          </div>
          <Input
            label="Proveedor" value={formData.provider_name}
            onChange={e => setFormData({...formData, provider_name: e.target.value})}
            error={formErrors.provider_name} required maxLength={150}
          />
          <Input
            label="RFC Proveedor" value={formData.provider_tax_id || ''}
            onChange={e => setFormData({...formData, provider_tax_id: e.target.value.toUpperCase()})}
            error={formErrors.provider_tax_id} placeholder="Opcional. Ej: WAL910101XXX" maxLength={13}
          />
          <div className="grid grid-cols-3 gap-4">
            <Input
              label="Total" type="number" step="0.01" min="0.01" value={formData.total_amount}
              onChange={e => setFormData({...formData, total_amount: e.target.value})}
              error={formErrors.total_amount} required
            />
            <Input
              label="IVA" type="number" step="0.01" min="0" value={formData.tax_amount || ''}
              onChange={e => setFormData({...formData, tax_amount: e.target.value})}
              error={formErrors.tax_amount}
            />
            <div className="flex flex-col gap-1">
              <label className="text-sm font-medium text-gray-700" htmlFor="ticket-tipo-gasto">
                Categoría
              </label>
              <input
                id="ticket-busca-categoria"
                type="search"
                value={buscaCategoria}
                onChange={e => setBuscaCategoria(e.target.value)}
                placeholder="Buscar cuenta en el catálogo"
                className="px-3 py-2 text-sm border border-gray-300 rounded-lg"
              />
              <select
                id="ticket-tipo-gasto"
                value={formData.tipo_gasto_id || ''}
                onChange={e => {
                  const id = e.target.value || null;
                  const cuenta = opcionesCuenta.find(c => c.id === id);
                  setFormData({
                    ...formData,
                    tipo_gasto_id: id,
                    category: cuenta?.nombre ?? '',
                  });
                }}
                className="px-3 py-2 text-sm border border-gray-300 rounded-lg bg-white"
              >
                <option value="">Sin clasificar</option>
                {opcionesCuenta.map(c => (
                  <option key={c.id} value={c.id}>{c.nombre}</option>
                ))}
              </select>
            </div>
          </div>
          </div>
          </div>
          <div className="flex justify-end gap-3 pt-4 border-t">
            <Button variant="secondary" type="button" onClick={() => { setShowModal(false); resetForm(); }}>Cancelar</Button>
            <Button type="submit" disabled={submitting}>{submitting ? 'Guardando...' : (editingTicket ? 'Actualizar' : 'Crear')}</Button>
          </div>
        </form>
      </Modal>

      {/* Modal Extracción PDF */}
      <Modal isOpen={showExtractModal} onClose={() => { setShowExtractModal(false); setExtractionResult(null); setExtractionWarnings([]); setShowCamera(false); }} title="Extraer datos de PDF/Imagen" className="max-w-xl">
        <div className="space-y-4">
          {!extractionResult && !showCamera ? (
            <>
              <div className="flex gap-4 mb-4">
                <Button variant="secondary" className="flex-1" onClick={() => setShowCamera(true)}>
                  📷 Capturar con Cámara
                </Button>
                <Button variant="ghost" className="flex-1" onClick={() => document.getElementById('ticket-file-input')?.click()}>
                  📁 Subir Archivo
                </Button>
              </div>
              <FileUpload 
                inputId="ticket-file-input"
                accept=".pdf,.png,.jpg,.jpeg,.heic,.heif,.tif,.tiff"
                onChange={files => {
                  const file = files[0];
                  if (!file) return;
                  // El `file_type` ya no decide nada: el backend deduce el
                  // formato de los bytes (`app/core/archivo_real.py`). Se sigue
                  // mandando por compatibilidad con la API, asi que se manda la
                  // extension del archivo y no una heuristica al vuelo.
                  //
                  // La heuristica anterior era `file.type.startsWith('image/') ||
                  // /\.(png|jpe?g)$/i`, y ese regex no cubria ni `.heic` ni
                  // `.tiff`: un TIFF que el selector de ARRIBA ya aceptaba
                  // salia etiquetado como `pdf`. Inofensivo con el backend de
                  // hoy, y exactamente el residuo del bug que cerro el commit
                  // del sniffing. Si alguien "limpia" el backend y vuelve a
                  // usar lo declarado, el front reintroduce el problema sin que
                  // nada lo delate.
                  const ext = file.name.split('.').pop()?.toLowerCase() ?? '';
                  const esImagen = file.type.startsWith('image/')
                    || ['heic', 'heif', 'tif', 'tiff', 'png', 'jpg', 'jpeg'].includes(ext);
                  handleExtract(file, esImagen ? 'image' : 'pdf');
                }}
                label="Arrastrar PDF o imagen de factura"
              />
              <p className="text-sm text-gray-500 text-center">
                PDF, PNG, JPG, HEIC y TIFF (máx 10MB)
              </p>
            </>
          ) : showCamera ? (
            <CameraCapture 
              onCapture={(file: File) => handleCameraCapture(file)}
              onCancel={() => setShowCamera(false)}
            />
          ) : (
            <div className="space-y-4">
              {extractionResult && (
                <>
                  {extractionWarnings.length > 0 && (
                    <div className="bg-amber-50 border border-amber-200 text-amber-800 px-4 py-3 rounded-lg">
                      <p className="font-medium text-sm mb-1">Revisa antes de crear:</p>
                      <ul className="list-disc list-inside text-sm space-y-0.5">
                        {extractionWarnings.map(w => <li key={w}>{w}</li>)}
                      </ul>
                    </div>
                  )}
                  <div className="bg-gray-50 p-4 rounded-lg">
                    <h4 className="font-medium mb-2">Datos extraídos:</h4>
                    <div className="grid grid-cols-2 gap-2 text-sm">
                      <div>
                        <span className="text-gray-500">Proveedor:</span>{' '}
                        <span className={extractionResult.provider_name === UNKNOWN_PROVIDER ? 'text-amber-700 font-medium' : 'font-medium'}>
                          {extractionResult.provider_name}
                        </span>
                      </div>
                      <div><span className="text-gray-500">RFC:</span> <span>{extractionResult.provider_tax_id || '-'}</span></div>
                      <div><span className="text-gray-500">Total:</span> <span className="font-medium text-green-700">${Number(extractionResult.total_amount).toLocaleString('es-MX')}</span></div>
                      <div><span className="text-gray-500">IVA:</span> <span>${Number(extractionResult.tax_amount).toLocaleString('es-MX')}</span></div>
                      <div><span className="text-gray-500">Fecha:</span> <span>{extractionResult.expense_date}</span></div>
                      <div><span className="text-gray-500">Categoría:</span> <span>{extractionResult.category || '-'}</span></div>
                    </div>
                  </div>
                  {/* Las dos vias. La separacion no es estetica: guardar por
                      `extract-and-create` hace que el ticket pase por el gate y
                      entre al muestreo, y guardar por el formulario lo deja como
                      captura manual. Elegir sin entender la diferencia seria elegir
                      al azar, asi que se explica antes de elegir. */}
                  <div className="bg-blue-50 border border-blue-200 text-blue-900 px-4 py-3 rounded-lg text-sm">
                    <p className="font-medium mb-1">¿Los datos están correctos?</p>
                    <p>
                      Si sí, se guardan con la verificación de la IA activada: el sistema
                      comprueba que la aritmética del comprobante cuadre y, si la lectura
                      es segura, la aprueba sin que nadie la revise (y entra al muestreo
                      para poder medirla). Si corriges algo, se guarda como captura manual.
                    </p>
                  </div>
                  <div className="flex gap-3 justify-end">
                    <Button variant="ghost" onClick={() => { setExtractionResult(null); setExtractionWarnings([]); }}>Nueva extracción</Button>
                    <BotonAccion accion="corregir" onClick={editarAntesDeGuardar}>
                      Revisar y corregir
                    </BotonAccion>
                    <Button onClick={aceptarLecturaDeIA} disabled={submitting || !pendingFile}>
                      {submitting ? 'Verificando...' : 'Aceptar y verificar con IA'}
                    </Button>
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      </Modal>

      {/* Pago del ticket (3D). Aplicar y revertir pasan por el servidor, que
          recalcula `paid_amount` y `payment_status` y rechaza el sobrepago.
          La lista de asignaciones es la del servidor (`porTicket`), no un
          cálculo local. */}
      <Modal
        isOpen={pagoTicket !== null}
        onClose={() => { setPagoTicket(null); setPagoError(null); setRevertirId(null); }}
        title={pagoTicket ? `Pago · ${pagoTicket.provider_name} · ${dinero(pagoTicket.total_amount)}` : 'Pago del ticket'}
      >
        {pagoTicket && (
          <div className="space-y-4">
            {pagoError && (
              <div className="bg-red-50 border border-red-200 text-red-800 px-4 py-3 rounded-lg text-sm" role="alert">
                {pagoError}
              </div>
            )}
            <div className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
              <p>
                Estado:{' '}
                <Badge variant={estadoPagoDe(pagoTicket) === 'pagado' ? 'success' : estadoPagoDe(pagoTicket) === 'parcialmente_pagado' ? 'warning' : 'default'}>
                  {ETIQUETAS_ESTADO_PAGO[estadoPagoDe(pagoTicket)]}
                </Badge>
                {' '}· Pagado: <strong>{dinero(pagadoDe(pagoTicket))}</strong>
                {' '}· Total: <strong>{dinero(pagoTicket.total_amount)}</strong>
                {pagoTicket.last_payment_at ? ` · Último pago: ${fecha(pagoTicket.last_payment_at)}` : ''}
              </p>
            </div>

            {pagoCargando && pagoAsignaciones.length === 0 ? (
              <Loading />
            ) : (
              <>
                {pagoAsignaciones.length > 0 && (
                  <div>
                    <p className="text-sm font-medium text-gray-700 mb-2">Asignaciones</p>
                    <div className="divide-y divide-gray-100 rounded-lg border border-gray-200">
                      {pagoAsignaciones.map((a) => (
                        <div key={a.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                          <div className="min-w-0 text-gray-700">
                            <span className="font-medium">{dinero(a.allocated_amount)}</span>
                            {' '}· {fecha(a.allocation_date)}
                            {a.payment_source_nombre ? ` · ${a.payment_source_nombre}` : ''}
                            {a.status === 'revertido' ? ' · revertida' : ''}
                            {a.notes ? <span className="block text-xs text-gray-500">{a.notes}</span> : null}
                          </div>
                          {a.status === 'aplicado' && puede('conciliar') && (
                            revertirId === a.id ? (
                              <div className="flex shrink-0 items-center gap-2">
                                <Input
                                  value={motivoRevertir}
                                  onChange={e => setMotivoRevertir(e.target.value)}
                                  placeholder="Motivo (opcional)"
                                />
                                <BotonAccion accion="eliminar" size="sm" disabled={pagoCargando} onClick={() => void handleRevertirPago(a.id)}>
                                  Confirmar
                                </BotonAccion>
                                <Button variant="secondary" size="sm" onClick={() => { setRevertirId(null); setMotivoRevertir(''); }}>
                                  Cancelar
                                </Button>
                              </div>
                            ) : (
                              <BotonAccion accion="eliminar" size="sm" onClick={() => { setRevertirId(a.id); setMotivoRevertir(''); }}>
                                Revertir
                              </BotonAccion>
                            )
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {puede('conciliar') && estadoPagoDe(pagoTicket) !== 'pagado' && (
                  <form onSubmit={handleAplicarPago} className="space-y-4">
                    <p className="text-sm font-medium text-gray-700">Registrar pago</p>
                    {pagoFuentes.length === 0 ? (
                      <p className="text-sm text-amber-800">
                        No hay fuentes de pago activas en esta empresa. Regístrelas en
                        Banco → Fuentes de pago antes de registrar un pago.
                      </p>
                    ) : (
                      <>
                        <Select
                          label="Fuente de pago"
                          value={pagoForm.payment_source_id}
                          onChange={e => setPagoForm({ ...pagoForm, payment_source_id: e.target.value })}
                          options={[
                            { value: '', label: 'Seleccione una fuente' },
                            ...pagoFuentes.map((f) => ({ value: f.id, label: `${f.nombre} · ${f.moneda}` })),
                          ]}
                          required
                        />
                        <div className="grid grid-cols-2 gap-4">
                          <Input
                            label="Monto"
                            type="number"
                            step="0.01"
                            min="0.01"
                            value={pagoForm.allocated_amount}
                            onChange={e => setPagoForm({ ...pagoForm, allocated_amount: e.target.value })}
                            required
                            placeholder="0.00"
                          />
                          <Input
                            label="Fecha"
                            type="date"
                            value={pagoForm.allocation_date}
                            onChange={e => setPagoForm({ ...pagoForm, allocation_date: e.target.value })}
                            required
                          />
                        </div>
                        <Input
                          label="ID del movimiento bancario (opcional)"
                          value={pagoForm.bank_transaction_id}
                          onChange={e => setPagoForm({ ...pagoForm, bank_transaction_id: e.target.value })}
                          placeholder="UUID del movimiento, si el pago cruza con el banco"
                        />
                        <Input
                          label="Notas (opcional)"
                          value={pagoForm.notes}
                          onChange={e => setPagoForm({ ...pagoForm, notes: e.target.value })}
                        />
                        <div className="flex justify-end gap-3 pt-4 border-t">
                          <Button variant="secondary" type="button" onClick={() => setPagoTicket(null)}>Cerrar</Button>
                          <Button type="submit" disabled={pagoCargando || !pagoForm.payment_source_id}>
                            {pagoCargando ? 'Guardando...' : 'Aplicar pago'}
                          </Button>
                        </div>
                      </>
                    )}
                  </form>
                )}
                {estadoPagoDe(pagoTicket) === 'pagado' && (
                  <p className="text-sm text-gray-600">Este ticket ya está pagado en su totalidad.</p>
                )}
              </>
            )}
          </div>
        )}
      </Modal>

      {/* Modal Confirmar Eliminación */}
      <Modal isOpen={!!deleteTarget} onClose={() => !deleting && setDeleteTarget(null)} title="Eliminar ticket">
        <div className="space-y-4">
          <p className="text-gray-700">
            ¿Eliminar el ticket de <span className="font-medium">{deleteTarget?.provider_name}</span>
            {deleteTarget?.total_amount && (
              <> por <span className="font-medium text-green-700">${Number(deleteTarget.total_amount).toLocaleString('es-MX', { minimumFractionDigits: 2 })}</span></>
            )}?
          </p>
          <p className="text-sm text-gray-500">Esta acción no se puede deshacer.</p>
          <div className="flex justify-end gap-3 pt-4 border-t">
            <Button variant="secondary" onClick={() => setDeleteTarget(null)} disabled={deleting}>Cancelar</Button>
            <BotonAccion accion="eliminar" onClick={handleDelete} disabled={deleting}>
              {deleting ? 'Eliminando...' : 'Eliminar'}
            </BotonAccion>
          </div>
        </div>
      </Modal>
    </div>
  );
}