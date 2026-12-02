"""La lectura de estados de cuenta por HTTP.

Las pruebas de banco registrado NO se conforman con un 400: comprueban que no
se escribio ni un movimiento. Un error que impide la lectura pero deja filas es
peor que un 500.
"""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.enums import RolEmpresa
from app.models.banco import BancoModel, CuentaBancariaModel
from app.models.bank_transaction import BankTransactionModel
from app.models.usuario_empresa import UsuarioEmpresaModel
from app.services import estado_cuenta_service as lector

BASE = "/api/v1/estados-cuenta"

ESTADO = """BBVA BANCOMER
ESTADO DE CUENTA - CUENTA 0123456789
FECHA       CONCEPTO                 IMPORTES        SALDO
05/10/2026  FARMACIA GUADALUPE        -89.50      2,000.00
06/10/2026  PANADERIA CENTRO         -250.00      1,750.00
"""

ARCHIVO = b"%PDF-1.4\n% contenido de prueba\n"


@pytest.fixture
async def catalogo(db_session, test_company, usuario_de_prueba):
    banco = BancoModel(id=uuid4(), nombre="BBVA", alias="BBVA BANCOMER|BBVA", activo=True)
    cuenta = CuentaBancariaModel(
        id=uuid4(),
        company_id=test_company.id,
        banco_id=banco.id,
        alias="Principal",
        numero_cuenta="0123456789",
        clabe="012180001234567895",
        ultimos4="6789",
        activa=True,
    )
    membresia = UsuarioEmpresaModel(
        user_id=usuario_de_prueba.id,
        company_id=test_company.id,
        rol=RolEmpresa.ADMIN.value,
        activo=True,
    )
    db_session.add_all([banco, cuenta, membresia])
    await db_session.commit()
    return {
        "banco": banco,
        "cuenta": cuenta,
        "company_id": str(test_company.id),
        "usuario": usuario_de_prueba,
    }


def _headers(catalogo):
    return {"X-Company-ID": catalogo["company_id"]}


def _fila_para_confirmar(fila):
    """El contrato de confirmacion no acepta los campos del veredicto."""
    return {
        "indice": fila["indice"],
        "transaction_date": fila["transaction_date"],
        "amount": fila["amount"],
        "description": fila["description"],
        "reference": fila["reference"],
    }


async def _preview(client, catalogo, texto=ESTADO, data=None):
    return await client.post(
        f"{BASE}/preview",
        headers=_headers(catalogo),
        files={"file": ("estado.pdf", ARCHIVO, "application/pdf")},
        data={
            "decimal_separator": ".",
            "thousands_separator": ",",
            **(data or {}),
        },
    )


class TestIdentidadDelBanco:
    async def test_banco_registrado_propone_la_cuenta_y_no_devuelve_el_numero(
        self, async_client, catalogo, monkeypatch
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["banco_detectado"] == "BBVA"
        assert cuerpo["cuenta_id"] == str(catalogo["cuenta"].id)
        assert cuerpo["candidatos"][0]["coincidencia"] == "numero_completo"
        assert "0123456789" not in respuesta.text
        assert "012180001234567895" not in respuesta.text
        assert cuerpo["documento_sha256"] == lector.sha256_de(ARCHIVO)
        assert len(cuerpo["filas"]) == 2

    async def test_banco_no_registrado_no_se_procesa(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        texto = ESTADO.replace("BBVA BANCOMER", "BANCO FANTASMA")
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        assert "banco registrado" in respuesta.json()["detail"]
        assert (await db_session.scalar(select(BankTransactionModel))) is None

    async def test_banco_dado_de_baja_dice_que_lo_reactive_y_no_que_lo_registre(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        """Un banco registrado y de baja pide REACTIVAR, no registrar un duplicado.

        Medido en la app real: el catalogo tenia `Banamex` con `activo=False` y el
        preview respondia "Registre el banco y sus alias", una instruccion que no
        se puede seguir porque el banco ya estaba en la lista.
        """
        catalogo["banco"].activo = False
        await db_session.commit()
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        detalle = respuesta.json()["detail"]
        assert "BBVA" in detalle
        assert "baja" in detalle
        assert "React" in detalle
        assert "Registrelo" not in detalle
        assert (await db_session.scalar(select(BankTransactionModel))) is None

    async def test_cuenta_dada_de_baja_dice_que_la_reactive(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        """La cuenta registrada y de baja tampoco se anuncia como inexistente."""
        catalogo["cuenta"].activa = False
        await db_session.commit()
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        detalle = respuesta.json()["detail"]
        assert "**6789" in detalle
        assert "baja" in detalle
        assert "React" in detalle
        assert "ninguna cuenta registrada" not in detalle
        assert (await db_session.scalar(select(BankTransactionModel))) is None

    async def test_un_solo_banco_no_registrado_no_se_reporta_como_varios(
        self, async_client, catalogo, monkeypatch
    ):
        """El mensaje viejo mezclaba "no existe" y "hay varios" en una frase."""
        texto = ESTADO.replace("BBVA BANCOMER", "BANCO FANTASMA")
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        detalle = respuesta.json()["detail"]
        assert "banco registrado" in detalle
        assert "varios" not in detalle

    async def test_banco_solo_en_un_concepto_no_identifica_el_documento(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        cuerpo = "\n".join(f"LINEA {i}" for i in range(55))
        texto = (
            "ESTADO DE CUENTA SIN CABECERA DE BANCO\n"
            f"{cuerpo}\nPAGO BBVA BANCOMER -50.00\n"
        )
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        assert "banco registrado" in respuesta.json()["detail"]
        assert (await db_session.scalar(select(BankTransactionModel))) is None

    async def test_banco_en_letra_pequena_si_identifica_el_documento(
        self, async_client, catalogo, monkeypatch
    ):
        """El nombre del emisor iba en la fila 36 y antes se declaraba desconocido."""
        notas = "\n".join(f"NOTA {i}" for i in range(33))
        texto = (
            "ESTADO DE CUENTA\n"
            "CUENTA 0123456789\n"
            f"{notas}\n"
            "Si recibes tu nomina en MiCuenta BBVA no pagas comision\n"
            "05/10/2026  FARMACIA  -89.50\n"
        )
        assert len(texto.splitlines()) == 37
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["banco_detectado"] == "BBVA"

    async def test_dos_bancos_posibles_no_se_procesa(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        otro = BancoModel(id=uuid4(), nombre="Banorte", alias="BANORTE", activo=True)
        db_session.add(otro)
        await db_session.commit()
        texto = ESTADO.replace("BBVA BANCOMER", "BBVA BANCOMER BANORTE")
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        assert "varios" in respuesta.json()["detail"]
        assert (await db_session.scalar(select(BankTransactionModel))) is None

    async def test_cuenta_de_otro_banco_no_se_procesa(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        otro_banco = BancoModel(id=uuid4(), nombre="Banorte", alias="BANORTE", activo=True)
        otra = CuentaBancariaModel(
            id=uuid4(),
            company_id=catalogo["cuenta"].company_id,
            banco_id=otro_banco.id,
            alias="Nomina",
            numero_cuenta="9999999999",
            ultimos4="9999",
            activa=True,
        )
        db_session.add_all([otro_banco, otra])
        # La unica cuenta de la empresa pasa a ser de Banorte: el estado dice
        # BBVA y no hay ninguna cuenta BBVA con la que compararlo.
        catalogo["cuenta"].banco_id = otro_banco.id
        await db_session.commit()
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        respuesta = await _preview(async_client, catalogo)
        assert respuesta.status_code == 400
        assert "ninguna cuenta registrada" in respuesta.json()["detail"]
        assert (await db_session.scalar(select(BankTransactionModel))) is None

    async def test_no_se_acepta_un_cuenta_id_elegida_por_el_cliente(
        self, async_client, catalogo, monkeypatch
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        respuesta = await _preview(
            async_client, catalogo, data={"cuenta_id": str(uuid4())}
        )
        assert respuesta.status_code == 422
        assert "candidato" in respuesta.json()["detail"]


class TestConfirmacion:
    async def test_confirmar_guarda_con_procedencia_del_token(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        preview = (await _preview(async_client, catalogo)).json()
        respuesta = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": preview["preview_token"]},
        )
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["creadas"] == 2
        assert cuerpo["omitidas_duplicadas"] == 0
        movimientos = (await db_session.scalars(select(BankTransactionModel))).all()
        assert len(movimientos) == 2
        assert all(m.cuenta_id == catalogo["cuenta"].id for m in movimientos)
        assert all(m.fuente == "pdf_texto" for m in movimientos)
        assert all(m.documento_sha256 == lector.sha256_de(ARCHIVO) for m in movimientos)
        assert all(m.revisada_por == catalogo["usuario"].email for m in movimientos)

    async def test_reconfirmar_el_mismo_preview_no_duplica(
        self, async_client, catalogo, monkeypatch
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        token = (await _preview(async_client, catalogo)).json()["preview_token"]
        cuerpo = {"preview_token": token}
        primera = await async_client.post(
            f"{BASE}/confirmar", headers=_headers(catalogo), json=cuerpo
        )
        segunda = await async_client.post(
            f"{BASE}/confirmar", headers=_headers(catalogo), json=cuerpo
        )
        assert primera.status_code == 200
        assert segunda.status_code == 200
        assert segunda.json()["creadas"] == 0
        assert segunda.json()["omitidas_duplicadas"] == 2

    async def test_confirmar_no_acepta_otra_cuenta_en_el_cuerpo(
        self, async_client, catalogo, monkeypatch
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        token = (await _preview(async_client, catalogo)).json()["preview_token"]
        respuesta = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": token, "cuenta_id": str(uuid4())},
        )
        assert respuesta.status_code == 422

    async def test_ultimos4_exige_firma_explicita(
        self, async_client, catalogo, monkeypatch
    ):
        texto = ESTADO.replace("CUENTA 0123456789", "CUENTA TERMINA 6789")
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        preview = (await _preview(async_client, catalogo)).json()
        assert preview["requiere_confirmacion_cuenta"] is True
        sin_firma = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": preview["preview_token"]},
        )
        assert sin_firma.status_code == 422
        con_firma = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={
                "preview_token": preview["preview_token"],
                "cuenta_confirmada": True,
            },
        )
        assert con_firma.status_code == 200

    async def test_fila_corregida_no_hereda_la_confianza_del_lector(
        self, async_client, catalogo, monkeypatch, db_session
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        preview = (await _preview(async_client, catalogo)).json()
        fila = _fila_para_confirmar(preview["filas"][0])
        fila["description"] = "FARMACIA CORREGIDA"
        respuesta = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": preview["preview_token"], "filas": [fila]},
        )
        assert respuesta.status_code == 200
        movimiento = (
            await db_session.scalars(select(BankTransactionModel))
        ).one()
        assert movimiento.description == "FARMACIA CORREGIDA"
        assert movimiento.confianza is None

    async def test_no_se_puede_inventar_una_fila_al_confirmar(
        self, async_client, catalogo, monkeypatch
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        preview = (await _preview(async_client, catalogo)).json()
        fila = _fila_para_confirmar(preview["filas"][0])
        fila["indice"] = 999
        respuesta = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": preview["preview_token"], "filas": [fila]},
        )
        assert respuesta.status_code == 400
        assert "no vienen del preview" in respuesta.json()["detail"]


class TestPermisos:
    async def test_operator_puede_leer_pero_no_registrar_bancos(
        self, async_client, catalogo, db_session, monkeypatch
    ):
        membresia = (
            await db_session.scalars(
                select(UsuarioEmpresaModel).where(
                    UsuarioEmpresaModel.user_id == catalogo["usuario"].id
                )
            )
        ).one()
        membresia.rol = RolEmpresa.OPERATOR.value
        await db_session.commit()
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        lectura = await _preview(async_client, catalogo)
        assert lectura.status_code == 200
        escritura = await async_client.post(
            "/api/v1/bancos/",
            headers=_headers(catalogo),
            json={"nombre": "Otro Banco", "alias": "OTRO"},
        )
        assert escritura.status_code == 403


class TestCatalogo:
    async def test_listado_no_devuelve_numero_completo_ni_clabe(
        self, async_client, catalogo
    ):
        respuesta = await async_client.get("/api/v1/bancos/cuentas", headers=_headers(catalogo))
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert len(cuerpo) == 1
        assert cuerpo[0]["numero_cuenta_masked"] == "******6789"
        assert cuerpo[0]["clabe_masked"] == "**************7895"
        assert "0123456789" not in respuesta.text
        assert "012180001234567895" not in respuesta.text

    async def test_cuenta_duplicada_en_la_empresa_se_rechaza(
        self, async_client, catalogo
    ):
        respuesta = await async_client.post(
            "/api/v1/bancos/cuentas",
            headers=_headers(catalogo),
            json={
                "banco_id": str(catalogo["banco"].id),
                "alias": "Otra",
                "numero_cuenta": "0123456789",
            },
        )
        assert respuesta.status_code == 409

    async def test_corregir_el_numero_recalcula_los_ultimos_cuatro(
        self, async_client, catalogo
    ):
        """Un typo al registrar la cuenta hacia que el estado no coincidiera nunca.

        `ultimos4` NO se puede quedar con el valor viejo: es lo que el lector
        compara contra el documento cuando no viene el numero completo, asi que
        una cuenta con dos identidades distintas nunca vuelve a coincidir y
        tampoco se puede comprobar que la correccion sirvio.
        """
        respuesta = await async_client.patch(
            f"/api/v1/bancos/cuentas/{catalogo['cuenta'].id}",
            headers=_headers(catalogo),
            json={"numero_cuenta": "99998888"},
        )
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["ultimos4"] == "8888"
        # La mascara mide lo que mide el numero: 8 digitos -> 4 asteriscos.
        assert cuerpo["numero_cuenta_masked"] == "****8888"
        assert "99998888" not in respuesta.text

    async def test_patch_sin_numero_conserva_el_actual(
        self, async_client, catalogo
    ):
        """Solo se manda lo que cambia: `exclude_unset`, no `exclude_none`."""
        respuesta = await async_client.patch(
            f"/api/v1/bancos/cuentas/{catalogo['cuenta'].id}",
            headers=_headers(catalogo),
            json={"alias": "Nomina"},
        )
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["alias"] == "Nomina"
        assert cuerpo["ultimos4"] == "6789"

    async def test_corregir_a_un_numero_ya_registrado_da_409(
        self, async_client, catalogo
    ):
        """Dos cuentas con el mismo numero en la empresa no son dos verdades."""
        otra = await async_client.post(
            "/api/v1/bancos/cuentas",
            headers=_headers(catalogo),
            json={
                "banco_id": str(catalogo["banco"].id),
                "alias": "Secundaria",
                "numero_cuenta": "55554444",
            },
        )
        assert otra.status_code == 201, otra.text
        respuesta = await async_client.patch(
            f"/api/v1/bancos/cuentas/{catalogo['cuenta'].id}",
            headers=_headers(catalogo),
            json={"numero_cuenta": "55554444"},
        )
        assert respuesta.status_code == 409
        assert "ya esta registrada" in respuesta.json()["detail"]

    async def test_cuenta_dada_de_baja_no_se_confirma(
        self, async_client, catalogo, monkeypatch
    ):
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (ESTADO, "pdf_texto")
        )
        token = (await _preview(async_client, catalogo)).json()["preview_token"]
        baja = await async_client.post(
            f"/api/v1/bancos/cuentas/{catalogo['cuenta'].id}/desactivar",
            headers=_headers(catalogo),
        )
        assert baja.status_code == 200
        respuesta = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": token},
        )
        assert respuesta.status_code == 409
        assert "dada de baja" in respuesta.json()["detail"]


class TestDesempateDeCuentas:
    async def test_varias_cuentas_propuestas_y_el_cliente_elige_una(
        self, async_client, catalogo, db_session, monkeypatch
    ):
        otra = CuentaBancariaModel(
            id=uuid4(),
            company_id=catalogo["cuenta"].company_id,
            banco_id=catalogo["banco"].id,
            alias="Secundaria",
            numero_cuenta="1111222233334444",
            ultimos4="6789",
            activa=True,
        )
        db_session.add(otra)
        await db_session.commit()
        texto = ESTADO.replace("CUENTA 0123456789", "CUENTA TERMINA 6789")
        monkeypatch.setattr(
            lector, "texto_del_documento", lambda contenido, formato: (texto, "pdf_texto")
        )
        primero = (await _preview(async_client, catalogo)).json()
        assert primero["seleccion_requerida"] is True
        assert len(primero["candidatos"]) == 2

        elegida = str(otra.id)
        segundo = (await _preview(
            async_client, catalogo, data={"cuenta_id": elegida}
        )).json()
        assert segundo["cuenta_id"] == elegida
        assert segundo["preview_token"] != primero["preview_token"]

        confirmacion = await async_client.post(
            f"{BASE}/confirmar",
            headers=_headers(catalogo),
            json={"preview_token": segundo["preview_token"], "cuenta_confirmada": True},
        )
        assert confirmacion.status_code == 200, confirmacion.text
        movimientos = (await db_session.scalars(select(BankTransactionModel))).all()
        assert len(movimientos) == 2
        assert all(m.cuenta_id == otra.id for m in movimientos)
