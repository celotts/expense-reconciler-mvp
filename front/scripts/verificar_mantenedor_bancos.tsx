/**
 * El alta de cuentas no puede responder 422 sin decir por que.
 *
 * MEDIDO: el `<select>` de banco no tenia opcion vacia. El estado arrancaba en
 * `''`, el navegador mostraba el primer banco como elegido y el formulario se
 * enviaba con `banco_id=''`: FastAPI respondia 422 (`uuid_parsing`) y el
 * `catch` pintaba el error en el banner de la pagina, detras del overlay
 * `z-50` del modal. Resultado: "aqui nada".
 *
 * Este script monta el FORMULARIO real (no una copia) y mira el HTML, porque
 * `tsc` pasa con un `undefined` en pantalla. Comprueba las cuatro causas del
 * 422 y que el mensaje sale DENTRO del modal.
 */
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {
  FormularioCuenta, AvisoErrorDelModal, validarCuenta,
} from '../src/pages/BankTransactions';
import type { Banco, CuentaCreate } from '../src/types/api';

const fallos: string[] = [];

function comprobar(nombre: string, condicion: boolean, detalle = '') {
  if (condicion) {
    console.log(`    ok  ${nombre}`);
  } else {
    console.log(`    ??  ${nombre}${detalle ? `  (${detalle})` : ''}`);
    fallos.push(nombre);
  }
}

const BANCOS: Banco[] = [
  {
    id: '11111111-1111-4111-8111-111111111111',
    nombre: 'Banco Prueba',
    alias: 'BANCO, Banco Prueba',
    activo: true,
    created_at: '2026-11-01T10:00:00Z',
  },
  {
    id: '22222222-2222-4222-8222-222222222222',
    nombre: 'Banco Inactivo',
    alias: '',
    activo: false,
    created_at: '2026-11-01T10:00:00Z',
  },
];

const VACIA: CuentaCreate = {
  banco_id: '', alias: '', numero_cuenta: '', clabe: '',
};

function pintar(cuentaForm: CuentaCreate, error: string | null, submitting = false): string {
  return renderToStaticMarkup(
    React.createElement(FormularioCuenta, {
      bancos: BANCOS,
      cuentaForm,
      onChange: () => undefined,
      error,
      submitting,
      onSubmit: (e: React.FormEvent) => e.preventDefault(),
      onCancel: () => undefined,
    }),
  );
}

console.log('El alta de cuentas dice por que no se puede registrar:');

const html = pintar(VACIA, null);
comprobar('el formulario monta', html.includes('Registrar cuenta') || html.includes('Número de cuenta'));
comprobar('hay una opcion vacia para el banco', html.includes('value=""'));
comprobar('la opcion vacia nombra la accion', html.includes('Seleccione un banco'));
comprobar(
  'la opcion vacia va ANTES del primer banco',
  html.indexOf('Seleccione un banco') < html.indexOf('Banco Prueba'),
  'si va despues, el navegador muestra el primer banco aunque el estado siga vacio',
);
// Buscar `required` en todo el HTML no prueba nada: los Input de alias y
// numero tambien lo llevan. Se mira SOLO el fragmento del select.
const inicioSelect = html.indexOf('<select');
const htmlSelect = html.slice(inicioSelect, html.indexOf('</select>', inicioSelect));
comprobar('el selector sigue siendo required', htmlSelect.includes('required=""'));
comprobar('un banco inactivo no se ofrece', !html.includes('Banco Inactivo'));
comprobar('sin error no se pinta una alerta', !html.includes('role="alert"'));

const conError = pintar(VACIA, 'Seleccione un banco antes de registrar la cuenta.');
comprobar('el error se pinta DENTRO del formulario', conError.includes('role="alert"'));
comprobar('el mensaje dice que banco falta', conError.includes('Seleccione un banco antes de registrar la cuenta.'));
comprobar(
  'la alerta va antes del primer campo',
  conError.indexOf('role="alert"') < conError.indexOf('Seleccione un banco</option>'),
  'si el error queda fuera del modal, el overlay z-50 lo tapa',
);

const ocupado = pintar(VACIA, null, true);
comprobar('mientras guarda, el boton se deshabilita', ocupado.includes('Guardando...') && ocupado.includes('disabled=""'));

// Las cuatro causas del 422, en el mismo orden en que el schema las revisa.
const base: CuentaCreate = {
  banco_id: '11111111-1111-4111-8111-111111111111',
  alias: 'Cuenta principal',
  numero_cuenta: '1234567890',
  clabe: '',
};
comprobar('un cuerpo valido no produce motivo', validarCuenta(base) === null);
comprobar('banco vacio se dice antes de enviar', validarCuenta({ ...base, banco_id: '' })?.includes('Seleccione un banco') ?? false);
comprobar('alias vacio se dice antes de enviar', validarCuenta({ ...base, alias: '  ' })?.includes('alias') ?? false);
comprobar('numero corto se dice antes de enviar', validarCuenta({ ...base, numero_cuenta: '12' })?.includes('4 caracteres') ?? false);
comprobar('clabe larga se dice antes de enviar', validarCuenta({ ...base, clabe: '1'.repeat(19) })?.includes('18 caracteres') ?? false);

// El componente de alerta no inventa mensajes: sin mensaje no pinta nada.
comprobar('la alerta sin mensaje no pinta nada', renderToStaticMarkup(
  React.createElement(AvisoErrorDelModal, { mensaje: null }),
) === '');

if (fallos.length) {
  console.error(`\n${fallos.length} comprobacion(es) fallida(s): ${fallos.join(', ')}`);
  process.exitCode = 1;
} else {
  console.log('\nTodas las comprobaciones del mantenedor de bancos pasaron.');
}
