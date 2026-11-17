"""Pruebas unitarias (sin base de datos): contraseñas, JWT y máquina de estados."""
from __future__ import annotations

import uuid

import jwt
import pytest

from app.security import crear_token, hash_password, leer_token, verificar_password
from app.services import catalogo


def test_hash_de_contrasena_no_guarda_texto_plano():
    h = hash_password("Clave1234")
    assert "Clave1234" not in h
    assert verificar_password("Clave1234", h)
    assert not verificar_password("otra", h)
    assert hash_password("Clave1234") != h  # sal aleatoria


def test_hash_corrupto_no_lanza_error():
    assert verificar_password("x", "basura") is False


def test_token_contiene_usuario_rol_y_empresa():
    empresa = uuid.uuid4()
    carga = leer_token(crear_token(7, "empleado", empresa))
    assert carga["sub"] == "7" and carga["rol"] == "empleado"
    assert carga["empresa_id"] == str(empresa)


def test_token_firmado_con_otra_clave_es_rechazado():
    falso = jwt.encode({"sub": "1", "rol": "admin", "empresa_id": str(uuid.uuid4())},
                       "clave-del-atacante-de-32-caracteres!", algorithm="HS256")
    with pytest.raises(jwt.PyJWTError):
        leer_token(falso)


# ------------------------------------------------------------------ Máquina de estados
def test_transiciones_cubren_todos_los_estados():
    assert set(catalogo.TRANSICIONES) == set(catalogo.ESTADOS)
    for destinos in catalogo.TRANSICIONES.values():
        assert destinos <= set(catalogo.ESTADOS)
    assert catalogo.TRANSICIONES["cerrada"] == frozenset()
    assert catalogo.TRANSICIONES["trasladada"] == frozenset()


@pytest.mark.parametrize("actual, nuevo", [
    ("radicada", "respondida"),      # no se responde sin gestionar
    ("radicada", "cerrada"),
    ("en_area", "en_revision"),
    ("esperando_ciudadano", "respondida"),
    ("cerrada", "en_gestion"),       # estado final
    ("trasladada", "en_area"),       # estado final
    ("en_gestion", "en_gestion"),    # mismo estado
])
def test_transiciones_invalidas_dan_409(actual, nuevo):
    pytest.importorskip("fastapi")
    from fastapi import HTTPException

    from app.services.flujo import validar_transicion

    with pytest.raises(HTTPException) as e:
        validar_transicion(actual, nuevo)
    assert e.value.status_code == 409


@pytest.mark.parametrize("actual, nuevo", [
    ("radicada", "en_area"), ("en_area", "asignada"), ("asignada", "en_gestion"),
    ("en_gestion", "esperando_ciudadano"), ("esperando_ciudadano", "en_gestion"),
    ("en_gestion", "en_revision"), ("en_revision", "respondida"), ("respondida", "cerrada"),
    ("respondida", "en_gestion"), ("en_gestion", "trasladada"),
])
def test_transiciones_validas(actual, nuevo):
    pytest.importorskip("fastapi")
    from app.services.flujo import validar_transicion

    validar_transicion(actual, nuevo)  # no lanza


def test_estado_desconocido_da_422():
    pytest.importorskip("fastapi")
    from fastapi import HTTPException

    from app.services.flujo import validar_transicion

    with pytest.raises(HTTPException) as e:
        validar_transicion("radicada", "abierto")
    assert e.value.status_code == 422
