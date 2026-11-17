"""Categorías y áreas de la empresa actual (tablas `categorias` y `areas`).

Las consultas pasan por RLS: solo devuelven filas de la empresa fijada en la
sesión, así que aquí nunca se filtra por empresa_id a mano.
"""
from __future__ import annotations

from sqlalchemy import column, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session
from sqlalchemy.types import Text

from app.models import Categoria
from app.services.clasificador import CategoriaPermitida

# models.Categoria no mapea palabras_clave (text[]); se lee como columna suelta.
_palabras_clave = column("palabras_clave", ARRAY(Text))


def categorias_activas(db: Session) -> list[Categoria]:
    return list(db.scalars(select(Categoria).where(Categoria.activo.is_(True)).order_by(Categoria.id)).all())


def categoria_por_codigo(db: Session, codigo: str) -> Categoria | None:
    return db.scalar(select(Categoria).where(Categoria.codigo == codigo, Categoria.activo.is_(True)))


def categorias_para_clasificador(db: Session) -> list[CategoriaPermitida]:
    """Lo que necesita el clasificador: código, nombre, descripción para el prompt y palabras clave."""
    filas = db.execute(
        select(Categoria.codigo, Categoria.nombre, Categoria.descripcion_ia, _palabras_clave)
        .select_from(Categoria)
        .where(Categoria.activo.is_(True))
        .order_by(Categoria.id)
    ).all()
    return [
        CategoriaPermitida(codigo=f.codigo, nombre=f.nombre, descripcion=f.descripcion_ia,
                           palabras_clave=tuple(f.palabras_clave or ()))
        for f in filas
    ]
