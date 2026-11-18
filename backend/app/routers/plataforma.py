"""Consola de Valcode: /api/plataforma.

- Sesión propia (valdren_plataforma) y tokens propios (tipo "plataforma").
- Solo conteos y configuración: nunca asuntos, descripciones ni datos de ciudadanos.
- Cada acción de un operador queda registrada (services/auditoria_plataforma.py).
"""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select

from app.deps_plataforma import DBPlataforma, Operador
from app.models_plataforma import OperadorPlataforma
from app.schemas_plataforma import (
    ConsumoOut,
    EmpresaCrearIn,
    EmpresaCreadaOut,
    EmpresaDetalleOut,
    EmpresaEditarIn,
    EmpresaOut,
    EstadoEmpresaLit,
    FestivoCrearIn,
    FestivoIn,
    FestivoOut,
    InicioOut,
    LoginPlataformaIn,
    ModuloEmpresaIn,
    ModuloOut,
    OperadorCrearIn,
    OperadorCreadoOut,
    OperadorEditarIn,
    OperadorOut,
    PlanEditarIn,
    PlanOut,
    SectorLit,
    TokenPlataformaOut,
)
from app.security import crear_token_plataforma, verificar_password
from app.services import plataforma as srv
from app.services.auditoria_plataforma import registrar_accion

router = APIRouter(prefix="/api/plataforma", tags=["Consola de plataforma (Valcode)"])


# ---------------------------------------------------------------- Autenticación
@router.post("/auth/login", response_model=TokenPlataformaOut)
def login(datos: LoginPlataformaIn, request: Request, db: DBPlataforma) -> dict:
    email = datos.email.strip().lower()
    op = db.scalar(select(OperadorPlataforma).where(func.lower(OperadorPlataforma.email) == email))
    if op is None or not op.activo or not verificar_password(datos.password, op.password_hash):
        registrar_accion(request, None, "auth.login", "operador", exito=False, email=email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Correo o contraseña incorrectos")
    registrar_accion(request, op, "auth.login", "operador", op.id)
    return {"access_token": crear_token_plataforma(op.id), "operador": op}


@router.get("/auth/me", response_model=OperadorOut)
def yo(op: Operador) -> OperadorPlataforma:
    return op


# ---------------------------------------------------------------- Inicio
@router.get("/inicio", response_model=InicioOut)
def inicio(request: Request, op: Operador, db: DBPlataforma) -> dict:
    registrar_accion(request, op, "inicio.ver", "plataforma")
    return srv.inicio(db)


# ---------------------------------------------------------------- Empresas
@router.get("/empresas", response_model=list[EmpresaOut])
def listar_empresas(
    request: Request,
    op: Operador,
    db: DBPlataforma,
    estado: EstadoEmpresaLit | None = None,
    plan: str | None = Query(default=None, max_length=40, description="Código del plan"),
    sector: SectorLit | None = None,
    q: str | None = Query(default=None, max_length=100, description="Busca en nombre, slug y NIT"),
) -> list[dict]:
    registrar_accion(request, op, "empresa.listar", "empresa", estado=estado, plan=plan, sector=sector, q=q)
    return [srv.empresa_out(e) for e in srv.listar_empresas(db, estado, plan, sector, q)]


@router.post("/empresas", response_model=EmpresaCreadaOut, status_code=status.HTTP_201_CREATED)
def crear_empresa(datos: EmpresaCrearIn, request: Request, op: Operador, db: DBPlataforma) -> dict:
    """Empresa + plantilla del sector (áreas, categorías, plazos) + primer admin_empresa, en una transacción.
    La contraseña temporal del administrador solo se muestra en esta respuesta."""
    try:
        r = srv.crear_empresa(db, datos)
    except HTTPException as e:
        registrar_accion(request, op, "empresa.crear", "empresa", exito=False, slug=datos.slug, motivo=e.detail)
        raise
    registrar_accion(request, op, "empresa.crear", "empresa", r["empresa"]["id"], slug=datos.slug,
                     sector=datos.sector, estado=datos.estado, plan_id=datos.plan_id,
                     admin_email=r["admin"]["email"])
    return r


@router.get("/empresas/{empresa_id}", response_model=EmpresaDetalleOut)
def detalle_empresa(empresa_id: uuid.UUID, request: Request, op: Operador, db: DBPlataforma) -> dict:
    e = srv.obtener_empresa(db, empresa_id)
    registrar_accion(request, op, "empresa.ver", "empresa", e.id)
    return srv.detalle_empresa(db, e)


@router.patch("/empresas/{empresa_id}", response_model=EmpresaDetalleOut)
def editar_empresa(empresa_id: uuid.UUID, datos: EmpresaEditarIn, request: Request, op: Operador,
                   db: DBPlataforma) -> dict:
    """Cambia estado, plan y/o piloto_hasta (piloto exige fecha). Las empresas no se borran."""
    e = srv.obtener_empresa(db, empresa_id)
    cambios = srv.editar_empresa(db, e, datos)
    registrar_accion(request, op, "empresa.editar", "empresa", e.id, **cambios)
    return srv.detalle_empresa(db, e)


# ---------------------------------------------------------------- Módulos
@router.get("/modulos", response_model=list[ModuloOut])
def catalogo_modulos(request: Request, op: Operador, db: DBPlataforma) -> list[dict]:
    registrar_accion(request, op, "modulo.listar", "modulo")
    return srv.catalogo_modulos(db)


@router.put("/empresas/{empresa_id}/modulos/{codigo}", response_model=EmpresaDetalleOut)
def fijar_modulo(empresa_id: uuid.UUID, codigo: str, datos: ModuloEmpresaIn, request: Request, op: Operador,
                 db: DBPlataforma) -> dict:
    """Activa o desactiva un módulo para la empresa, como excepción a su plan (opcionalmente hasta una fecha)."""
    e = srv.obtener_empresa(db, empresa_id)
    srv.fijar_modulo(db, e, codigo, datos.activo, datos.hasta)
    registrar_accion(request, op, "empresa.modulo", "empresa", e.id, modulo=codigo, activo=datos.activo,
                     hasta=datos.hasta)
    return srv.detalle_empresa(db, e)


@router.delete("/empresas/{empresa_id}/modulos/{codigo}", response_model=EmpresaDetalleOut)
def quitar_excepcion_modulo(empresa_id: uuid.UUID, codigo: str, request: Request, op: Operador,
                            db: DBPlataforma) -> dict:
    """Quita la excepción: el módulo vuelve a depender solo del plan."""
    e = srv.obtener_empresa(db, empresa_id)
    if not srv.quitar_excepcion_modulo(db, e, codigo):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "La empresa no tiene una excepción para ese módulo")
    registrar_accion(request, op, "empresa.modulo_quitar_excepcion", "empresa", e.id, modulo=codigo)
    return srv.detalle_empresa(db, e)


# ---------------------------------------------------------------- Consumo
@router.get("/consumo", response_model=list[ConsumoOut])
def consumo(
    request: Request,
    op: Operador,
    db: DBPlataforma,
    mes: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$", description="AAAA-MM (por defecto el actual)"),
    empresa_id: uuid.UUID | None = None,
) -> list[dict]:
    """uso_mensual por empresa y mes. Con `mes`: todas las empresas (con ceros). Solo `empresa_id`: su historial."""
    registrar_accion(request, op, "consumo.ver", "uso_mensual", empresa_id, mes=mes)
    return srv.consumo(db, srv.leer_mes(mes), empresa_id)


# ---------------------------------------------------------------- Planes
@router.get("/planes", response_model=list[PlanOut])
def listar_planes(request: Request, op: Operador, db: DBPlataforma) -> list[dict]:
    registrar_accion(request, op, "plan.listar", "plan")
    return srv.planes(db)


@router.patch("/planes/{plan_id}", response_model=PlanOut)
def editar_plan(plan_id: int, datos: PlanEditarIn, request: Request, op: Operador, db: DBPlataforma) -> dict:
    p, cambios = srv.editar_plan(db, plan_id, datos)
    registrar_accion(request, op, "plan.editar", "plan", p.id, **cambios)
    return srv.plan_out(p, srv.contar_empresas_plan(db, p.id))


# ---------------------------------------------------------------- Festivos
@router.get("/festivos", response_model=list[FestivoOut])
def listar_festivos(
    request: Request,
    op: Operador,
    db: DBPlataforma,
    pais: str = Query(default="CO", pattern=r"^[A-Z]{2}$"),
    anio: int | None = Query(default=None, ge=2000, le=2100),
) -> list:
    registrar_accion(request, op, "festivo.listar", "festivo", pais=pais, anio=anio)
    return srv.listar_festivos(db, pais, anio)


@router.post("/festivos", response_model=FestivoOut, status_code=status.HTTP_201_CREATED)
def crear_festivo(datos: FestivoCrearIn, request: Request, op: Operador, db: DBPlataforma):
    """Solo afecta los plazos de las PQRS que se radiquen después."""
    f = srv.crear_festivo(db, datos.pais, datos.fecha, datos.nombre)
    registrar_accion(request, op, "festivo.crear", "festivo", f"{f.pais}/{f.fecha}", nombre=f.nombre)
    return f


@router.put("/festivos/{pais}/{fecha}", response_model=FestivoOut)
def renombrar_festivo(pais: str, fecha: date, datos: FestivoIn, request: Request, op: Operador, db: DBPlataforma):
    f = srv.obtener_festivo(db, pais, fecha)
    antes, f.nombre = f.nombre, datos.nombre.strip()
    db.commit()
    registrar_accion(request, op, "festivo.editar", "festivo", f"{pais}/{fecha}", nombre=[antes, f.nombre])
    return f


@router.delete("/festivos/{pais}/{fecha}", status_code=status.HTTP_204_NO_CONTENT)
def borrar_festivo(pais: str, fecha: date, request: Request, op: Operador, db: DBPlataforma) -> Response:
    f = srv.obtener_festivo(db, pais, fecha)
    db.delete(f)
    db.commit()
    registrar_accion(request, op, "festivo.borrar", "festivo", f"{pais}/{fecha}", nombre=f.nombre)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- Operadores
@router.get("/operadores", response_model=list[OperadorOut])
def listar_operadores(request: Request, op: Operador, db: DBPlataforma) -> list:
    registrar_accion(request, op, "operador.listar", "operador")
    return list(db.scalars(select(OperadorPlataforma).order_by(OperadorPlataforma.nombre)).all())


@router.post("/operadores", response_model=OperadorCreadoOut, status_code=status.HTTP_201_CREATED)
def crear_operador(datos: OperadorCrearIn, request: Request, op: Operador, db: DBPlataforma) -> dict:
    """La contraseña temporal solo se muestra en esta respuesta."""
    nuevo, clave = srv.crear_operador(db, datos.nombre, str(datos.email))
    registrar_accion(request, op, "operador.crear", "operador", nuevo.id, email=nuevo.email)
    return {"operador": nuevo, "password_temporal": clave}


@router.patch("/operadores/{operador_id}", response_model=OperadorOut)
def editar_operador(operador_id: int, datos: OperadorEditarIn, request: Request, op: Operador,
                    db: DBPlataforma) -> OperadorPlataforma:
    """Activa o desactiva un operador (no se borran: su historial de acciones debe seguir identificable)."""
    objetivo = db.get(OperadorPlataforma, operador_id)
    if objetivo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Operador no encontrado")
    if objetivo.id == op.id and not datos.activo:
        raise HTTPException(status.HTTP_409_CONFLICT, "No puedes desactivar tu propia cuenta")
    antes = objetivo.activo
    objetivo.activo = datos.activo
    db.commit()
    registrar_accion(request, op, "operador.desactivar" if not datos.activo else "operador.activar",
                     "operador", objetivo.id, activo=[antes, datos.activo])
    return objetivo
