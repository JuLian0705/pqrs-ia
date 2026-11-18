"""Contratos de la consola de plataforma.

Privacidad: ninguna salida incluye asuntos, descripciones ni datos de
ciudadanos. Solo conteos y configuración de cada empresa.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.models_plataforma import ESTADOS_EMPRESA
from app.plantillas_sector import PLANTILLAS
from app.schemas import FechaUTC

EstadoEmpresaLit = Literal["prospecto", "demo", "piloto", "activa", "suspendida", "cancelada"]
assert set(EstadoEmpresaLit.__args__) == set(ESTADOS_EMPRESA)
SectorLit = Literal["general", "salud", "propiedad_horizontal", "servicios_publicos"]
assert set(SectorLit.__args__) == set(PLANTILLAS)

# Mismo formato que el CHECK de empresas.slug (es el subdominio).
Slug = Annotated[str, Field(pattern=r"^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$")]
# Subdominios que no se pueden dar a una empresa.
SLUGS_RESERVADOS = frozenset({"www", "api", "app", "admin", "plataforma", "consola", "valdren", "valcode",
                              "mail", "correo", "static", "soporte", "status"})


class _Base(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- Autenticación
class LoginPlataformaIn(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=128)


class OperadorOut(_Base):
    id: int
    nombre: str
    email: str
    activo: bool
    creado_en: FechaUTC


class TokenPlataformaOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    operador: OperadorOut


class OperadorCrearIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=120)
    email: EmailStr


class OperadorEditarIn(BaseModel):
    activo: bool


class OperadorCreadoOut(BaseModel):
    operador: OperadorOut
    password_temporal: str  # se muestra UNA sola vez


# ---------------------------------------------------------------- Empresas
class PlanResumenOut(_Base):
    id: int
    codigo: str
    nombre: str


class EmpresaOut(_Base):
    id: uuid.UUID
    nombre: str
    nit: str | None
    slug: str
    subdominio: str
    sector: str
    estado: EstadoEmpresaLit
    plan_id: int | None
    plan: PlanResumenOut | None
    piloto_hasta: date | None
    prefijo_radicado: str
    zona_horaria: str
    pais: str
    creado_en: FechaUTC
    actualizado_en: FechaUTC


class ConteosEmpresa(BaseModel):
    usuarios_internos: int
    ciudadanos: int
    areas: int
    categorias: int
    pqrs_total: int
    pqrs_abiertas: int
    pqrs_mes: int
    clasificaciones_fallidas_mes: int


class UsoMesOut(BaseModel):
    mes: date
    pqrs_radicadas: int
    pqrs_whatsapp: int
    clasificaciones_ia: int
    limite_pqrs_mes: int | None
    uso_pct: float | None


class ModuloEmpresaOut(BaseModel):
    codigo: str
    nombre: str
    descripcion: str
    es_nucleo: bool
    incluido_en_plan: bool
    activo: bool                                       # efectivo hoy (vista modulos_efectivos)
    origen: Literal["nucleo", "plan", "excepcion"] | None  # por qué está activo o inactivo; None = no lo tiene
    excepcion_activo: bool | None                      # None = sin excepción: manda el plan
    hasta: date | None                                 # fin de la excepción


class EmpresaDetalleOut(EmpresaOut):
    conteos: ConteosEmpresa
    modulos: list[ModuloEmpresaOut]
    consumo_mes: UsoMesOut
    consumo_ultimos_meses: list[UsoMesOut]


class AdminInicialIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=120)
    email: EmailStr


class EmpresaCrearIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=150)
    slug: Slug
    nit: str | None = Field(default=None, pattern=r"^[0-9]{5,15}(-[0-9])?$")
    sector: SectorLit = "general"
    estado: Literal["prospecto", "demo", "piloto", "activa"] = "demo"
    piloto_hasta: date | None = None
    plan_id: int | None = Field(default=None, gt=0)
    prefijo_radicado: str = Field(default="PQRS", pattern=r"^[A-Z0-9]{2,8}$")
    zona_horaria: str = Field(default="America/Bogota", max_length=60)
    pais: str = Field(default="CO", pattern=r"^[A-Z]{2}$")
    admin: AdminInicialIn

    @field_validator("slug")
    @classmethod
    def _slug_libre(cls, v: str) -> str:
        if v in SLUGS_RESERVADOS:
            raise ValueError(f"'{v}' es un subdominio reservado")
        return v

    @model_validator(mode="after")
    def _piloto_con_fecha(self) -> EmpresaCrearIn:
        if self.estado == "piloto" and self.piloto_hasta is None:
            raise ValueError("Una empresa en piloto necesita piloto_hasta")
        return self


class AdminCreadoOut(BaseModel):
    nombre: str
    email: str
    password_temporal: str  # se muestra UNA sola vez


class EmpresaCreadaOut(BaseModel):
    empresa: EmpresaOut
    subdominio: str
    plantilla: SectorLit
    areas: int
    categorias: int
    politicas_plazo: int
    admin: AdminCreadoOut


class EmpresaEditarIn(BaseModel):
    """Solo se envían los campos que cambian. plan_id y piloto_hasta aceptan null para quitarlos."""

    estado: EstadoEmpresaLit | None = None
    plan_id: int | None = Field(default=None, gt=0)
    piloto_hasta: date | None = None

    @model_validator(mode="after")
    def _estado_no_nulo(self) -> EmpresaEditarIn:
        if "estado" in self.model_fields_set and self.estado is None:
            raise ValueError("estado no puede ser null")
        if not self.model_fields_set:
            raise ValueError("No hay cambios")
        return self


# ---------------------------------------------------------------- Módulos
class ModuloOut(BaseModel):
    codigo: str
    nombre: str
    descripcion: str
    es_nucleo: bool
    planes: list[str]          # códigos de los planes que lo incluyen
    empresas_con_excepcion: int


class ModuloEmpresaIn(BaseModel):
    activo: bool
    hasta: date | None = None


# ---------------------------------------------------------------- Consumo
class ConsumoOut(BaseModel):
    empresa_id: uuid.UUID
    empresa: str
    slug: str
    plan: str | None
    mes: date
    pqrs_radicadas: int
    pqrs_whatsapp: int
    clasificaciones_ia: int
    limite_pqrs_mes: int | None
    uso_pct: float | None


# ---------------------------------------------------------------- Planes y festivos
class PlanOut(_Base):
    id: int
    codigo: str
    nombre: str
    precio_mensual_cop: Decimal
    limite_pqrs_mes: int | None
    limite_usuarios: int | None
    activo: bool
    modulos: list[str]
    empresas: int


class PlanEditarIn(BaseModel):
    """Solo se envían los campos que cambian. Los límites aceptan null (= sin límite)."""

    nombre: str | None = Field(default=None, min_length=2, max_length=60)
    precio_mensual_cop: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=0)
    limite_pqrs_mes: int | None = Field(default=None, gt=0)
    limite_usuarios: int | None = Field(default=None, gt=0)
    activo: bool | None = None
    modulos: list[str] | None = None  # reemplaza la lista completa de módulos del plan

    @model_validator(mode="after")
    def _sin_nulos_obligatorios(self) -> PlanEditarIn:
        for campo in ("nombre", "precio_mensual_cop", "activo", "modulos"):
            if campo in self.model_fields_set and getattr(self, campo) is None:
                raise ValueError(f"{campo} no puede ser null")
        if not self.model_fields_set:
            raise ValueError("No hay cambios")
        return self


class FestivoOut(_Base):
    pais: str
    fecha: date
    nombre: str


class FestivoIn(BaseModel):
    nombre: str = Field(min_length=3, max_length=120)


class FestivoCrearIn(FestivoIn):
    pais: str = Field(default="CO", pattern=r"^[A-Z]{2}$")
    fecha: date


# ---------------------------------------------------------------- Inicio
class PilotoOut(BaseModel):
    id: uuid.UUID
    nombre: str
    slug: str
    piloto_hasta: date


class InicioOut(BaseModel):
    empresas_total: int
    empresas_por_estado: dict[str, int]
    pilotos_por_vencer: list[PilotoOut]   # vencen hoy o en los próximos 7 días
    pilotos_vencidos: list[PilotoOut]
    pqrs_mes: int
    clasificaciones_ia_mes: int
    clasificaciones_fallidas_mes: int
    pqrs_con_ia_fallida: int              # PQRS que hoy tienen estado_ia = fallida
