"""Punto de entrada de la API del Sistema Inteligente de Gestión de PQRS."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.config import settings
from app.deps import DB
from app.models import Area
from app.routers import asistente_ai, auth, gestion, plataforma, pqrs
from app.schemas import EstadoCatalogoOut
from app.services import catalogo, taxonomia
from app.services.clasificador import ollama_disponible, precalentar_modelo

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Esquema multiempresa: las tablas, las áreas, las categorías y los datos demo
    # los crean db/sql/valdren_todo_en_uno.sql y db/scripts/cargar_demo.py, no la API.

    # Carga el modelo de IA en segundo plano: la API arranca de inmediato y
    # la primera PQRS ya no espera los segundos de carga del modelo.
    if settings.ia_habilitada and settings.precalentar_modelo:
        threading.Thread(target=precalentar_modelo, name="precalentar-ia", daemon=True).start()
    yield


app = FastAPI(
    title=settings.app_nombre,
    version=settings.app_version,
    description=(
        "API del prototipo funcional. Radica PQRS, las clasifica con Llama (vía Ollama) "
        "y permite gestionarlas con trazabilidad completa."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origenes,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(pqrs.router)
app.include_router(gestion.router)
app.include_router(asistente_ai.router)
app.include_router(plataforma.router)  # consola de Valcode: sesión y tokens propios


@app.get("/api/salud", tags=["Sistema"])
def salud() -> dict:
    """Estado del backend y de la conexión con el modelo de IA."""
    disponible, modelos = ollama_disponible() if settings.ia_habilitada else (False, [])
    return {
        "estado": "ok",
        "version": settings.app_version,
        "ia": {
            "habilitada": settings.ia_habilitada,
            "ollama_disponible": disponible,
            "modelo": settings.ollama_modelo,
            "modelo_descargado": any(m in (settings.ollama_modelo, f"{settings.ollama_modelo}:latest")
                                     for m in modelos),
        },
    }


@app.get("/api/catalogo", tags=["Sistema"])
def catalogo_publico(db: DB) -> dict:
    """Listas que usan los formularios y filtros del frontend.
    Categorías y áreas son las de la empresa de la petición."""
    return {
        "tipos": catalogo.TIPOS,
        "categorias": {c.codigo: c.nombre for c in taxonomia.categorias_activas(db)},
        "prioridades": catalogo.PRIORIDADES,
        "estados": catalogo.ESTADOS,
        "semaforos": catalogo.SEMAFOROS,
        "areas": [{"id": a.id, "codigo": a.codigo, "nombre": a.nombre}
                  for a in db.scalars(select(Area).where(Area.activo.is_(True)).order_by(Area.nombre)).all()],
    }


@app.get("/api/catalogos/estados", response_model=list[EstadoCatalogoOut], tags=["Sistema"])
def catalogo_estados() -> list[dict]:
    """Estados del flujo de una PQRS, en orden, con su etiqueta en español y a qué estados puede pasar."""
    return [
        {"codigo": codigo, "etiqueta": etiqueta, "final": codigo in catalogo.ESTADOS_FINALES,
         "siguientes": [e for e in catalogo.ESTADOS if e in catalogo.TRANSICIONES[codigo]]}
        for codigo, etiqueta in catalogo.ESTADOS.items()
    ]