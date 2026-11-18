"""Modelos de la consola de Valcode (tablas de plataforma del esquema valdren).

Base declarativa PROPIA: estos modelos no comparten metadatos con los de
app/models.py y solo se usan con la sesión de app/database_plataforma.py.
Las tablas las crea el SQL del esquema: no se usa create_all().
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CHAR, Column, Date, DateTime, FetchedValue, ForeignKey, Integer, MetaData,
    Numeric, SmallInteger, Table, Text,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

S = "valdren"

ESTADOS_EMPRESA = ("prospecto", "demo", "piloto", "activa", "suspendida", "cancelada")
# Estados en que la empresa puede usar el sistema (los mismos que acepta empresa_por_slug).
ESTADOS_OPERATIVOS = ("demo", "piloto", "activa")
EstadoEmpresaEnum = ENUM(*ESTADOS_EMPRESA, name="estado_empresa", schema=S, create_type=False)


class BasePlataforma(DeclarativeBase):
    metadata = MetaData(schema=S)


plan_modulos = Table(
    "plan_modulos", BasePlataforma.metadata,
    Column("plan_id", SmallInteger, ForeignKey(f"{S}.planes.id"), primary_key=True),
    Column("modulo_codigo", Text, ForeignKey(f"{S}.modulos.codigo"), primary_key=True),
)


class Modulo(BasePlataforma):
    __tablename__ = "modulos"

    codigo: Mapped[str] = mapped_column(Text, primary_key=True)
    nombre: Mapped[str] = mapped_column(Text)
    descripcion: Mapped[str] = mapped_column(Text)
    es_nucleo: Mapped[bool] = mapped_column(Boolean)


class Plan(BasePlataforma):
    __tablename__ = "planes"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    codigo: Mapped[str] = mapped_column(Text)
    nombre: Mapped[str] = mapped_column(Text)
    precio_mensual_cop: Mapped[Decimal] = mapped_column(Numeric(12, 0))
    limite_pqrs_mes: Mapped[int | None] = mapped_column(Integer)
    limite_usuarios: Mapped[int | None] = mapped_column(Integer)
    activo: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())

    modulos: Mapped[list[Modulo]] = relationship(secondary=plan_modulos, order_by=Modulo.codigo)


class EmpresaPlataforma(BasePlataforma):
    """La tabla empresas completa, vista desde la consola."""

    __tablename__ = "empresas"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nombre: Mapped[str] = mapped_column(Text)
    nit: Mapped[str | None] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    sector: Mapped[str] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(EstadoEmpresaEnum)
    plan_id: Mapped[int | None] = mapped_column(SmallInteger, ForeignKey(f"{S}.planes.id"))
    piloto_hasta: Mapped[date | None] = mapped_column(Date)
    prefijo_radicado: Mapped[str] = mapped_column(Text)
    zona_horaria: Mapped[str] = mapped_column(Text)
    pais: Mapped[str] = mapped_column(CHAR(2))
    marca: Mapped[dict] = mapped_column(JSONB, server_default=FetchedValue())
    configuracion: Mapped[dict] = mapped_column(JSONB, server_default=FetchedValue())
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue(),
                                                     server_onupdate=FetchedValue())

    plan: Mapped[Plan | None] = relationship(lazy="joined")


class EmpresaModulo(BasePlataforma):
    """Excepción al plan: activa o quita un módulo a una empresa (opcionalmente hasta una fecha)."""

    __tablename__ = "empresa_modulos"

    empresa_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey(f"{S}.empresas.id"),
                                                  primary_key=True)
    modulo_codigo: Mapped[str] = mapped_column(Text, ForeignKey(f"{S}.modulos.codigo"), primary_key=True)
    activo: Mapped[bool] = mapped_column(Boolean)
    hasta: Mapped[date | None] = mapped_column(Date)


class Festivo(BasePlataforma):
    __tablename__ = "festivos"

    pais: Mapped[str] = mapped_column(CHAR(2), primary_key=True)
    fecha: Mapped[date] = mapped_column(Date, primary_key=True)
    nombre: Mapped[str] = mapped_column(Text)


class OperadorPlataforma(BasePlataforma):
    """Personal de Valcode. Nunca comparte tabla ni sesión con los usuarios de las empresas."""

    __tablename__ = "operadores_plataforma"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nombre: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())


class UsoMensual(BasePlataforma):
    """Vista uso_mensual (solo lectura): medición para facturar."""

    __tablename__ = "uso_mensual"

    empresa_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    mes: Mapped[date] = mapped_column(Date, primary_key=True)
    pqrs_radicadas: Mapped[int] = mapped_column(BigInteger)
    pqrs_whatsapp: Mapped[int] = mapped_column(BigInteger)
    clasificaciones_ia: Mapped[int] = mapped_column(BigInteger)
