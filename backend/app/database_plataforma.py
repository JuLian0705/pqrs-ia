"""Conexión de la consola de Valcode (usuario valdren_plataforma).

Ese usuario se salta el Row Level Security: ve TODAS las empresas. Por eso:
  - Solo la usan los routers de /api/plataforma (dependencia get_db_plataforma).
  - Nunca se mezcla con get_db() de las empresas: engine, sesiones y modelos
    (app/models_plataforma.py) son propios.
  - Las rutas de plataforma solo devuelven conteos y configuración, nunca
    asuntos, descripciones ni datos de ciudadanos.

Si DATABASE_URL_PLATAFORMA no está definida, la consola queda apagada (503).
"""
from __future__ import annotations

from collections.abc import Iterator
from functools import cache

from fastapi import HTTPException, status
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import settings


def consola_configurada() -> bool:
    return bool(settings.database_url_plataforma)


@cache
def engine_plataforma() -> Engine:
    if not consola_configurada():
        raise RuntimeError("Define DATABASE_URL_PLATAFORMA (usuario valdren_plataforma) para usar la consola")
    return create_engine(
        settings.database_url_plataforma,
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
        connect_args={"options": "-c search_path=valdren,public -c timezone=UTC"},
    )


def sesion_plataforma() -> Session:
    return Session(bind=engine_plataforma(), autoflush=False, expire_on_commit=False)


def get_db_plataforma() -> Iterator[Session]:
    if not consola_configurada():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "La consola de plataforma no está configurada")
    db = sesion_plataforma()
    try:
        yield db
    finally:
        db.close()
