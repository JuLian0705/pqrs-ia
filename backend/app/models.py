"""Modelos SQLAlchemy sobre el esquema multiempresa `valdren` (PostgreSQL).

Las tablas las crea sql/valdren_todo_en_uno.sql: NO se usa create_all().

Para que las rutas actuales sigan funcionando mientras se migran, se
conservan estos nombres viejos como alias:
    Pqrs.cliente_id / Pqrs.cliente   -> ciudadano_id / ciudadano
    Pqrs.resuelto_en                 -> respondida_en
    Pqrs.tipo                        -> sigue recibiendo 'P','Q','R','S' (se guarda 'peticion', ...)
    Pqrs.justificacion, modelo_ia,   -> lectura desde la última clasificación
         duracion_ia_ms, error_ia
    Usuario.rol                      -> 'admin' | 'empleado' | 'cliente' (calculado de usuario_roles)
    Usuario.area_id / Usuario.area   -> área de su rol de gestor o jefe
    HistorialPqrs.visible_cliente    -> visible_ciudadano

Lo que SÍ cambia (ver README, sección "Cambios en rutas"):
    - Pqrs.estado usa el flujo nuevo ('radicada', 'en_area', 'en_gestion', ...).
    - La categoría es Pqrs.categoria_id (FK); Pqrs.categoria devuelve el código, solo lectura.
    - Radicado y fecha de vencimiento los pone la base al insertar.
    - El resultado de la IA se guarda en Clasificacion.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, FetchedValue, ForeignKey, Integer,
    Numeric, SmallInteger, String, Text, text,
)
from sqlalchemy.dialects.postgresql import ENUM, INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym
from sqlalchemy.types import TypeDecorator

from app.database import Base

S = "valdren"


def _enum(nombre: str, *valores: str) -> ENUM:
    return ENUM(*valores, name=nombre, schema=S, create_type=False)


TipoPqrsEnum = _enum("tipo_pqrs", "peticion", "queja", "reclamo", "sugerencia", "denuncia", "felicitacion")
PrioridadEnum = _enum("prioridad_pqrs", "critica", "alta", "media", "baja")
CanalEnum = _enum("canal_pqrs", "web", "correo", "whatsapp", "telefono", "presencial", "widget", "api")
EstadoPqrsEnum = _enum("estado_pqrs", "radicada", "en_area", "asignada", "en_gestion", "esperando_ciudadano",
                       "en_revision", "respondida", "cerrada", "trasladada")
EstadoIaEnum = _enum("estado_ia", "pendiente", "procesando", "completada", "fallida", "omitida")
OrigenEnum = _enum("origen_clasif", "ia", "reglas", "humano")
RolEnum = _enum("rol_empresa", "admin_empresa", "coordinador", "jefe_area", "gestor", "revisor", "auditor",
                "ciudadano")
TipoUsuarioEnum = _enum("tipo_usuario", "interno", "ciudadano")
EstadoRespuestaEnum = _enum("estado_respuesta", "borrador", "en_revision", "aprobada", "rechazada", "enviada")
EstadoEmpresaEnum = _enum("estado_empresa", "prospecto", "demo", "piloto", "activa", "suspendida", "cancelada")


class TipoLetra(TypeDecorator):
    """Compatibilidad: el código usa 'P','Q','R','S','D','F'; la base guarda el nombre completo."""

    impl = TipoPqrsEnum
    cache_ok = True
    A_BD = {"P": "peticion", "Q": "queja", "R": "reclamo", "S": "sugerencia", "D": "denuncia", "F": "felicitacion"}
    A_LETRA = {v: k for k, v in A_BD.items()}

    def process_bind_param(self, valor, dialect):
        if valor is None:
            return None
        return self.A_BD.get(valor, valor)  # acepta 'R' o 'reclamo'

    def process_result_value(self, valor, dialect):
        return None if valor is None else self.A_LETRA.get(valor, valor)


def _empresa_actual():
    """empresa_id por defecto = la empresa fijada en la transacción (RLS)."""
    return mapped_column(UUID(as_uuid=True), ForeignKey(f"{S}.empresas.id"),
                         default=text("valdren.app_empresa_id()"), nullable=False)


ROLES_EMPLEADO = {"coordinador", "jefe_area", "gestor", "revisor", "auditor"}


# ---------------------------------------------------------------------------
# Plataforma
# ---------------------------------------------------------------------------
class Empresa(Base):
    __tablename__ = "empresas"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    nombre: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    sector: Mapped[str] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(EstadoEmpresaEnum)
    prefijo_radicado: Mapped[str] = mapped_column(Text)
    zona_horaria: Mapped[str] = mapped_column(Text)
    marca: Mapped[dict] = mapped_column(JSONB)
    configuracion: Mapped[dict] = mapped_column(JSONB)


# ---------------------------------------------------------------------------
# Organización
# ---------------------------------------------------------------------------
class Area(Base):
    __tablename__ = "areas"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    codigo: Mapped[str] = mapped_column(Text)
    nombre: Mapped[str] = mapped_column(Text)
    jefe_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    estrategia: Mapped[str] = mapped_column(String, server_default=FetchedValue())
    horas_para_escalar: Mapped[int] = mapped_column(Integer, server_default=FetchedValue())
    activo: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    tipo: Mapped[str] = mapped_column(TipoUsuarioEnum, default="ciudadano")
    nombre: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)
    documento: Mapped[str | None] = mapped_column(Text)
    telefono: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str | None] = mapped_column(Text)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    ultimo_acceso: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())

    roles: Mapped[list[UsuarioRol]] = relationship(
        back_populates="usuario", lazy="selectin", cascade="all, delete-orphan")

    # ----- compatibilidad con el código anterior -----
    @property
    def nombres_roles(self) -> set[str]:
        return {r.rol for r in self.roles}

    def tiene_rol(self, *roles: str) -> bool:
        return bool(self.nombres_roles & set(roles))

    @property
    def rol(self) -> str:
        nombres = self.nombres_roles
        if "admin_empresa" in nombres:
            return "admin"
        if nombres & ROLES_EMPLEADO:
            return "empleado"
        return "cliente"

    @rol.setter
    def rol(self, valor: str) -> None:
        """Permite el código viejo:  Usuario(..., rol='cliente')."""
        nuevo = {"cliente": "ciudadano", "admin": "admin_empresa", "empleado": "gestor"}.get(valor, valor)
        self.tipo = "ciudadano" if nuevo == "ciudadano" else "interno"
        if nuevo not in self.nombres_roles:
            self.roles.append(UsuarioRol(rol=nuevo, area_id=getattr(self, "_area_pendiente", None)))

    @property
    def area_id(self) -> int | None:
        return next((r.area_id for r in self.roles if r.area_id is not None), None)

    @area_id.setter
    def area_id(self, valor: int | None) -> None:
        self._area_pendiente = valor
        for r in self.roles:
            if r.rol in ("gestor", "jefe_area"):
                r.area_id = valor

    @property
    def area(self) -> Area | None:
        return next((r.area for r in self.roles if r.area is not None), None)


class UsuarioRol(Base):
    __tablename__ = "usuario_roles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    usuario_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    rol: Mapped[str] = mapped_column(RolEnum)
    area_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.areas.id"))

    usuario: Mapped[Usuario] = relationship(back_populates="roles")
    area: Mapped[Area | None] = relationship(lazy="selectin")


class Consentimiento(Base):
    """Autorización de tratamiento de datos (Ley 1581 de 2012)."""

    __tablename__ = "consentimientos"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    usuario_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    version_politica: Mapped[str] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    aceptado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())


# ---------------------------------------------------------------------------
# Taxonomía
# ---------------------------------------------------------------------------
class Categoria(Base):
    __tablename__ = "categorias"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    codigo: Mapped[str] = mapped_column(Text)
    nombre: Mapped[str] = mapped_column(Text)
    descripcion_ia: Mapped[str | None] = mapped_column(Text)
    area_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.areas.id"))
    activo: Mapped[bool] = mapped_column(Boolean, server_default=FetchedValue())

    area: Mapped[Area | None] = relationship()


# ---------------------------------------------------------------------------
# PQRS
# ---------------------------------------------------------------------------
class Pqrs(Base):
    __tablename__ = "pqrs"
    __mapper_args__ = {"eager_defaults": True}  # trae radicado y vencimiento al insertar

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    radicado: Mapped[str] = mapped_column(Text, server_default=FetchedValue())
    asunto: Mapped[str] = mapped_column(Text)
    descripcion: Mapped[str] = mapped_column(Text)
    canal: Mapped[str] = mapped_column(CanalEnum, default="web")
    ciudadano_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    datos_extra: Mapped[dict] = mapped_column(JSONB, server_default=FetchedValue())

    # Clasificación vigente
    tipo: Mapped[str | None] = mapped_column(TipoLetra)
    categoria_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.categorias.id"))
    prioridad: Mapped[str | None] = mapped_column(PrioridadEnum)
    resumen: Mapped[str | None] = mapped_column(Text)
    clasificado_por: Mapped[str | None] = mapped_column(OrigenEnum)
    estado_ia: Mapped[str] = mapped_column(EstadoIaEnum, default="pendiente")
    intentos_ia: Mapped[int] = mapped_column(SmallInteger, default=0)

    # Flujo
    estado: Mapped[str] = mapped_column(EstadoPqrsEnum, default="radicada")
    area_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.areas.id"))
    asignado_a_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))

    # Plazos
    fecha_vencimiento: Mapped[date] = mapped_column(Date, server_default=FetchedValue())
    vencimiento_original: Mapped[date] = mapped_column(Date, server_default=FetchedValue())
    prorrogada: Mapped[bool] = mapped_column(Boolean, default=False)
    suspendida_desde: Mapped[date | None] = mapped_column(Date)

    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue(),
                                                     server_onupdate=FetchedValue())
    respondida_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cerrada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ciudadano: Mapped[Usuario] = relationship(foreign_keys=[ciudadano_id])
    asignado_a: Mapped[Usuario | None] = relationship(foreign_keys=[asignado_a_id])
    area: Mapped[Area | None] = relationship()
    categoria_rel: Mapped[Categoria | None] = relationship()
    historial: Mapped[list[HistorialPqrs]] = relationship(back_populates="pqrs", order_by="HistorialPqrs.id")
    clasificaciones: Mapped[list[Clasificacion]] = relationship(
        back_populates="pqrs", order_by="Clasificacion.id")
    respuestas: Mapped[list[Respuesta]] = relationship(back_populates="pqrs", order_by="Respuesta.id")

    # ----- compatibilidad con el código anterior -----
    cliente_id = synonym("ciudadano_id")
    cliente = synonym("ciudadano")
    resuelto_en = synonym("respondida_en")

    @property
    def categoria(self) -> str | None:
        return self.categoria_rel.codigo if self.categoria_rel else None

    @property
    def ultima_clasificacion(self) -> Clasificacion | None:
        return next((c for c in reversed(self.clasificaciones) if c.error is None), None)

    @property
    def justificacion(self) -> str | None:
        c = self.ultima_clasificacion
        return c.justificacion if c else None

    @property
    def modelo_ia(self) -> str | None:
        c = self.ultima_clasificacion
        return c.modelo if c else None

    @property
    def duracion_ia_ms(self) -> int | None:
        c = self.ultima_clasificacion
        return c.duracion_ms if c else None

    @property
    def error_ia(self) -> str | None:
        ultima = self.clasificaciones[-1] if self.clasificaciones else None
        return ultima.error if ultima else None


class Clasificacion(Base):
    """Cada intento de la IA, de las reglas o una corrección humana."""

    __tablename__ = "clasificaciones"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    pqrs_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.pqrs.id"))
    origen: Mapped[str] = mapped_column(OrigenEnum)
    modelo: Mapped[str | None] = mapped_column(Text)
    tipo: Mapped[str | None] = mapped_column(TipoLetra)
    categoria_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.categorias.id"))
    prioridad: Mapped[str | None] = mapped_column(PrioridadEnum)
    resumen: Mapped[str | None] = mapped_column(Text)
    justificacion: Mapped[str | None] = mapped_column(Text)
    confianza: Mapped[float | None] = mapped_column(Numeric(4, 3))
    duracion_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    respuesta_cruda: Mapped[dict | None] = mapped_column(JSONB)
    usuario_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())

    pqrs: Mapped[Pqrs] = relationship(back_populates="clasificaciones")


class Respuesta(Base):
    __tablename__ = "respuestas"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    pqrs_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.pqrs.id"))
    autor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    cuerpo: Mapped[str] = mapped_column(Text)
    es_nota_interna: Mapped[bool] = mapped_column(Boolean, default=False)
    estado: Mapped[str] = mapped_column(EstadoRespuestaEnum, default="borrador")
    generada_por_ia: Mapped[bool] = mapped_column(Boolean, default=False)
    revisor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    revisada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enviada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())

    pqrs: Mapped[Pqrs] = relationship(back_populates="respuestas")
    autor: Mapped[Usuario] = relationship(foreign_keys=[autor_id])


class HistorialPqrs(Base):
    """Trazabilidad: solo inserción (la base rechaza UPDATE y DELETE)."""

    __tablename__ = "historial_pqrs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    pqrs_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f"{S}.pqrs.id"))
    usuario_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(f"{S}.usuarios.id"))
    evento: Mapped[str] = mapped_column(Text)
    detalle: Mapped[str] = mapped_column(Text, default="")
    estado_anterior: Mapped[str | None] = mapped_column(EstadoPqrsEnum)
    estado_nuevo: Mapped[str | None] = mapped_column(EstadoPqrsEnum)
    visible_ciudadano: Mapped[bool] = mapped_column(Boolean, default=False)
    datos: Mapped[dict] = mapped_column(JSONB, server_default=FetchedValue())
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())

    pqrs: Mapped[Pqrs] = relationship(back_populates="historial")
    usuario: Mapped[Usuario | None] = relationship()

    visible_cliente = synonym("visible_ciudadano")


class Auditoria(Base):
    __tablename__ = "auditoria"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    empresa_id: Mapped[uuid.UUID] = _empresa_actual()
    usuario_id: Mapped[int | None] = mapped_column(BigInteger)
    accion: Mapped[str] = mapped_column(Text)
    entidad: Mapped[str] = mapped_column(Text)
    entidad_id: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())