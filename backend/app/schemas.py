"""Contratos de entrada y salida de la API (validados con Pydantic)."""
from __future__ import annotations
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, PlainSerializer, field_validator


def _iso_utc(valor: datetime) -> str:
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=timezone.utc)
    return valor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


# Las marcas de tiempo (timestamptz) se exponen en UTC con "Z" para que el
# navegador las convierta bien a la hora de Colombia. fecha_vencimiento es una
# fecha sin hora ("2026-12-07").
FechaUTC = Annotated[datetime, PlainSerializer(_iso_utc, return_type=str)]

EstadoLit = Literal[
    "radicada", "en_area", "asignada", "en_gestion", "esperando_ciudadano",
    "en_revision", "respondida", "cerrada", "trasladada",
]
TipoLit = Literal["P", "Q", "R", "S"]
PrioridadLit = Literal["baja", "media", "alta", "critica"]
SemaforoLit = Literal["a_tiempo", "por_vencer", "vencida"]
# Las categorías son de cada empresa (tabla categorias): se valida el formato aquí y la existencia en el servicio.
CodigoCategoria = Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[a-z0-9_]+$")]


class _Base(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _limpiar(v: object) -> object:
    return " ".join(v.split()) if isinstance(v, str) else v


# ---------------------------------------------------------------- Autenticación
class RegistroIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("nombre", mode="before")
    @classmethod
    def _nombre(cls, v: object) -> object:
        return _limpiar(v)

    @field_validator("password")
    @classmethod
    def _password_segura(cls, v: str) -> str:
        if not any(c.isalpha() for c in v) or not any(c.isdigit() for c in v):
            raise ValueError("La contraseña debe tener letras y números")
        return v


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=128)


class AreaOut(_Base):
    id: int
    codigo: str
    nombre: str


class UsuarioOut(_Base):
    id: int
    nombre: str
    email: str
    rol: str
    area: AreaOut | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    usuario: UsuarioOut


# ---------------------------------------------------------------- PQRS
class PqrsCrear(BaseModel):
    asunto: str = Field(min_length=5, max_length=150)
    descripcion: str = Field(min_length=20, max_length=4000)

    @field_validator("asunto", mode="before")
    @classmethod
    def _asunto(cls, v: object) -> object:
        return _limpiar(v)

    @field_validator("descripcion", mode="before")
    @classmethod
    def _descripcion(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class HistorialOut(BaseModel):
    id: int
    evento: str
    detalle: str
    estado_anterior: str | None = None
    estado_nuevo: str | None = None
    visible_cliente: bool
    autor: str
    creado_en: FechaUTC


class PqrsClienteOut(BaseModel):
    """Lo que ve el ciudadano: sin prioridad ni datos internos."""

    id: int
    radicado: str
    asunto: str
    descripcion: str
    tipo: str | None
    tipo_nombre: str | None
    area_nombre: str | None
    estado: EstadoLit
    estado_nombre: str
    estado_ia: str
    fecha_vencimiento: date
    dias_habiles_restantes: int | None  # None cuando el caso ya está respondido, cerrado o trasladado
    semaforo: SemaforoLit | None
    creado_en: FechaUTC
    actualizado_en: FechaUTC
    resuelto_en: FechaUTC | None
    historial: list[HistorialOut] = []


class PqrsListaOut(BaseModel):
    """Fila de la bandeja de gestión."""

    id: int
    radicado: str
    asunto: str
    tipo: str | None
    categoria: str | None
    categoria_nombre: str | None
    prioridad: str | None
    estado: EstadoLit
    estado_nombre: str
    estado_ia: str
    clasificado_por: str | None
    area_nombre: str | None
    cliente_nombre: str
    asignado_a_nombre: str | None
    fecha_vencimiento: date
    dias_habiles_restantes: int | None
    semaforo: SemaforoLit | None
    vencida: bool
    creado_en: FechaUTC


class PqrsDetalleOut(PqrsListaOut):
    descripcion: str
    resumen: str | None
    justificacion: str | None
    modelo_ia: str | None
    duracion_ia_ms: int | None
    error_ia: str | None
    area_id: int | None
    categoria_id: int | None
    asignado_a_id: int | None
    cliente_email: str
    actualizado_en: FechaUTC
    resuelto_en: FechaUTC | None
    cerrada_en: FechaUTC | None
    historial: list[HistorialOut] = []


class CambioEstadoIn(BaseModel):
    estado: EstadoLit
    comentario: str | None = Field(default=None, max_length=3000)


class EstadoCatalogoOut(BaseModel):
    codigo: EstadoLit
    etiqueta: str
    final: bool
    siguientes: list[EstadoLit]


class ComentarioIn(BaseModel):
    mensaje: str = Field(min_length=2, max_length=3000)
    visible_cliente: bool = True


class AsignacionIn(BaseModel):
    usuario_id: int = Field(gt=0)


class ReclasificacionIn(BaseModel):
    tipo: TipoLit
    categoria: CodigoCategoria
    prioridad: PrioridadLit
    motivo: str | None = Field(default=None, max_length=500)
