"""BackOffice: bandeja, gestión de casos y métricas para empleados y administradores."""
from __future__ import annotations

import statistics
from collections import Counter
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from sqlalchemy import Select, Text, case, cast, distinct, func, or_, select, text

from app.database import ahora_utc
from app.deps import DB, Admin, Personal
from app.models import Area, Categoria, Clasificacion, Pqrs, Usuario
from app.schemas import (
    AsignacionIn,
    CambioEstadoIn,
    ComentarioIn,
    EstadoLit,
    PqrsDetalleOut,
    PqrsListaOut,
    PrioridadLit,
    ReclasificacionIn,
    SemaforoLit,
    TipoLit,
)
from app.services import catalogo, flujo
from app.services.plazos import SIN_SEMAFORO, semaforo, semaforos
from app.services.vistas import vista_detalle, vista_lista

router = APIRouter(prefix="/api/gestion", tags=["Gestión (BackOffice)"])


def _visibles(usuario: Usuario) -> Select:
    """Un empleado ve las PQRS de su área; el administrador ve todas (siempre dentro de su empresa: RLS)."""
    consulta = select(Pqrs)
    if usuario.rol == "empleado" and usuario.area_id is not None:
        consulta = consulta.where(Pqrs.area_id == usuario.area_id)
    return consulta


def _obtener(db, usuario: Usuario, pqrs_id: int) -> Pqrs:
    p = db.scalar(_visibles(usuario).where(Pqrs.id == pqrs_id))
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "PQRS no encontrada o fuera de tu área")
    return p


def _guardar(db, p: Pqrs) -> dict:
    db.commit()
    db.refresh(p)
    return vista_detalle(p, semaforo(db, p.id))


@router.get("/pqrs", response_model=list[PqrsListaOut])
def bandeja(
    usuario: Personal,
    db: DB,
    estado: EstadoLit | None = Query(default=None, description="Código del estado (ver /api/catalogos/estados)"),
    prioridad: PrioridadLit | None = None,
    tipo: TipoLit | None = None,
    categoria: str | None = Query(default=None, description="Código de la categoría de la empresa"),
    area_id: int | None = None,
    semaforo_: SemaforoLit | None = Query(default=None, alias="semaforo"),
    q: str | None = Query(default=None, max_length=100, description="Busca en radicado, asunto y descripción"),
    solo_mias: bool = False,
    limite: int = Query(default=200, ge=1, le=500),
) -> list[dict]:
    consulta = _visibles(usuario)
    if estado:
        consulta = consulta.where(Pqrs.estado == estado)
    if prioridad:
        consulta = consulta.where(Pqrs.prioridad == prioridad)
    if tipo:
        consulta = consulta.where(Pqrs.tipo == tipo)
    if categoria:
        consulta = consulta.where(Pqrs.categoria_rel.has(Categoria.codigo == categoria))
    if area_id is not None:
        consulta = consulta.where(Pqrs.area_id == area_id)
    if solo_mias:
        consulta = consulta.where(Pqrs.asignado_a_id == usuario.id)
    if semaforo_:
        consulta = consulta.where(Pqrs.id.in_(
            select(text("id")).select_from(text("valdren.pqrs_semaforo"))
            .where(text("semaforo = :sem").bindparams(sem=semaforo_))
        ))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(
            or_(Pqrs.radicado.ilike(patron), Pqrs.asunto.ilike(patron), Pqrs.descripcion.ilike(patron))
        )

    # Orden de atención: pendientes primero, luego por prioridad, vencimiento y antigüedad
    finalizadas_al_final = case((Pqrs.estado.in_(catalogo.ESTADOS_FINALES), 1), else_=0)
    # prioridad es un enum de PostgreSQL: se compara como texto (enum = varchar no existe)
    peso_prioridad = case(catalogo.PRIORIDAD_PESO, value=cast(Pqrs.prioridad, Text), else_=0)
    consulta = consulta.order_by(
        finalizadas_al_final, peso_prioridad.desc(), Pqrs.fecha_vencimiento.asc(), Pqrs.creado_en.asc()
    ).limit(limite)
    filas = db.scalars(consulta).all()
    sem = semaforos(db, (p.id for p in filas))
    return [vista_lista(p, sem.get(p.id, SIN_SEMAFORO)) for p in filas]


@router.get("/pqrs/{pqrs_id}", response_model=PqrsDetalleOut)
def detalle(pqrs_id: int, usuario: Personal, db: DB) -> dict:
    p = _obtener(db, usuario, pqrs_id)
    return vista_detalle(p, semaforo(db, p.id))


@router.post("/pqrs/{pqrs_id}/tomar", response_model=PqrsDetalleOut)
def tomar_caso(pqrs_id: int, usuario: Personal, db: DB) -> dict:
    """El empleado se asigna el caso; si no estaba en gestión pasa a 'En gestión'."""
    p = _obtener(db, usuario, pqrs_id)
    flujo.tomar(db, p, usuario)
    return _guardar(db, p)


@router.post("/pqrs/{pqrs_id}/asignar", response_model=PqrsDetalleOut)
def asignar_caso(pqrs_id: int, datos: AsignacionIn, usuario: Personal, db: DB) -> dict:
    """Asigna el caso a otra persona del equipo; si estaba radicada o en el área pasa a 'Asignada'."""
    p = _obtener(db, usuario, pqrs_id)
    flujo.asignar(db, p, datos.usuario_id, usuario)
    return _guardar(db, p)


@router.patch("/pqrs/{pqrs_id}/estado", response_model=PqrsDetalleOut)
def cambiar_estado(pqrs_id: int, datos: CambioEstadoIn, usuario: Personal, db: DB) -> dict:
    p = _obtener(db, usuario, pqrs_id)
    flujo.cambiar_estado(db, p, datos.estado, usuario, datos.comentario)
    return _guardar(db, p)


@router.post("/pqrs/{pqrs_id}/comentarios", response_model=PqrsDetalleOut)
def comentar(pqrs_id: int, datos: ComentarioIn, usuario: Personal, db: DB) -> dict:
    """Respuesta al ciudadano (visible) o nota interna (no visible). Se guarda en Respuesta y en el historial."""
    p = _obtener(db, usuario, pqrs_id)
    flujo.comentar(db, p, usuario, datos.mensaje, datos.visible_cliente)
    return _guardar(db, p)


@router.patch("/pqrs/{pqrs_id}/clasificacion", response_model=PqrsDetalleOut)
def corregir_clasificacion(pqrs_id: int, datos: ReclasificacionIn, usuario: Personal, db: DB) -> dict:
    """Corrección humana de la IA (queda en Clasificacion y alimenta la métrica de corrección)."""
    p = _obtener(db, usuario, pqrs_id)
    flujo.reclasificar_manual(db, p, usuario, datos.tipo, datos.categoria, datos.prioridad, datos.motivo)
    return _guardar(db, p)


@router.post("/pqrs/{pqrs_id}/reclasificar-ia", response_model=PqrsDetalleOut, status_code=status.HTTP_202_ACCEPTED)
def reclasificar_con_ia(pqrs_id: int, request: Request, tareas: BackgroundTasks, usuario: Personal, db: DB) -> dict:
    """Vuelve a enviar la PQRS al modelo (útil si Ollama estaba apagado)."""
    p = _obtener(db, usuario, pqrs_id)
    flujo.pedir_reclasificacion_ia(db, p, usuario)
    vista = _guardar(db, p)
    tareas.add_task(flujo.procesar_clasificacion, request.state.empresa_id, p.id)
    return vista


@router.get("/metricas")
def metricas(usuario: Admin, db: DB) -> dict:
    """Indicadores para la gerencia de la empresa actual."""
    todas = db.scalars(select(Pqrs)).all()
    areas = {a.id: a.nombre for a in db.scalars(select(Area)).all()}
    categorias = {c.id: c.codigo for c in db.scalars(select(Categoria)).all()}
    ahora = ahora_utc()

    # % corrección humana = PQRS con alguna corrección humana / PQRS clasificadas (al menos una
    # clasificación sin error, de cualquier origen: así el numerador siempre está en el denominador).
    clasificadas = db.scalar(select(func.count(distinct(Clasificacion.pqrs_id))).where(Clasificacion.error.is_(None)))
    corregidas = db.scalar(select(func.count(distinct(Clasificacion.pqrs_id))).where(Clasificacion.origen == "humano"))
    tiempo_ia = db.scalar(select(func.avg(Clasificacion.duracion_ms)).where(
        Clasificacion.origen == "ia", Clasificacion.error.is_(None), Clasificacion.duracion_ms.is_not(None)))
    fallos_ia = db.scalar(select(func.count()).select_from(Clasificacion).where(
        Clasificacion.origen == "ia", Clasificacion.error.is_not(None)))
    por_semaforo = dict(db.execute(text(
        "SELECT semaforo, count(*) FROM valdren.pqrs_semaforo GROUP BY semaforo")).all())

    abiertas = [p for p in todas if p.estado not in catalogo.ESTADOS_FINALES]
    respondidas = [p for p in todas if p.respondida_en]
    horas_respuesta = [(p.respondida_en - p.creado_en).total_seconds() / 3600 for p in respondidas]
    dias = [(ahora - timedelta(days=i)).date() for i in range(6, -1, -1)]
    por_dia = Counter(p.creado_en.date() for p in todas)

    def conteo(valores) -> dict:
        return dict(Counter(v for v in valores if v is not None))

    return {
        "total": len(todas),
        "abiertas": len(abiertas),
        "vencidas": por_semaforo.get("vencida", 0),
        "por_vencer": por_semaforo.get("por_vencer", 0),
        "criticas_pendientes": sum(p.prioridad == "critica" for p in abiertas),
        "por_estado": {codigo: n for codigo in catalogo.ESTADOS
                       if (n := sum(p.estado == codigo for p in todas))},
        "por_semaforo": {s: por_semaforo.get(s, 0) for s in catalogo.SEMAFOROS},
        "por_prioridad": conteo(p.prioridad for p in todas),
        "por_tipo": conteo(p.tipo for p in todas),
        "por_categoria": conteo(categorias.get(p.categoria_id) for p in todas),
        "por_area": conteo(areas.get(p.area_id) for p in todas),
        "clasificacion": {
            "pendientes": sum(p.estado_ia in ("pendiente", "procesando") for p in todas),
            "fallidas": sum(p.estado_ia == "fallida" for p in todas),
            "por_origen": conteo(p.clasificado_por for p in todas),
            "clasificadas": clasificadas,
            "corregidas_por_humano": corregidas,
            "tasa_correccion_pct": round(100 * corregidas / clasificadas, 1) if clasificadas else 0.0,
            "fallos_ia": fallos_ia,
            "tiempo_promedio_ia_ms": round(float(tiempo_ia)) if tiempo_ia is not None else None,
        },
        "tiempo_promedio_resolucion_h": round(statistics.mean(horas_respuesta), 1) if horas_respuesta else None,
        "ultimos_7_dias": [{"fecha": d.isoformat(), "cantidad": por_dia.get(d, 0)} for d in dias],
    }
