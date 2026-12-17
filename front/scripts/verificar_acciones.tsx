/** Un color por clase de accion, en TODO el front.
 *
 *  Hay dos mitades, y las dos hacen falta:
 *
 *  1. SE MIRA EL HTML RENDERIZADO del mapa de acciones. Si alguien cambia
 *     `anular` de rojo a gris, o se agrega una accion sin color, esto falla.
 *     Comprobar solo que el archivo "tiene" `bg-red-600` no dice a cual accion
 *     pertenece: es el error de mirar el fuente y no lo que sale en pantalla.
 *
 *  2. SE MIRA EL FUENTE de las pantallas buscando botones que ESQUIVAN el mapa:
 *     un `<Button>Editar</Button>` con su variante escrita a mano. Eso es lo que
 *     produjo el mismo "Anular" gris en la fila y rojo en el modal. Un
 *     componente nuevo que no use `BotonAccion` para estas acciones muere aqui.
 *
 *  Las acciones se miden por su etiqueta visible (`Editar`, `Eliminar`,
 *  `Dar de baja`, `Anular`, `Activar`, `Corregir`, `Descartar`) porque es lo que
 *  lee la persona; una etiqueta dinamica (`{activo ? 'Dar de baja' : ...}`) no se
 *  puede resolver sin ejecutar la pantalla y se cubre en la mitad 1.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';

import { BotonAccion, VARIANTE_DE_ACCION, type AccionDeBoton } from '../src/components/BotonAccion';

let fallos = 0;
function comprobar(nombre: string, condicion: boolean, detalle = ''): void {
  if (condicion) {
    console.log(`    ok   ${nombre}`);
  } else {
    fallos += 1;
    console.error(`    FAIL ${nombre}${detalle ? `: ${detalle}` : ''}`);
  }
}

/** Color que la paleta de `ui.tsx` asigna a cada variante. */
const CLASE_DE_VARIANTE: Record<string, string> = {
  primary: 'bg-blue-600',
  secondary: 'bg-gray-200',
  danger: 'bg-red-600',
  ghost: 'bg-transparent',
  edit: 'bg-amber-500',
  success: 'bg-emerald-600',
};

const ACCIONES = Object.keys(VARIANTE_DE_ACCION) as AccionDeBoton[];

console.log('Botones de accion: un color por clase, en todo el front.');

// --- 1. El mapa, medido en el HTML -----------------------------------------
const html = renderToStaticMarkup(
  <div>
    {ACCIONES.map((accion) => (
      <BotonAccion key={accion} accion={accion}>{accion}</BotonAccion>
    ))}
  </div>,
);

for (const accion of ACCIONES) {
  const variante = VARIANTE_DE_ACCION[accion];
  const esperada = CLASE_DE_VARIANTE[variante];
  const re = new RegExp(`<button[^>]*class="[^"]*${esperada}[^"]*"[^>]*>\\s*${accion}\\s*</button>`);
  comprobar(`"${accion}" sale con ${variante} (${esperada})`, re.test(html));
}

/** Las dos acciones de la misma clase comparten color: es la regla, no un caso. */
comprobar('editar y corregir son el mismo color',
  VARIANTE_DE_ACCION.editar === VARIANTE_DE_ACCION.corregir);
comprobar('eliminar, dar de baja, anular y descartar son el mismo rojo',
  new Set([
    VARIANTE_DE_ACCION.eliminar,
    VARIANTE_DE_ACCION['dar-de-baja'],
    VARIANTE_DE_ACCION.anular,
    VARIANTE_DE_ACCION.descartar,
  ]).size === 1);
comprobar('editar NO usa el rojo de las bajas',
  VARIANTE_DE_ACCION.editar !== VARIANTE_DE_ACCION.eliminar);

// --- 2. Ninguna pantalla elige el color a mano ------------------------------
const RAIZ = resolve(process.cwd(), 'src');

function archivos(dir: string, acumulado: string[] = []): string[] {
  for (const entrada of readdirSync(dir)) {
    const ruta = join(dir, entrada);
    if (statSync(ruta).isDirectory()) archivos(ruta, acumulado);
    else if (/\.tsx?$/.test(entrada)) acumulado.push(ruta);
  }
  return acumulado;
}

/** Etiquetas que identifican una accion y que por tanto NO se pintan a mano. */
const ETIQUETAS = ['Editar', 'Corregir', 'Eliminar', 'Dar de baja', 'Anular', 'Activar', 'Descartar'];

const esquivados: string[] = [];
const sobreescritos: string[] = [];

for (const ruta of archivos(RAIZ)) {
  if (ruta.endsWith(join('components', 'BotonAccion.tsx'))) continue;
  const fuente = readFileSync(ruta, 'utf8');
  const corto = ruta.slice(RAIZ.length + 1);

  for (const etiqueta of ETIQUETAS) {
    const re = new RegExp(`>\\s*${etiqueta}\\s*<`, 'g');
    let m: RegExpExecArray | null;
    while ((m = re.exec(fuente)) !== null) {
      const antes = fuente.slice(0, m.index);
      const iBoton = antes.lastIndexOf('<Button');
      const iAccion = antes.lastIndexOf('<BotonAccion');
      // La etiqueta pertenece al ultimo componente abierto: si ese es `<Button`
      // y no `<BotonAccion`, la pantalla esta eligiendo el color por su cuenta.
      if (iBoton > iAccion) {
        const linea = antes.split('\n').length;
        esquivados.push(`${corto}:${linea} "${etiqueta}" con <Button>`);
      }
    }
  }

  // Un `className` con color pisa la variante, y como las dos clases tienen la
  // misma especificidad gana la que salga despues en el CSS, no la del atributo:
  // no se puede saber de antemano cual se aplica.
  const reOverride = /<BotonAccion[^>]*className="[^"]*(?:bg-|text-white)/g;
  let o: RegExpExecArray | null;
  while ((o = reOverride.exec(fuente)) !== null) {
    sobreescritos.push(`${corto}:${fuente.slice(0, o.index).split('\n').length}`);
  }
}

comprobar('ninguna pantalla pinta estas acciones con <Button> a mano',
  esquivados.length === 0, esquivados.join(' · '));
comprobar('ningun BotonAccion lleva className que pise su color',
  sobreescritos.length === 0, sobreescritos.join(' · '));

// Las pantallas que tienen estas acciones usan el mapa de verdad (no basta con
// que no lo esquiven: podrian haber borrado la accion entera).
for (const [pagina, accion] of [
  ['pages/Categorias.tsx', 'accion="editar"'],
  ['pages/Tickets.tsx', 'accion="eliminar"'],
  ['pages/Companies.tsx', 'accion="anular"'],
  ['pages/Mantenimiento.tsx', "accion={m.activo ? 'dar-de-baja' : 'reactivar'}"],
  ['pages/ReviewQueue.tsx', 'accion="descartar"'],
  // La fila de un banco o de una cuenta se edita y se da de baja desde el mismo
  // sitio, y ese es el color que el operador usa para reconocer la accion.
  ['pages/BankTransactions.tsx', 'accion="editar"'],
  ['pages/BankTransactions.tsx', 'accion="dar-de-baja"'],
] as const) {
  comprobar(`${pagina} usa BotonAccion (${accion})`,
    readFileSync(join(RAIZ, pagina), 'utf8').includes(accion));
}

if (fallos) {
  console.error(`\n${fallos} comprobacion(es) fallida(s).`);
  process.exitCode = 1;
} else {
  console.log('\nTodas las comprobaciones de acciones pasaron.');
}
