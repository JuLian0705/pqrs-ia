"""Reglas de negocio del ciclo de vida de una PQRS (esquema multiempresa).

Todo cambio de estado pasa por _aplicar_estado(): es el único lugar donde se
validan las transiciones (catalogo.TRANSICIONES) y se cumplen las reglas que
la base exige (responsable en asignada/en_gestion/en_revision, fecha de
suspensión en esperando_ciudadano).
"""
from __future__ import annotations

import logging
import uuid

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import ahora_utc, sesion_para
from app.models import Area, Categoria, Clasificacion, HistorialPqrs, Pqrs, Respuesta, Usuario
from app.services import catalogo, taxonomia
from app.services.clasificador import ResultadoClasificacion, clasificar
from app.services.plazos import HOY_EMPRESA

log = logging.getLogger(__name__)

MODELO_REGLAS = "reglas-v1"

# Al volver de esperando_ciudadano el plazo se corre los días hábiles que estuvo suspendido
# (Ley 1755, art. 17). Se calcula en la base con los festivos del país de la empresa.
_PAIS_EMPRESA = "(SELECT e.pais FROM valdren.empresas e WHERE e.id = valdren.app_empresa_id())"
_VENCIMIENTO_TRAS_SUSPENSION = text(
    f"valdren.sumar_dias_habiles(fecha_vencimiento, GREATEST(0, valdren.dias_habiles_entre("
    f"suspendida_desde, {HOY_EMPRESA.text}, {_PAIS_EMPRESA})), {_PAIS_EMPRESA})"
)


def _conflicto(mensaje: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, mensaje)


# ---------------------------------------------------------------------------
# Historial
# ---------------------------------------------------------------------------
def registrar(
    db: Session,
    p: Pqrs,
    evento: str,
    detalle: str,
    usuario: Usuario | None = None,
    visible_cliente: bool = False,
    estado_anterior: str | None = None,
    estado_nuevo: str | None = None,
    datos: dict | None = None,
) -> None:
    db.add(
        HistorialPqrs(
            pqrs=p,
            usuario_id=usuario.id if usuario else None,
            evento=evento,
            detalle=detalle,
            visible_ciudadano=visible_cliente,
            estado_anterior=estado_anterior,
            estado_nuevo=estado_nuevo,
            datos=datos or {},
        )
    )


# ---------------------------------------------------------------------------
# Máquina de estados
# ---------------------------------------------------------------------------
def validar_transicion(actual: str, nuevo: str) -> None:
    """Lanza 409 si el paso actual → nuevo no está permitido."""
    if nuevo not in catalogo.ESTADOS:
        raise HTTPException(422, f"Estado desconocido: {nuevo}")
    if nuevo == actual:
        raise _conflicto(f"La PQRS ya está en estado {catalogo.ESTADOS[nuevo]}")
    if nuevo not in catalogo.TRANSICIONES[actual]:
        raise _conflicto(f"No se puede pasar de {catalogo.ESTADOS[actual]} a {catalogo.ESTADOS[nuevo]}")


def _aplicar_estado(
    db: Session,
    p: Pqrs,
    nuevo: str,
    usuario: Usuario | None,
    detalle: str | None = None,
    evento: str = "estado",
    visible_cliente: bool = True,
    datos: dict | None = None,
) -> None:
    anterior = p.estado
    validar_transicion(anterior, nuevo)

    if nuevo == "en_area":
        if p.area_id is None:
            raise _conflicto("La PQRS no tiene área: clasifícala o corrige su categoría primero")
        p.asignado_a_id = None  # en_area = tiene área, sin responsable
    if nuevo in catalogo.ESTADOS_CON_RESPONSABLE and p.asignado_a_id is None:
        if usuario is None:
            raise _conflicto(f"El estado {catalogo.ESTADOS[nuevo]} necesita un responsable")
        p.asignado_a_id = usuario.id  # quien hace el cambio queda como responsable

    if anterior == "esperando_ciudadano":
        p.fecha_vencimiento = _VENCIMIENTO_TRAS_SUSPENSION
        p.suspendida_desde = None
    if nuevo == "esperando_ciudadano":
        p.suspendida_desde = HOY_EMPRESA
    if nuevo == "respondida":
        p.respondida_en = ahora_utc()
    elif anterior == "respondida":  # reabierta
        p.respondida_en = None
    if nuevo == "cerrada":
        p.cerrada_en = ahora_utc()

    p.estado = nuevo
    registrar(db, p, evento, detalle or f"Estado actualizado a {catalogo.ESTADOS[nuevo]}.",
              usuario=usuario, visible_cliente=visible_cliente,
              estado_anterior=anterior, estado_nuevo=nuevo, datos=datos)


def _tiene_respuesta_al_ciudadano(p: Pqrs) -> bool:
    return any(not r.es_nota_interna for r in p.respuestas)


def cambiar_estado(db: Session, p: Pqrs, nuevo: str, usuario: Usuario, comentario: str | None) -> None:
    """Cambio de estado pedido por una persona del equipo."""
    validar_transicion(p.estado, nuevo)
    comentario = (comentario or "").strip()

    if nuevo == "trasladada" and not comentario:
        raise HTTPException(422,
                            "Indica a qué entidad se traslada la PQRS y por qué")

    if nuevo == "respondida":
        if not comentario and not _tiene_respuesta_al_ciudadano(p):
            raise HTTPException(422,
                                "Para responder la PQRS escribe la respuesta al ciudadano")
        if comentario:
            r = _nueva_respuesta(db, p, usuario, comentario, nota_interna=False)
            _aplicar_estado(db, p, nuevo, usuario, comentario, evento="respuesta",
                            datos={"respuesta_id": r.id})
            return

    _aplicar_estado(db, p, nuevo, usuario, comentario or None)


# ---------------------------------------------------------------------------
# Radicación
# ---------------------------------------------------------------------------
def radicar(db: Session, ciudadano: Usuario, asunto: str, descripcion: str) -> Pqrs:
    """Crea la PQRS. El radicado y la fecha de vencimiento los pone el trigger
    pqrs_al_radicar de la base; después del flush ya están en el objeto."""
    p = Pqrs(asunto=asunto, descripcion=descripcion, ciudadano_id=ciudadano.id,
             estado="radicada", estado_ia="pendiente", canal="web")
    db.add(p)
    db.flush()
    registrar(
        db, p, "radicada",
        f"Solicitud radicada con el número {p.radicado}. "
        f"Fecha límite de respuesta: {p.fecha_vencimiento:%d/%m/%Y}.",
        usuario=ciudadano, visible_cliente=True, estado_nuevo="radicada",
    )
    db.commit()
    db.refresh(p)
    return p


# ---------------------------------------------------------------------------
# Clasificación (IA, reglas y correcciones humanas)
# ---------------------------------------------------------------------------
def _fijar_categoria(db: Session, p: Pqrs, categoria: Categoria | None, usuario: Usuario | None,
                     visible_detalle: str) -> None:
    """Actualiza categoría y área (desde Categoria.area_id); si estaba radicada pasa a en_area."""
    area_anterior = p.area_id
    p.categoria_id = categoria.id if categoria else None
    if categoria is not None and categoria.area_id is not None:
        p.area_id = categoria.area_id
    if p.area_id is None or p.area_id == area_anterior:
        return
    area = db.get(Area, p.area_id)
    detalle = f"{visible_detalle} y remitida al área {area.nombre}."
    if p.estado == "radicada":
        _aplicar_estado(db, p, "en_area", usuario, detalle, evento="asignada")
    else:
        registrar(db, p, "asignada", detalle, usuario=usuario, visible_cliente=True)


def aplicar_clasificacion(db: Session, p: Pqrs, r: ResultadoClasificacion) -> None:
    """Guarda el resultado en Clasificacion y actualiza la clasificación vigente de la PQRS."""
    if r.error:  # la IA falló y se usó el respaldo: el intento fallido también queda registrado
        db.add(Clasificacion(pqrs=p, origen="ia", modelo=settings.ollama_modelo,
                             error=r.error, duracion_ms=r.duracion_ia_ms))

    categoria = taxonomia.categoria_por_codigo(db, r.categoria) if r.categoria else None
    db.add(Clasificacion(
        pqrs=p, origen=r.origen, modelo=r.modelo or MODELO_REGLAS,
        tipo=r.tipo, categoria_id=categoria.id if categoria else None, prioridad=r.prioridad,
        resumen=r.resumen, justificacion=r.justificacion, duracion_ms=r.duracion_ms,
        respuesta_cruda=r.respuesta_cruda,
    ))

    p.tipo, p.prioridad, p.resumen = r.tipo, r.prioridad, r.resumen
    p.clasificado_por = r.origen
    p.estado_ia = "completada"

    origen = "con IA" if r.origen == "ia" else "por reglas de respaldo"
    nombre_categoria = categoria.nombre if categoria else "sin categoría"
    registrar(
        db, p, "clasificada",
        f"Clasificada {origen} como {catalogo.TIPOS[r.tipo]} ({nombre_categoria}), "
        f"prioridad {catalogo.PRIORIDADES[r.prioridad]}, en {r.duracion_ms} ms.",
    )
    _fijar_categoria(db, p, categoria, None,
                     f"Su solicitud fue clasificada como {catalogo.TIPOS[r.tipo]}")


def procesar_clasificacion(empresa_id: uuid.UUID, pqrs_id: int) -> None:
    """Tarea en segundo plano: clasifica la PQRS sin bloquear al ciudadano.

    Usa sesion_para(empresa_id): fuera de una petición no hay get_db() que
    fije la empresa, y sin ella el RLS no deja ver ninguna fila."""
    with sesion_para(empresa_id) as db:
        p = db.get(Pqrs, pqrs_id)
        if p is None:
            return
        p.estado_ia = "procesando"
        p.intentos_ia = (p.intentos_ia or 0) + 1
        db.commit()
        try:
            resultado = clasificar(p.asunto, p.descripcion, taxonomia.categorias_para_clasificador(db))
            aplicar_clasificacion(db, p, resultado)
            db.commit()
            log.info("PQRS %s clasificada (%s) en %s ms", p.radicado, resultado.origen, resultado.duracion_ms)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            log.exception("No se pudo clasificar la PQRS %s", pqrs_id)
            p = db.get(Pqrs, pqrs_id)
            if p is not None:
                p.estado_ia = "fallida"
                db.add(Clasificacion(pqrs=p, origen="ia" if settings.ia_habilitada else "reglas",
                                     modelo=settings.ollama_modelo if settings.ia_habilitada else MODELO_REGLAS,
                                     error=f"{type(e).__name__}: {e}"[:500]))
                db.commit()


def reclasificar_manual(db: Session, p: Pqrs, usuario: Usuario, tipo: str, categoria_codigo: str,
                        prioridad: str, motivo: str | None) -> None:
    """Corrección humana: queda en Clasificacion (origen humano) y alimenta la métrica."""
    categoria = taxonomia.categoria_por_codigo(db, categoria_codigo)
    if categoria is None:
        raise HTTPException(422,
                            f"La categoría '{categoria_codigo}' no existe en esta empresa")
    antes = f"{p.tipo}/{p.categoria}/{p.prioridad}"
    motivo = (motivo or "").strip() or None

    db.add(Clasificacion(pqrs=p, origen="humano", usuario_id=usuario.id, tipo=tipo,
                         categoria_id=categoria.id, prioridad=prioridad, resumen=p.resumen,
                         justificacion=motivo))
    p.tipo, p.prioridad = tipo, prioridad
    p.clasificado_por = "humano"
    p.estado_ia = "completada"

    detalle = f"Clasificación corregida de {antes} a {tipo}/{categoria.codigo}/{prioridad}."
    if motivo:
        detalle += f" Motivo: {motivo}"
    registrar(db, p, "reclasificada", detalle, usuario=usuario)
    _fijar_categoria(db, p, categoria, usuario, "Su solicitud fue revisada")


def pedir_reclasificacion_ia(db: Session, p: Pqrs, usuario: Usuario) -> None:
    p.estado_ia = "pendiente"
    registrar(db, p, "nota", "Se solicitó una nueva clasificación con IA.", usuario=usuario)


# ---------------------------------------------------------------------------
# Asignación
# ---------------------------------------------------------------------------
def tomar(db: Session, p: Pqrs, usuario: Usuario) -> None:
    """El empleado se asigna el caso y empieza a gestionarlo."""
    if p.estado in catalogo.ESTADOS_FINALES:
        raise _conflicto(f"La PQRS está {catalogo.ESTADOS[p.estado].lower()}: no se puede tomar")
    if p.asignado_a_id == usuario.id and p.estado not in ("radicada", "en_area", "asignada"):
        raise _conflicto("Ya tienes asignado este caso")
    p.asignado_a_id = usuario.id
    if p.estado in ("radicada", "en_area", "asignada"):
        _aplicar_estado(db, p, "en_gestion", usuario, "Un asesor está revisando su solicitud.")
    else:
        registrar(db, p, "asignada", f"Caso asignado a {usuario.nombre}.", usuario=usuario)


def asignar(db: Session, p: Pqrs, responsable_id: int, usuario: Usuario) -> None:
    """Asigna el caso a una persona del equipo (de la misma área si el caso ya tiene área)."""
    if p.estado in catalogo.ESTADOS_FINALES:
        raise _conflicto(f"La PQRS está {catalogo.ESTADOS[p.estado].lower()}: no se puede asignar")
    responsable = db.get(Usuario, responsable_id)  # RLS: solo usuarios de esta empresa
    if responsable is None or not responsable.activo or responsable.rol not in ("empleado", "admin"):
        raise HTTPException(422, "El responsable no es parte del equipo")
    if responsable.rol == "empleado" and p.area_id is not None and responsable.area_id != p.area_id:
        raise HTTPException(422, "El responsable no pertenece al área del caso")
    if p.asignado_a_id == responsable.id:
        raise _conflicto(f"El caso ya está asignado a {responsable.nombre}")

    p.asignado_a_id = responsable.id
    detalle = f"Caso asignado a {responsable.nombre}."
    if p.estado in ("radicada", "en_area"):
        _aplicar_estado(db, p, "asignada", usuario, detalle, evento="asignada", visible_cliente=False,
                        datos={"responsable_id": responsable.id})
    else:
        registrar(db, p, "asignada", detalle, usuario=usuario, datos={"responsable_id": responsable.id})


# ---------------------------------------------------------------------------
# Respuestas y notas internas
# ---------------------------------------------------------------------------
def _nueva_respuesta(db: Session, p: Pqrs, autor: Usuario, cuerpo: str, nota_interna: bool) -> Respuesta:
    r = Respuesta(pqrs=p, autor_id=autor.id, cuerpo=cuerpo, es_nota_interna=nota_interna,
                  estado="enviada", enviada_en=ahora_utc())
    db.add(r)
    db.flush()
    return r


def comentar(db: Session, p: Pqrs, usuario: Usuario, mensaje: str, visible_cliente: bool) -> Respuesta:
    """Respuesta al ciudadano (visible) o nota interna: queda en Respuesta y en el historial."""
    mensaje = mensaje.strip()
    r = _nueva_respuesta(db, p, usuario, mensaje, nota_interna=not visible_cliente)
    registrar(db, p, "respuesta" if visible_cliente else "nota", mensaje, usuario=usuario,
              visible_cliente=visible_cliente, datos={"respuesta_id": r.id})
    return r
