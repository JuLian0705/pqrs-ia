from __future__ import annotations

import ipaddress

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from app.deps import DB, UsuarioActual
from app.models import Consentimiento, Usuario
from app.schemas import LoginIn, RegistroIn, TokenOut, UsuarioOut
from app.security import crear_token, hash_password, verificar_password

router = APIRouter(prefix="/api/auth", tags=["Autenticación"])

# Versión de la política de tratamiento de datos que acepta el ciudadano al registrarse (Ley 1581 de 2012).
VERSION_POLITICA_DATOS = "2026-11"


def _token(usuario: Usuario, request: Request) -> TokenOut:
    return TokenOut(
        access_token=crear_token(usuario.id, usuario.rol, request.state.empresa_id),
        usuario=UsuarioOut.model_validate(usuario),
    )


def _ip(request: Request) -> str | None:
    """IP del cliente si es una dirección válida (la columna es inet)."""
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


@router.post("/registro", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def registro(datos: RegistroIn, request: Request, db: DB) -> TokenOut:
    """Crea una cuenta de ciudadano (rol cliente) y deja la prueba del consentimiento de datos."""
    email = datos.email.lower()
    if db.scalar(select(Usuario).where(Usuario.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una cuenta con ese correo")
    usuario = Usuario(nombre=datos.nombre, email=email, password_hash=hash_password(datos.password), rol="cliente")
    db.add(usuario)
    db.flush()
    db.add(Consentimiento(
        usuario_id=usuario.id,
        version_politica=VERSION_POLITICA_DATOS,
        ip=_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:500] or None,
    ))
    db.commit()
    db.refresh(usuario)
    return _token(usuario, request)


@router.post("/login", response_model=TokenOut)
def login(datos: LoginIn, request: Request, db: DB) -> TokenOut:
    usuario = db.scalar(select(Usuario).where(Usuario.email == datos.email.strip().lower()))
    if (usuario is None or not usuario.activo or not usuario.password_hash
            or not verificar_password(datos.password, usuario.password_hash)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Correo o contraseña incorrectos")
    return _token(usuario, request)


@router.get("/me", response_model=UsuarioOut)
def yo(usuario: UsuarioActual) -> Usuario:
    return usuario
