/** La columna Acciones de Categorías, medida en el HTML y no en el retorno.
 *
 *  POR QUÉ EXISTE
 *  --------------
 *  "Editar" y "Dar de baja" estaban con `variant="ghost"`: `bg-transparent` y
 *  texto gris. En una columna de acciones eso deja dos palabras sueltas al lado
 *  de una fila, indistinguibles de un dato de la tabla y sin decir cuál de las
 *  dos cambia la fila y cuál la retira.
 *
 *  `tsc` pasa con `className=""` y con un `<span>` en vez de un `<button>`, así
 *  que la comprobación mira **las etiquetas renderizadas**: que sean `<button>`
 *  de verdad y que lleven el color de su variante (`bg-amber-500` para editar,
 *  `bg-red-600` para la baja). Revertir cualquiera de las dos a `ghost` mata
 *  este verificador.
 */
import { renderToStaticMarkup } from 'react-dom/server';

import { EmpresaContext, type EmpresaContextValue } from '../src/contextos/EmpresaContexto';
import { Categorias } from '../src/pages/Categorias';
import type { TipoGasto } from '../src/services/tiposGasto';

let fallos = 0;
function comprobar(nombre: string, condicion: boolean, detalle = ''): void {
  if (condicion) {
    console.log(`    ok   ${nombre}`);
  } else {
    fallos += 1;
    console.error(`    FAIL ${nombre}${detalle ? `: ${detalle}` : ''}`);
  }
}

const EMPRESA = '33333333-3333-4333-8333-333333333333';

/** Una cuenta con movimientos (no se puede dar de baja) y una vacía (sí). */
const categorias: TipoGasto[] = [
  {
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    company_id: EMPRESA,
    clave: 'PAPELERIA',
    nombre: 'Papelería y oficina',
    variable: true,
    activo: true,
    gastos: 4,
    productos: 0,
  },
  {
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    company_id: EMPRESA,
    clave: 'RENTA',
    nombre: 'Renta del local',
    variable: false,
    activo: true,
    gastos: 0,
    productos: 0,
  },
];

function contexto(permisos: string[], rol: string): EmpresaContextValue {
  return {
    empresas: [],
    empresaActiva: {
      company_id: EMPRESA,
      name: 'Comercial Ejemplo',
      tax_id: 'EJE010101AAA',
      estado: 'activo',
      motivo_baja: null,
      rol,
      permisos,
    },
    rol,
    permisos,
    cargando: false,
    necesitaEleccion: false,
    error: null,
    elegirEmpresa: () => undefined,
  };
}

function montar(permisos: string[], rol: string): string {
  return renderToStaticMarkup(
    <EmpresaContext.Provider value={contexto(permisos, rol)}>
      <Categorias itemsIniciales={categorias} totalInicial={25} />
    </EmpresaContext.Provider>,
  );
}

/** El botón cuyo texto es exactamente `texto`, con su etiqueta de apertura. */
function boton(html: string, texto: string): string | null {
  const re = new RegExp(`<button[^>]*>\\s*${texto}\\s*</button>`);
  return html.match(re)?.[0] ?? null;
}

console.log('Columna Acciones de Categorías: botones con color, no texto suelto.');

const admin = montar(['leer', 'crear', 'editar', 'borrar', 'administrar'], 'admin');

comprobar('la tabla pinta las cuentas de la empresa',
  admin.includes('PAPELERIA') && admin.includes('Renta del local'));

const editar = boton(admin, 'Editar');
const baja = boton(admin, 'Dar de baja');

comprobar('"Editar" es un <button> real, no un enlace ni texto',
  editar !== null && editar.startsWith('<button'));
comprobar('"Editar" lleva el color de su variante (ámbar), no `ghost`',
  editar !== null && editar.includes('bg-amber-500') && !editar.includes('bg-transparent'),
  editar ?? 'no se encontró el botón');

comprobar('"Dar de baja" es un <button> real, no un enlace ni texto',
  baja !== null && baja.startsWith('<button'));
comprobar('"Dar de baja" lleva el rojo destructivo, no `ghost`',
  baja !== null && baja.includes('bg-red-600') && !baja.includes('bg-transparent'),
  baja ?? 'no se encontró el botón');

// La baja solo se ofrece sobre una cuenta que el cierre no está usando: con
// movimientos, retirarla dejaría gastos apuntando a una cuenta cerrada.
comprobar('la baja solo se ofrece en la cuenta sin gastos ni productos',
  (admin.match(/>\s*Dar de baja\s*</g) ?? []).length === 1);

comprobar('la paginación sale del total del servidor, no de las filas visibles',
  admin.includes('Página 1 de 3') && admin.includes('25 categorías'));

const viewer = montar(['leer'], 'viewer');
comprobar('un rol de solo lectura no ve botones de escritura',
  boton(viewer, 'Editar') === null
    && boton(viewer, 'Dar de baja') === null
    && !viewer.includes('Nueva categoría'));
comprobar('pero sí ve los datos de la tabla',
  viewer.includes('PAPELERIA') && viewer.includes('Renta del local'));

if (fallos) {
  console.error(`\n${fallos} comprobacion(es) fallida(s).`);
  process.exitCode = 1;
} else {
  console.log('\nTodas las comprobaciones de Categorías pasaron.');
}
