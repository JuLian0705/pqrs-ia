"""Conexión a PostgreSQL multiempresa (reemplaza la versión de SQLite).

Cada petición trabaja dentro de UNA empresa. Al iniciar cada transacción se
ejecuta  set_config('app.empresa_id', <uuid>, true)  y el Row Level Security
de PostgreSQL deja ver solo las filas de esa empresa.

¿Cómo se sabe la empresa?
  1. Encabezado  X-Empresa: acme            (útil en desarrollo y pruebas)
  2. Subdominio  acme.valdren.ai            (si DOMINIO_BASE=valdren.ai)
  3. EMPRESA_POR_DEFECTO (demo)             (localhost, túneles de VS Code)

Las rutas siguen usando  db: Session = Depends(get_db)  como antes.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, Request, status
from sqlalchemy import MetaData, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

if settings.database_url.startswith("sqlite"):
    raise RuntimeError(
        "El esquema multiempresa necesita PostgreSQL. Cambia DATABASE_URL a "
        "postgresql+psycopg://valdren_app:app_dev_cambiar@localhost:5432/valdren"
    )

EMPRESA_POR_DEFECTO = os.getenv("EMPRESA_POR_DEFECTO", "demo").lower()
DOMINIO_BASE = os.getenv("DOMINIO_BASE", "").lower()  # ej. valdren.ai

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    connect_args={"options": "-c search_path=valdren,public -c timezone=UTC"},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    metadata = MetaData(schema="valdren")


def ahora_utc() -> datetime:
    """Fecha y hora UTC con zona (las columnas nuevas son timestamptz)."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Empresa de cada transacción
# ---------------------------------------------------------------------------
@event.listens_for(Session, "after_begin")
def _fijar_empresa(session: Session, transaction, connection) -> None:
    empresa = session.info.get("empresa_id")
    if empresa is not None:
        connection.execute(text("SELECT set_config('app.empresa_id', :e, true)"), {"e": str(empresa)})


_empresas: dict[str, UUID] = {}


def empresa_por_slug(slug: str) -> UUID:
    """Resuelve el subdominio a la empresa (con caché en memoria)."""
    if slug not in _empresas:
        with SessionLocal() as db:
            fila = db.execute(text("SELECT id FROM valdren.empresa_por_slug(:s)"), {"s": slug}).first()
        if fila is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Empresa '{slug}' no encontrada o inactiva")
        _empresas[slug] = fila.id
    return _empresas[slug]


def slug_de_peticion(request: Request) -> str:
    cabecera = request.headers.get("x-empresa")
    if cabecera:
        return cabecera.strip().lower()
    host = (request.url.hostname or "").lower()
    if DOMINIO_BASE and host.endswith("." + DOMINIO_BASE):
        return host.removesuffix("." + DOMINIO_BASE).split(".")[-1]
    return EMPRESA_POR_DEFECTO


def sesion_para(empresa_id: UUID) -> Session:
    """Sesión atada a una empresa. Úsala en tareas en segundo plano
    (clasificador, correos, tareas programadas): ahí no hay petición."""
    return SessionLocal(info={"empresa_id": empresa_id})


def get_db(request: Request) -> Iterator[Session]:
    """Igual que antes para las rutas, pero ya filtrada por empresa."""
    empresa_id = empresa_por_slug(slug_de_peticion(request))
    request.state.empresa_id = empresa_id
    db = sesion_para(empresa_id)
    try:
        yield db
    finally:
        db.close()