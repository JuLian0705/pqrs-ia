"""Pruebas de integración de la API (PostgreSQL), organizadas por criterio de aceptación (CA)
del documento de formulación del proyecto."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

pytest.importorskip("fastapi")

TEXTO_COBRO = {
    "asunto": "Cobro duplicado en octubre",
    "descripcion": "Me cobraron dos veces la factura de octubre en mi tarjeta. Necesito que me devuelvan el valor.",
}


def _radicar(client, headers, datos=TEXTO_COBRO) -> dict:
    r = client.post("/api/pqrs", json=datos, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ CA1
def test_ca1_crear_cuenta_iniciar_sesion_y_radicar(client, empresa, bd):
    from app.models import Consentimiento, Usuario

    r = client.post("/api/auth/registro", headers={"User-Agent": "navegador-de-prueba"},
                    json={"nombre": "Laura Gómez", "email": "Laura@Correo.com", "password": "Segura123"})
    assert r.status_code == 201
    assert r.json()["usuario"]["rol"] == "cliente"

    usuario = bd.scalar(select(Usuario).where(Usuario.email == "laura@correo.com"))
    assert usuario.tipo == "ciudadano" and usuario.nombres_roles == {"ciudadano"}
    consentimiento = bd.scalar(select(Consentimiento).where(Consentimiento.usuario_id == usuario.id))
    assert consentimiento.version_politica == "2026-11"
    assert consentimiento.user_agent == "navegador-de-prueba"

    r = client.post("/api/auth/login", json={"email": "laura@correo.com", "password": "Segura123"})
    assert r.status_code == 200
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    pqrs = _radicar(client, headers)
    assert pqrs["radicado"].startswith(f"{empresa.prefijo}-")
    assert pqrs["estado"] == "radicada"
    assert pqrs["semaforo"] == "a_tiempo" and pqrs["dias_habiles_restantes"] > 3


def test_ca1_rechaza_credenciales_y_datos_invalidos(client, cliente_auth):
    cliente_auth("laura@correo.com")
    assert client.post("/api/auth/login", json={"email": "laura@correo.com", "password": "mala"}).status_code == 401
    assert client.post("/api/auth/registro", json={"nombre": "Otra", "email": "laura@correo.com",
                                                   "password": "Segura123"}).status_code == 409
    assert client.post("/api/auth/registro", json={"nombre": "Débil", "email": "debil@correo.com",
                                                   "password": "soloLetras"}).status_code == 422


def test_asistente_de_redaccion_usa_respaldo_si_ia_esta_deshabilitada(client, cliente_auth):
    respuesta = client.post(
        "/api/asistente/chat",
        json={"mensajes": [{"rol": "usuario", "texto": "Me cobraron dos veces la factura."}]},
        headers=cliente_auth(),
    )
    assert respuesta.status_code == 200
    assert "asistente de IA no está disponible" in respuesta.text


# ------------------------------------------------------------------ CA2
def test_ca2_la_solicitud_se_guarda_integra(client, cliente_auth):
    h = cliente_auth()
    creada = _radicar(client, h)
    r = client.get(f"/api/pqrs/{creada['id']}", headers=h)
    assert r.status_code == 200
    assert r.json()["descripcion"] == TEXTO_COBRO["descripcion"]
    assert r.json()["historial"][0]["evento"] == "radicada"


def test_ca2_valida_longitud_minima(client, cliente_auth):
    r = client.post("/api/pqrs", json={"asunto": "Hola", "descripcion": "corto"}, headers=cliente_auth())
    assert r.status_code == 422


# ------------------------------------------------------------------ CA3 y CA4
def test_ca3_ca4_clasificacion_con_ia_simulada(client, cliente_auth, crear_personal, monkeypatch, bd):
    from app.models import Clasificacion
    from app.services import clasificador, flujo

    respuesta_modelo = json.dumps({"tipo": "R", "categoria": "facturacion", "prioridad": "alta",
                                   "resumen": "El cliente reporta un cobro duplicado y pide el reembolso.",
                                   "justificacion": "Exige corregir un cobro."})
    vistos = {}

    def falso_ollama(mensajes, esquema):
        vistos["prompt"], vistos["esquema"] = mensajes[0]["content"], esquema
        return respuesta_modelo

    monkeypatch.setattr(clasificador, "_llamar_ollama", falso_ollama)
    monkeypatch.setattr(flujo, "clasificar", lambda a, d, c: clasificador.clasificar(a, d, c, usar_ia=True))

    creada = _radicar(client, cliente_auth())  # la clasificación corre en segundo plano
    admin = crear_personal("admin@empresa.com", rol="admin")
    d = client.get(f"/api/gestion/pqrs/{creada['id']}", headers=admin).json()

    assert d["estado_ia"] == "completada" and d["estado"] == "en_area"
    assert (d["tipo"], d["categoria"], d["prioridad"]) == ("R", "facturacion", "alta")
    assert d["clasificado_por"] == "ia" and d["resumen"]
    assert d["area_nombre"] == "Facturación y Cartera"
    assert any(e["evento"] == "clasificada" and e["autor"] == "Sistema" for e in d["historial"])

    # Las categorías del prompt salen de la tabla de la empresa
    assert "datos_personales: uso de datos" in vistos["prompt"]
    assert set(vistos["esquema"]["properties"]["categoria"]["enum"]) >= {"facturacion", "otro"}

    filas = bd.scalars(select(Clasificacion).where(Clasificacion.pqrs_id == creada["id"])).all()
    assert [(c.origen, c.error) for c in filas] == [("ia", None)]
    assert filas[0].respuesta_cruda["categoria"] == "facturacion"


def test_ca4_sin_ollama_se_clasifica_por_reglas(client, cliente_auth, crear_personal):
    creada = _radicar(client, cliente_auth())
    admin = crear_personal("admin@empresa.com", rol="admin")
    d = client.get(f"/api/gestion/pqrs/{creada['id']}", headers=admin).json()
    assert d["clasificado_por"] == "reglas" and d["modelo_ia"] == "reglas-v1"
    assert (d["tipo"], d["categoria"], d["prioridad"]) == ("R", "facturacion", "alta")
    assert d["estado"] == "en_area"


def test_ca4_error_de_ia_queda_registrado(client, cliente_auth, crear_personal, monkeypatch, bd):
    from app.models import Clasificacion
    from app.services import clasificador, flujo

    def caido(mensajes, esquema):
        raise clasificador.OllamaNoDisponible("sin conexión")

    monkeypatch.setattr(clasificador, "_llamar_ollama", caido)
    monkeypatch.setattr(flujo, "clasificar", lambda a, d, c: clasificador.clasificar(a, d, c, usar_ia=True))

    creada = _radicar(client, cliente_auth())
    filas = bd.scalars(select(Clasificacion).where(Clasificacion.pqrs_id == creada["id"])
                       .order_by(Clasificacion.id)).all()
    assert [c.origen for c in filas] == ["ia", "reglas"]
    assert "sin conexión" in filas[0].error and filas[1].error is None

    d = client.get(f"/api/gestion/pqrs/{creada['id']}", headers=crear_personal("a@e.co", rol="admin")).json()
    assert d["clasificado_por"] == "reglas" and "sin conexión" in d["error_ia"]


# ------------------------------------------------------------------ CA5
def test_ca5_empleado_gestiona_solo_las_pqrs_de_su_area(client, cliente_auth, crear_personal):
    creada = _radicar(client, cliente_auth())
    facturacion = crear_personal("camila@empresa.com", area_codigo="facturacion_cartera")
    soporte = crear_personal("diego@empresa.com", area_codigo="soporte_tecnico")

    bandeja = client.get("/api/gestion/pqrs", headers=facturacion).json()
    assert [p["id"] for p in bandeja] == [creada["id"]]
    assert client.get("/api/gestion/pqrs", headers=soporte).json() == []
    assert client.get(f"/api/gestion/pqrs/{creada['id']}", headers=soporte).status_code == 404

    r = client.post(f"/api/gestion/pqrs/{creada['id']}/tomar", headers=facturacion)
    assert r.status_code == 200 and r.json()["estado"] == "en_gestion"
    assert r.json()["asignado_a_nombre"] == "Camila"

    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/estado", json={"estado": "respondida"}, headers=facturacion)
    assert r.status_code == 422  # no se puede responder sin escribir la respuesta al ciudadano

    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/estado",
                     json={"estado": "respondida", "comentario": "Reembolso aprobado."}, headers=facturacion)
    assert r.status_code == 200 and r.json()["estado"] == "respondida"
    assert r.json()["resuelto_en"] is not None
    assert r.json()["semaforo"] is None and r.json()["dias_habiles_restantes"] is None


def test_ca5_transiciones_invalidas_y_filtros(client, cliente_auth, crear_personal):
    creada = _radicar(client, cliente_auth())
    admin = crear_personal("admin@empresa.com", rol="admin")
    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/estado", json={"estado": "radicada"}, headers=admin)
    assert r.status_code == 409
    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/estado", json={"estado": "abierto"}, headers=admin)
    assert r.status_code == 422  # los estados viejos ya no existen
    assert len(client.get("/api/gestion/pqrs?prioridad=alta", headers=admin).json()) == 1
    assert client.get("/api/gestion/pqrs?prioridad=baja", headers=admin).json() == []
    assert len(client.get("/api/gestion/pqrs?categoria=facturacion", headers=admin).json()) == 1
    assert len(client.get("/api/gestion/pqrs?estado=en_area", headers=admin).json()) == 1
    assert len(client.get("/api/gestion/pqrs?semaforo=a_tiempo", headers=admin).json()) == 1
    assert client.get("/api/gestion/pqrs?semaforo=vencida", headers=admin).json() == []
    assert len(client.get(f"/api/gestion/pqrs?q={creada['radicado']}", headers=admin).json()) == 1


def test_ca5_en_gestion_sin_responsable_asigna_a_quien_hace_el_cambio(client, cliente_auth, crear_personal):
    creada = _radicar(client, cliente_auth())
    admin = crear_personal("admin@empresa.com", rol="admin")
    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/estado", json={"estado": "en_gestion"}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "en_gestion" and r.json()["asignado_a_nombre"] == "Admin"


def test_ca5_esperando_ciudadano_suspende_y_reanuda(client, cliente_auth, crear_personal, bd):
    from app.models import Pqrs

    creada = _radicar(client, cliente_auth())
    admin = crear_personal("admin@empresa.com", rol="admin")
    base = f"/api/gestion/pqrs/{creada['id']}"
    client.post(f"{base}/tomar", headers=admin)
    r = client.patch(f"{base}/estado", json={"estado": "esperando_ciudadano",
                                             "comentario": "Envíe copia de la factura."}, headers=admin)
    assert r.status_code == 200 and r.json()["estado"] == "esperando_ciudadano"
    assert bd.get(Pqrs, creada["id"]).suspendida_desde is not None

    r = client.patch(f"{base}/estado", json={"estado": "en_gestion"}, headers=admin)
    assert r.status_code == 200
    bd.expire_all()
    p = bd.get(Pqrs, creada["id"])
    assert p.suspendida_desde is None and p.fecha_vencimiento >= p.vencimiento_original


def test_ca5_correccion_humana_cambia_el_area(client, cliente_auth, crear_personal, bd):
    from app.models import Clasificacion

    creada = _radicar(client, cliente_auth())
    admin = crear_personal("admin@empresa.com", rol="admin")
    soporte = crear_personal("diego@empresa.com", area_codigo="soporte_tecnico")

    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/clasificacion",
                     json={"tipo": "R", "categoria": "soporte_tecnico", "prioridad": "media",
                           "motivo": "El cobro lo generó una falla de la app"}, headers=admin)
    assert r.status_code == 200
    assert r.json()["clasificado_por"] == "humano" and r.json()["categoria"] == "soporte_tecnico"
    assert any(e["evento"] == "reclasificada" for e in r.json()["historial"])
    assert [p["id"] for p in client.get("/api/gestion/pqrs", headers=soporte).json()] == [creada["id"]]

    humana = bd.scalar(select(Clasificacion).where(Clasificacion.pqrs_id == creada["id"],
                                                   Clasificacion.origen == "humano"))
    assert humana.usuario_id is not None and humana.justificacion.startswith("El cobro")

    m = client.get("/api/gestion/metricas", headers=admin).json()
    assert m["clasificacion"]["corregidas_por_humano"] == 1
    assert m["clasificacion"]["clasificadas"] == 1
    assert m["clasificacion"]["tasa_correccion_pct"] == 100.0
    assert m["por_estado"] == {"en_area": 1}

    r = client.patch(f"/api/gestion/pqrs/{creada['id']}/clasificacion",
                     json={"tipo": "R", "categoria": "no_existe", "prioridad": "media"}, headers=admin)
    assert r.status_code == 422


# ------------------------------------------------------------------ CA6
def test_ca6_cliente_ve_estados_y_respuestas_pero_no_notas_internas(client, cliente_auth, crear_personal, bd):
    from app.models import Respuesta

    h = cliente_auth()
    creada = _radicar(client, h)
    admin = crear_personal("admin@empresa.com", rol="admin")
    base = f"/api/gestion/pqrs/{creada['id']}"
    client.post(f"{base}/tomar", headers=admin)
    client.post(f"{base}/comentarios", json={"mensaje": "Revisar con cartera", "visible_cliente": False},
                headers=admin)
    client.post(f"{base}/comentarios", json={"mensaje": "Ya validamos el cobro doble.", "visible_cliente": True},
                headers=admin)
    r = client.patch(f"{base}/estado", json={"estado": "respondida"}, headers=admin)
    assert r.status_code == 200, r.text

    vista = client.get(f"/api/pqrs/{creada['id']}", headers=h).json()
    textos = [e["detalle"] for e in vista["historial"]]
    assert vista["estado"] == "respondida" and vista["estado_nombre"] == "Respondida"
    assert "Ya validamos el cobro doble." in textos
    assert "Revisar con cartera" not in textos
    assert "prioridad" not in vista  # dato interno
    assert all(e["autor"] in {"Sistema", "Equipo de atención", "Ciudadano Prueba"} for e in vista["historial"])

    respuestas = bd.scalars(select(Respuesta).where(Respuesta.pqrs_id == creada["id"]).order_by(Respuesta.id)).all()
    assert [(r.cuerpo, r.es_nota_interna) for r in respuestas] == [
        ("Revisar con cartera", True), ("Ya validamos el cobro doble.", False)]

    lista = client.get("/api/pqrs/mias", headers=h).json()
    assert [p["id"] for p in lista] == [creada["id"]]


# ------------------------------------------------------------------ Seguridad
def test_control_de_acceso_por_rol(client, cliente_auth, crear_personal):
    h1 = cliente_auth("uno@correo.com")
    h2 = cliente_auth("dos@correo.com")
    creada = _radicar(client, h1)
    empleado = crear_personal("camila@empresa.com", area_codigo="facturacion_cartera")

    assert client.get("/api/pqrs/mias").status_code == 401
    assert client.get("/api/gestion/pqrs", headers=h1).status_code == 403
    assert client.get(f"/api/pqrs/{creada['id']}", headers=h2).status_code == 404
    assert client.post("/api/pqrs", json=TEXTO_COBRO, headers=empleado).status_code == 403
    assert client.get("/api/gestion/metricas", headers=empleado).status_code == 403
    assert client.get("/api/pqrs/mias", headers={"Authorization": "Bearer token-falso"}).status_code == 401


def test_endpoints_de_sistema(client):
    assert client.get("/api/salud").json()["estado"] == "ok"
    cat = client.get("/api/catalogo").json()
    assert len(cat["areas"]) == 6 and "S" in cat["tipos"]
    assert cat["categorias"]["facturacion"] == "Facturación y pagos"

    estados = client.get("/api/catalogos/estados").json()
    assert [e["codigo"] for e in estados] == [
        "radicada", "en_area", "asignada", "en_gestion", "esperando_ciudadano",
        "en_revision", "respondida", "cerrada", "trasladada"]
    assert estados[0] == {"codigo": "radicada", "etiqueta": "Radicada", "final": False,
                          "siguientes": ["en_area", "asignada", "en_gestion", "trasladada"]}
