/** La accion que un boton hace, traducida UNA vez al color de la paleta.
 *
 *  POR QUE EXISTE
 *  --------------
 *  `Button` sabe pintar seis variantes, pero no sabe que "Anular" es
 *  destructivo. Esa decision la tomaba cada pantalla, y por eso el mismo
 *  "Anular" salia gris en la fila de `Companies` y rojo en su modal, y
 *  "Descartar" necesitaba un `className="!text-red-700"` que peleaba con la
 *  variante. Un color escrito dos veces es un color que un dia discrepa.
 *
 *  Aqui el mapa vive en un solo sitio, igual que los roles viven en
 *  `permisos.ts`. La regla es por CLASE de accion, no por palabra:
 *
 *    editar / corregir            -> ambar (modifica algo que ya existe)
 *    eliminar / dar de baja /
 *      anular / descartar         -> rojo  (retira algo)
 *    activar                      -> verde (lo devuelve)
 *    cancelar                     -> gris  (no toca nada)
 *
 *  "Reactivar" y "Cancelar" se incluyen aunque casi no se usen para que la
 *  siguiente pantalla no tenga que inventar: si falta una accion se agrega aqui
 *  y en el verificador, no en la pagina.
 *
 *  El color nunca va solo: el texto sigue diciendo que hace el boton. Eso cubre
 *  a quien no distingue rojo de verde, y es requisito de accesibilidad (WCAG
 *  1.4.1) — el color acelera la lectura, no la sustituye.
 */
import { Button, type VarianteDeBoton } from './ui';

export type AccionDeBoton =
  | 'editar'
  | 'corregir'
  | 'eliminar'
  | 'dar-de-baja'
  | 'anular'
  | 'descartar'
  | 'activar'
  | 'reactivar'
  | 'cancelar';

export const VARIANTE_DE_ACCION: Record<AccionDeBoton, VarianteDeBoton> = {
  editar: 'edit',
  corregir: 'edit',
  eliminar: 'danger',
  'dar-de-baja': 'danger',
  anular: 'danger',
  descartar: 'danger',
  activar: 'success',
  reactivar: 'success',
  cancelar: 'secondary',
};

type Props = Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'color'> & {
  accion: AccionDeBoton;
  size?: 'sm' | 'md';
};

/** Un boton de accion con el color que le toca por su clase, no por la pagina. */
export function BotonAccion({ accion, ...props }: Props) {
  return <Button variant={VARIANTE_DE_ACCION[accion]} {...props} />;
}
