"""Dependencias de la consola de plataforma: sesión propia y operador autenticado.

Nunca usa get_db() de las empresas ni acepta tokens de empresa.
"""
from __future__ import annotations

from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database_plataforma import get_db_plataforma
from app.models_plataforma import OperadorPlataforma
from app.security import TOKEN_PLATAFORMA, leer_token

_bearer = HTTPBearer(auto_error=False)

DBPlataforma = Annotated[Session, Depends(get_db_plataforma)]


def _no_autenticado(detalle: str = "Sesión de plataforma inválida o expirada") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detalle, headers={"WWW-Authenticate": "Bearer"})


def get_operador_actual(
    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: DBPlataforma,
) -> OperadorPlataforma:
    if credenciales is None:
        raise _no_autenticado("Debes iniciar sesión en la consola")
    try:
        carga = leer_token(credenciales.credentials)
    except jwt.PyJWTError:
        raise _no_autenticado() from None
    # Se valida el tipo ANTES de tocar la base: un token de empresa nunca llega a consultar operadores.
    if carga.get("tipo") != TOKEN_PLATAFORMA or "empresa_id" in carga:
        raise _no_autenticado("Este token no es de la consola de plataforma")
    try:
        operador = db.get(OperadorPlataforma, int(carga["sub"]))
    except (KeyError, ValueError):
        raise _no_autenticado() from None
    if operador is None or not operador.activo:
        raise _no_autenticado()
    return operador


Operador = Annotated[OperadorPlataforma, Depends(get_operador_actual)]
