"""Taxonomía de la empresa demo = plantilla del sector "general" (app/plantillas_sector.py).

En producción las categorías salen de la tabla `categorias` de cada empresa.
Este módulo existe para evaluar el clasificador sin base de datos
(evaluar_clasificador.py y las pruebas unitarias): el dataset etiquetado usa
estos códigos. También lo usa db/scripts/cargar_demo.py.
"""
from __future__ import annotations

from app.plantillas_sector import GENERAL
from app.services.clasificador import CategoriaPermitida

# codigo -> (nombre, descripcion_ia, palabras_clave, codigo de área)
CATEGORIAS: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    c.codigo: (c.nombre, c.descripcion_ia, c.palabras_clave, c.area) for c in GENERAL.categorias
}

AREAS: dict[str, str] = dict(GENERAL.areas)


def categorias_permitidas() -> list[CategoriaPermitida]:
    return [CategoriaPermitida(codigo=c.codigo, nombre=c.nombre, descripcion=c.descripcion_ia,
                               palabras_clave=c.palabras_clave)
            for c in GENERAL.categorias]
