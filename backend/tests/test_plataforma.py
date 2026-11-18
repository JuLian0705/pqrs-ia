"""Consola de plataforma contra PostgreSQL (necesita TEST_DATABASE_URL)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from app.plantillas_sector import SALUD, TIPOS_PQRS
from tests.conftest import EmpresaPrueba, cliente_http

pytest.importorskip("fastapi")


def _nueva(**cambios) -> dict:
    datos = {"nombre": "Clínica Norte S.A.S.", "slug": f"clinica-{uuid.uuid4().hex[:8]}", "sector": "salud",
             "prefijo_radicado": "CLN", "admin": {"nombre": "Ana Admin", "email": "ana@clinica.co"}}
    datos.update(cambios)
    return datos


def _crear(consola, operador, **cambios) -> dict:
    r = consola.post("/api/plataforma/empresas", json=_nueva(**cambios), headers=operador["headers"])
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ Separación de tokens
def test_login_de_operador_y_token_de_plataforma_rechazado_en_rutas_de_empresa(consola, client, operador):
    r = consola.post("/api/plataforma/auth/login", json={"email": operador["email"], "password": "ClaveOperador123"})
    assert r.status_code == 200, r.text
    token = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert consola.get("/api/plataforma/auth/me", headers=token).json()["email"] == operador["email"]

    # `client` trabaja dentro de una empresa de prueba (X-Empresa): el token de plataforma no sirve ahí
    for ruta in ("/api/auth/me", "/api/pqrs/mias", "/api/gestion/pqrs", "/api/gestion/metricas"):
        assert client.get(ruta, headers=token).status_code == 401, ruta

    assert consola.post("/api/plataforma/auth/login",
                        json={"email": operador["email"], "password": "otra"}).status_code == 401


def test_token_de_empresa_rechazado_en_plataforma(consola, empresa, crear_personal):
    admin_empresa = crear_personal("admin@empresa.com", rol="admin")
    assert consola.get("/api/plataforma/empresas", headers=admin_empresa).status_code == 401
    assert consola.get("/api/plataforma/inicio", headers=admin_empresa).status_code == 401


# ------------------------------------------------------------------ Crear empresa
def test_crear_empresa_con_plantilla_de_salud(consola, operador, bd_admin):
    r = _crear(consola, operador)
    e = r["empresa"]
    assert (e["sector"], e["estado"], e["prefijo_radicado"]) == ("salud", "demo", "CLN")
    assert r["subdominio"].startswith(f"{e['slug']}.")
    assert (r["areas"], r["categorias"], r["politicas_plazo"]) == (len(SALUD.areas), len(SALUD.categorias), 6)
    assert r["admin"]["email"] == "ana@clinica.co" and len(r["admin"]["password_temporal"]) >= 12

    with bd_admin.connect() as con:
        q = lambda sql: con.execute(text(sql), {"e": e["id"]}).all()  # noqa: E731
        assert {f.codigo for f in q("SELECT codigo FROM valdren.areas WHERE empresa_id = :e")} == set(SALUD.areas)
        categorias = q("""SELECT c.codigo, c.descripcion_ia, a.codigo AS area, cardinality(c.palabras_clave) AS n
                            FROM valdren.categorias c JOIN valdren.areas a ON a.id = c.area_id
                           WHERE c.empresa_id = :e""")
        esperadas = {c.codigo: c.area for c in SALUD.categorias}
        assert {f.codigo: f.area for f in categorias} == esperadas  # cada categoría con su área
        assert all(f.descripcion_ia for f in categorias)
        plazos = q("SELECT tipo::text, dias_habiles FROM valdren.politicas_plazo WHERE empresa_id = :e")
        assert sorted(plazos) == sorted((t, 15) for t in TIPOS_PQRS)
        admin = q("""SELECT u.tipo::text, r.rol::text FROM valdren.usuarios u
                       JOIN valdren.usuario_roles r ON r.usuario_id = u.id WHERE u.empresa_id = :e""")
        assert admin == [("interno", "admin_empresa")]

    # El administrador entra a SU empresa con la contraseña temporal
    nueva = EmpresaPrueba(id=uuid.UUID(e["id"]), slug=e["slug"], prefijo="CLN")
    with cliente_http(nueva) as api:
        login = api.post("/api/auth/login", json={"email": "ana@clinica.co",
                                                  "password": r["admin"]["password_temporal"]})
        assert login.status_code == 200 and login.json()["usuario"]["rol"] == "admin"
        cat = api.get("/api/catalogo").json()
        assert "citas_medicas" in cat["categorias"] and len(cat["areas"]) == len(SALUD.areas)


def test_slug_duplicado_da_409(consola, operador):
    r = _crear(consola, operador)
    otra = consola.post("/api/plataforma/empresas", json=_nueva(slug=r["empresa"]["slug"]),
                        headers=operador["headers"])
    assert otra.status_code == 409 and "subdominio" in otra.json()["detail"]
    mala = consola.post("/api/plataforma/empresas", json=_nueva(slug="Con Espacios"), headers=operador["headers"])
    assert mala.status_code == 422


def test_nit_duplicado_y_plan_inexistente(consola, operador):
    nit = f"9{uuid.uuid4().int % 10**8:08d}-1"
    _crear(consola, operador, nit=nit)
    assert consola.post("/api/plataforma/empresas", json=_nueva(nit=nit),
                        headers=operador["headers"]).status_code == 409
    assert consola.post("/api/plataforma/empresas", json=_nueva(plan_id=999),
                        headers=operador["headers"]).status_code == 422


# ------------------------------------------------------------------ Estado, módulos y privacidad
def test_cambiar_estado_piloto_exige_fecha_y_suspender_corta_el_acceso(consola, operador):
    r = _crear(consola, operador, sector="general")
    base = f"/api/plataforma/empresas/{r['empresa']['id']}"
    h = operador["headers"]
    assert consola.patch(base, json={"estado": "piloto"}, headers=h).status_code == 422
    d = consola.patch(base, json={"estado": "piloto", "piloto_hasta": "2026-12-31"}, headers=h).json()
    assert (d["estado"], d["piloto_hasta"]) == ("piloto", "2026-12-31")

    empresa = EmpresaPrueba(id=uuid.UUID(r["empresa"]["id"]), slug=r["empresa"]["slug"], prefijo="PQRS")
    with cliente_http(empresa) as api:
        assert api.get("/api/catalogo").status_code == 200
        assert consola.patch(base, json={"estado": "suspendida"}, headers=h).json()["estado"] == "suspendida"
        assert api.get("/api/catalogo").status_code == 404  # la empresa suspendida deja de responder


def test_modulos_por_empresa(consola, operador):
    r = _crear(consola, operador, sector="general", plan_id=1)  # plan básico: sin WhatsApp
    base = f"/api/plataforma/empresas/{r['empresa']['id']}"
    h = operador["headers"]
    modulos = {m["codigo"]: m for m in consola.get(base, headers=h).json()["modulos"]}
    assert modulos["nucleo_radicacion"]["origen"] == "nucleo" and modulos["nucleo_radicacion"]["activo"]
    assert not modulos["canal_whatsapp"]["activo"]

    d = consola.put(f"{base}/modulos/canal_whatsapp", json={"activo": True, "hasta": "2099-01-31"}, headers=h).json()
    whatsapp = next(m for m in d["modulos"] if m["codigo"] == "canal_whatsapp")
    assert (whatsapp["activo"], whatsapp["origen"], whatsapp["hasta"]) == (True, "excepcion", "2099-01-31")

    assert consola.put(f"{base}/modulos/nucleo_plazos", json={"activo": False}, headers=h).status_code == 422
    d = consola.delete(f"{base}/modulos/canal_whatsapp", headers=h).json()
    assert not next(m for m in d["modulos"] if m["codigo"] == "canal_whatsapp")["activo"]


def test_la_consola_no_expone_datos_de_ciudadanos(consola, operador):
    r = _crear(consola, operador, sector="general")
    empresa = EmpresaPrueba(id=uuid.UUID(r["empresa"]["id"]), slug=r["empresa"]["slug"], prefijo="PQRS")
    asunto = "Asunto confidencial de prueba"
    with cliente_http(empresa) as api:
        reg = api.post("/api/auth/registro", json={"nombre": "Ciudadana Secreta", "email": "secreta@correo.com",
                                                   "password": "Clave1234"})
        api.post("/api/pqrs", headers={"Authorization": f"Bearer {reg.json()['access_token']}"},
                 json={"asunto": asunto, "descripcion": "Descripción confidencial con más de veinte caracteres."})

    h = operador["headers"]
    respuestas = [
        consola.get(f"/api/plataforma/empresas/{r['empresa']['id']}", headers=h),
        consola.get("/api/plataforma/empresas", headers=h),
        consola.get("/api/plataforma/inicio", headers=h),
        consola.get(f"/api/plataforma/consumo?empresa_id={r['empresa']['id']}", headers=h),
    ]
    for resp in respuestas:
        assert resp.status_code == 200
        assert "confidencial" not in resp.text and "secreta@correo.com" not in resp.text
        assert "Ciudadana Secreta" not in resp.text
    detalle = respuestas[0].json()
    assert detalle["conteos"]["ciudadanos"] == 1 and detalle["conteos"]["pqrs_total"] == 1
    assert detalle["consumo_mes"]["pqrs_radicadas"] == 1


# ------------------------------------------------------------------ Operadores, planes y festivos
def test_operadores_crear_y_desactivar(consola, operador):
    h = operador["headers"]
    r = consola.post("/api/plataforma/operadores", json={"nombre": "Nuevo Operador",
                                                        "email": f"n-{uuid.uuid4().hex[:6]}@valcode.co"}, headers=h)
    assert r.status_code == 201
    nuevo, clave = r.json()["operador"], r.json()["password_temporal"]
    assert consola.post("/api/plataforma/auth/login",
                        json={"email": nuevo["email"], "password": clave}).status_code == 200

    assert consola.patch(f"/api/plataforma/operadores/{nuevo['id']}", json={"activo": False},
                         headers=h).json()["activo"] is False
    assert consola.post("/api/plataforma/auth/login",
                        json={"email": nuevo["email"], "password": clave}).status_code == 401
    assert consola.patch(f"/api/plataforma/operadores/{operador['id']}", json={"activo": False},
                         headers=h).status_code == 409  # no puede desactivarse a sí mismo


def test_planes_y_festivos(consola, operador):
    h = operador["headers"]
    planes = {p["codigo"]: p for p in consola.get("/api/plataforma/planes", headers=h).json()}
    assert {"basico", "pro", "empresarial"} <= set(planes)
    r = consola.patch(f"/api/plataforma/planes/{planes['basico']['id']}",
                      json={"modulos": ["canal_correo"]}, headers=h)
    assert r.status_code == 200 and r.json()["modulos"] == ["canal_correo"]
    assert consola.patch(f"/api/plataforma/planes/{planes['basico']['id']}",
                         json={"modulos": ["nucleo_plazos"]}, headers=h).status_code == 422

    assert any(f["fecha"] == "2026-11-16" for f in consola.get("/api/plataforma/festivos?anio=2026",
                                                               headers=h).json())
    nuevo = {"pais": "CO", "fecha": "2099-07-01", "nombre": "Festivo de prueba"}
    assert consola.post("/api/plataforma/festivos", json=nuevo, headers=h).status_code == 201
    assert consola.post("/api/plataforma/festivos", json=nuevo, headers=h).status_code == 409
    assert consola.put("/api/plataforma/festivos/CO/2099-07-01", json={"nombre": "Renombrado"},
                       headers=h).json()["nombre"] == "Renombrado"
    assert consola.delete("/api/plataforma/festivos/CO/2099-07-01", headers=h).status_code == 204
