"""Pruebas del esquema multiempresa contra PostgreSQL: RLS, radicado, plazos y flujo completo."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from tests.conftest import auth, cliente_http, crear_usuario

pytest.importorskip("fastapi")

TEXTO = {
    "asunto": "Cobro duplicado en octubre",
    "descripcion": "Me cobraron dos veces la factura de octubre en mi tarjeta. Necesito que me devuelvan el valor.",
}
BOGOTA = timezone(timedelta(hours=-5))  # Colombia no tiene horario de verano


def _registrar(client, email: str) -> dict:
    r = client.post("/api/auth/registro", json={"nombre": "Ciudadano Prueba", "email": email, "password": "Clave1234"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _radicar(client, headers) -> dict:
    r = client.post("/api/pqrs", json=TEXTO, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ Aislamiento (RLS)
def test_aislamiento_entre_dos_empresas(nueva_empresa):
    from app.database import sesion_para
    from app.models import Pqrs, Usuario

    a, b = nueva_empresa("AAA"), nueva_empresa("BBB")
    with cliente_http(a) as api_a, cliente_http(b) as api_b:
        ciudadano_a = _registrar(api_a, "mismo@correo.com")
        creada = _radicar(api_a, ciudadano_a)

        # El mismo correo puede registrarse en la otra empresa: son cuentas distintas
        ciudadano_b = _registrar(api_b, "mismo@correo.com")
        admin_b = auth(b, crear_usuario(b, "admin@b.co", "admin"), "admin")

        assert api_b.get("/api/pqrs/mias", headers=ciudadano_b).json() == []
        assert api_b.get(f"/api/pqrs/{creada['id']}", headers=ciudadano_b).status_code == 404
        assert api_b.get("/api/gestion/pqrs", headers=admin_b).json() == []
        assert api_b.get(f"/api/gestion/pqrs/{creada['id']}", headers=admin_b).status_code == 404
        assert api_b.get("/api/gestion/metricas", headers=admin_b).json()["total"] == 0

        # Un token de la empresa A no sirve en la empresa B (aunque el id de usuario exista allá)
        assert api_b.get("/api/pqrs/mias", headers=ciudadano_a).status_code == 401
        assert api_a.get("/api/pqrs/mias", headers=ciudadano_b).status_code == 401

        # Login con las credenciales de A en B: es otra cuenta, otra empresa
        r = api_b.post("/api/auth/login", json={"email": "mismo@correo.com", "password": "Clave1234"})
        assert r.status_code == 200
        assert api_b.get("/api/pqrs/mias", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json() == []

    # Directo en la base: con la empresa B fijada, el RLS no deja ver nada de A
    with sesion_para(b.id) as db:
        assert db.get(Pqrs, creada["id"]) is None
        assert db.scalar(select(func.count()).select_from(Pqrs)) == 0
        assert {u.email for u in db.scalars(select(Usuario))} == {"mismo@correo.com", "admin@b.co"}
    with sesion_para(a.id) as db:
        assert db.scalar(select(func.count()).select_from(Pqrs)) == 1


# ------------------------------------------------------------------ Radicado
def test_radicado_consecutivo_por_empresa(nueva_empresa):
    a, b = nueva_empresa("AAA"), nueva_empresa("BBB")
    with cliente_http(a) as api_a, cliente_http(b) as api_b:
        h_a, h_b = _registrar(api_a, "a@correo.com"), _registrar(api_b, "b@correo.com")
        radicados_a = [_radicar(api_a, h_a)["radicado"] for _ in range(3)]
        radicado_b = _radicar(api_b, h_b)["radicado"]

    patron = re.compile(r"^AAA-(\d{4})-(\d{6})$")
    partes = [patron.match(r) for r in radicados_a]
    assert all(partes), radicados_a
    assert [int(m.group(2)) for m in partes] == [1, 2, 3]  # sin huecos, empieza en 1
    assert len({m.group(1) for m in partes}) == 1
    assert re.fullmatch(r"BBB-\d{4}-000001", radicado_b)  # cada empresa lleva su propio consecutivo


# ------------------------------------------------------------------ Plazos
def test_vencimiento_salta_fines_de_semana_y_festivos(empresa, bd):
    """Radicada el viernes 13/11/2026: 15 días hábiles saltando el festivo del 16/11 → 07/12/2026."""
    from app.models import Pqrs

    ciudadano_id = crear_usuario(empresa, "ciudadano@correo.com", "cliente")
    p = Pqrs(asunto=TEXTO["asunto"], descripcion=TEXTO["descripcion"], ciudadano_id=ciudadano_id,
             creado_en=datetime(2026, 11, 13, 15, 0, tzinfo=BOGOTA))
    bd.add(p)
    bd.flush()  # el trigger pone radicado y vencimiento; eager_defaults los trae al objeto
    assert p.radicado.startswith(f"{empresa.prefijo}-2026-")
    assert p.fecha_vencimiento == date(2026, 12, 7)
    assert p.vencimiento_original == date(2026, 12, 7)
    bd.rollback()


def test_vencimiento_usa_la_fecha_de_colombia(empresa, bd):
    """El 13/11/2026 a las 21:00 en Bogotá ya es 14/11 en UTC: cuenta la fecha local."""
    from app.models import Pqrs

    ciudadano_id = crear_usuario(empresa, "ciudadano@correo.com", "cliente")
    p = Pqrs(asunto=TEXTO["asunto"], descripcion=TEXTO["descripcion"], ciudadano_id=ciudadano_id,
             creado_en=datetime(2026, 11, 13, 21, 0, tzinfo=BOGOTA))
    bd.add(p)
    bd.flush()
    assert p.fecha_vencimiento == date(2026, 12, 7)
    bd.rollback()


# ------------------------------------------------------------------ Transiciones
def test_transicion_de_estado_invalida(client, empresa, crear_personal, bd):
    from app.models import HistorialPqrs, Pqrs

    creada = _radicar(client, _registrar(client, "c@correo.com"))
    admin = crear_personal("admin@empresa.com", rol="admin")
    base = f"/api/gestion/pqrs/{creada['id']}"
    eventos_antes = bd.scalar(select(func.count()).select_from(HistorialPqrs))

    # Ya clasificada (en_area): no se puede responder sin gestionar
    r = client.patch(f"{base}/estado", json={"estado": "respondida", "comentario": "Listo."}, headers=admin)
    assert r.status_code == 409 and "No se puede pasar de En el área a Respondida" in r.json()["detail"]
    assert client.patch(f"{base}/estado", json={"estado": "cerrada"}, headers=admin).status_code == 409

    # Nada cambió: ni el estado ni el historial ni las respuestas
    bd.expire_all()
    p = bd.get(Pqrs, creada["id"])
    assert p.estado == "en_area" and p.respuestas == []
    assert bd.scalar(select(func.count()).select_from(HistorialPqrs)) == eventos_antes

    # Un estado final no se puede reabrir
    client.post(f"{base}/tomar", headers=admin)
    client.patch(f"{base}/estado", json={"estado": "trasladada", "comentario": "Compete a la SIC."}, headers=admin)
    r = client.patch(f"{base}/estado", json={"estado": "en_gestion"}, headers=admin)
    assert r.status_code == 409
    assert client.post(f"{base}/tomar", headers=admin).status_code == 409


# ------------------------------------------------------------------ Flujo completo
def test_flujo_completo_radicar_clasificar_asignar_responder(client, empresa, crear_personal, monkeypatch, bd):
    from app.models import Clasificacion, HistorialPqrs, Pqrs, Respuesta
    from app.services import clasificador, flujo

    monkeypatch.setattr(clasificador, "_llamar_ollama", lambda m, e: json.dumps({
        "tipo": "R", "categoria": "facturacion", "prioridad": "alta",
        "resumen": "El cliente reporta un cobro duplicado y pide el reembolso.",
        "justificacion": "Exige corregir un cobro."}))
    monkeypatch.setattr(flujo, "clasificar", lambda a, d, c: clasificador.clasificar(a, d, c, usar_ia=True))

    # 1. Radicar
    ciudadano = _registrar(client, "laura@correo.com")
    creada = _radicar(client, ciudadano)
    assert creada["estado"] == "radicada"  # la respuesta sale antes de la clasificación

    # 2. Clasificar (tarea en segundo plano, ya terminó)
    admin = crear_personal("admin@empresa.com", rol="admin")
    d = client.get(f"/api/gestion/pqrs/{creada['id']}", headers=admin).json()
    assert d["estado"] == "en_area" and d["area_id"] == empresa.areas["facturacion_cartera"]
    assert d["categoria_id"] == empresa.categorias["facturacion"]
    assert (d["tipo"], d["prioridad"], d["clasificado_por"]) == ("R", "alta", "ia")
    assert d["semaforo"] == "a_tiempo" and 1 <= d["dias_habiles_restantes"] <= 15

    # 3. Asignar a una gestora del área
    gestora_id = crear_usuario(empresa, "camila@empresa.com", "empleado", "facturacion_cartera")
    gestora = auth(empresa, gestora_id, "empleado")
    otro_area = crear_usuario(empresa, "diego@empresa.com", "empleado", "soporte_tecnico")
    base = f"/api/gestion/pqrs/{creada['id']}"
    assert client.post(f"{base}/asignar", json={"usuario_id": otro_area}, headers=admin).status_code == 422
    r = client.post(f"{base}/asignar", json={"usuario_id": gestora_id}, headers=admin)
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["asignado_a_id"]) == ("asignada", gestora_id)

    # 4. Gestionar, nota interna y responder
    assert client.patch(f"{base}/estado", json={"estado": "en_gestion"}, headers=gestora).json()["estado"] \
        == "en_gestion"
    client.post(f"{base}/comentarios", json={"mensaje": "Validar con cartera", "visible_cliente": False},
                headers=gestora)
    r = client.patch(f"{base}/estado", json={"estado": "respondida",
                                             "comentario": "Confirmamos el cobro doble; el reembolso sale hoy."},
                     headers=gestora)
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "respondida" and r.json()["resuelto_en"] is not None

    # 5. El ciudadano ve la respuesta, no la nota interna
    vista = client.get(f"/api/pqrs/{creada['id']}", headers=ciudadano).json()
    textos = [e["detalle"] for e in vista["historial"]]
    assert vista["estado"] == "respondida"
    assert "Confirmamos el cobro doble; el reembolso sale hoy." in textos and "Validar con cartera" not in textos

    # 6. Cerrar
    assert client.patch(f"{base}/estado", json={"estado": "cerrada"}, headers=gestora).json()["estado"] == "cerrada"

    # Lo que quedó en la base
    bd.expire_all()
    p = bd.get(Pqrs, creada["id"])
    assert (p.estado, p.asignado_a_id) == ("cerrada", gestora_id)
    assert p.respondida_en is not None and p.cerrada_en is not None
    assert [(c.origen, c.categoria_id) for c in bd.scalars(
        select(Clasificacion).where(Clasificacion.pqrs_id == p.id))] == [("ia", empresa.categorias["facturacion"])]
    assert [(r.es_nota_interna, r.autor_id) for r in bd.scalars(
        select(Respuesta).where(Respuesta.pqrs_id == p.id).order_by(Respuesta.id))] == [
        (True, gestora_id), (False, gestora_id)]
    estados = [(h.estado_anterior, h.estado_nuevo) for h in bd.scalars(
        select(HistorialPqrs).where(HistorialPqrs.pqrs_id == p.id, HistorialPqrs.estado_nuevo.is_not(None))
        .order_by(HistorialPqrs.id))]
    assert estados == [(None, "radicada"), ("radicada", "en_area"), ("en_area", "asignada"),
                       ("asignada", "en_gestion"), ("en_gestion", "respondida"), ("respondida", "cerrada")]
