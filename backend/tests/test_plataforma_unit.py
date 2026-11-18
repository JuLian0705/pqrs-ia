"""Consola de plataforma: pruebas que no necesitan base de datos."""
from __future__ import annotations

import re
import uuid

import jwt
import pytest
from pydantic import ValidationError

from app.config import settings
from app.plantillas_sector import PLANTILLAS, TIPOS_PQRS
from app.security import ALGORITMO_JWT, crear_token, crear_token_plataforma, leer_token

pytest.importorskip("fastapi")


@pytest.fixture()
def api():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


# ------------------------------------------------------------------ Tokens
def test_token_de_plataforma_no_lleva_empresa():
    carga = leer_token(crear_token_plataforma(5))
    assert carga["tipo"] == "plataforma" and carga["sub"] == "5"
    assert "empresa_id" not in carga


def test_token_de_empresa_se_marca_como_empresa():
    assert leer_token(crear_token(5, "admin", uuid.uuid4()))["tipo"] == "empresa"


def test_token_de_empresa_rechazado_en_plataforma(api):
    """El tipo se valida antes de consultar la base: no hace falta PostgreSQL."""
    token_empresa = crear_token(1, "admin", uuid.uuid4())
    for ruta in ("/api/plataforma/empresas", "/api/plataforma/inicio", "/api/plataforma/auth/me"):
        r = api.get(ruta, headers={"Authorization": f"Bearer {token_empresa}"})
        assert r.status_code == 401, ruta
    assert api.get("/api/plataforma/empresas").status_code == 401  # sin token


def test_token_de_plataforma_con_empresa_inyectada_es_rechazado(api):
    """Un token "plataforma" que además trae empresa_id es sospechoso: se rechaza."""
    falso = jwt.encode({"sub": "1", "tipo": "plataforma", "empresa_id": str(uuid.uuid4())},
                       settings.secret_key, algorithm=ALGORITMO_JWT)
    assert api.get("/api/plataforma/inicio", headers={"Authorization": f"Bearer {falso}"}).status_code == 401


# ------------------------------------------------------------------ Plantillas
@pytest.mark.parametrize("sector", sorted(PLANTILLAS))
def test_plantillas_por_sector_son_validas(sector):
    p = PLANTILLAS[sector]
    codigo = re.compile(r"^[a-z0-9_]+$")  # CHECK de areas.codigo y categorias.codigo
    assert p.areas and all(codigo.match(a) for a in p.areas)
    codigos = [c.codigo for c in p.categorias]
    assert len(codigos) == len(set(codigos)) and all(codigo.match(c) for c in codigos)
    assert "otro" in codigos  # respaldo del clasificador por reglas
    for c in p.categorias:
        assert c.area in p.areas, f"{sector}/{c.codigo} apunta a un área inexistente"
        assert c.descripcion_ia and c.nombre


def test_hay_las_cuatro_plantillas_pedidas():
    assert set(PLANTILLAS) == {"general", "salud", "propiedad_horizontal", "servicios_publicos"}
    assert len(TIPOS_PQRS) == 6


# ------------------------------------------------------------------ Validación de entrada
def _empresa(**cambios) -> dict:
    datos = {"nombre": "Clínica Norte", "slug": "clinica-norte", "sector": "salud",
             "admin": {"nombre": "Ana Admin", "email": "ana@clinica.co"}}
    datos.update(cambios)
    return datos


def test_crear_empresa_valida_slug_y_piloto():
    from app.schemas_plataforma import EmpresaCrearIn

    assert EmpresaCrearIn(**_empresa()).estado == "demo"
    for slug in ("Clinica", "-clinica", "cl", "clinica_norte", "a" * 41, "admin", "www"):
        with pytest.raises(ValidationError):
            EmpresaCrearIn(**_empresa(slug=slug))
    with pytest.raises(ValidationError):
        EmpresaCrearIn(**_empresa(estado="piloto"))  # piloto sin fecha
    with pytest.raises(ValidationError):
        EmpresaCrearIn(**_empresa(sector="educacion"))  # sin plantilla


def test_editar_empresa_exige_cambios_y_estado_no_nulo():
    from app.schemas_plataforma import EmpresaEditarIn

    with pytest.raises(ValidationError):
        EmpresaEditarIn()
    with pytest.raises(ValidationError):
        EmpresaEditarIn(estado=None)
    assert EmpresaEditarIn(plan_id=None).model_fields_set == {"plan_id"}  # null = quitar el plan
