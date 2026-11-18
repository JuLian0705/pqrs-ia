"""Lógica de la consola de Valcode (siempre con la sesión de plataforma).

La sesión de plataforma se salta el RLS: TODAS las consultas a tablas de
empresa filtran por empresa_id a mano y solo devuelven conteos. Nunca se leen
asuntos, descripciones ni datos de ciudadanos.
"""
from __future__ import annotations

import os
import uuid
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models_plataforma import EmpresaPlataforma, Festivo, Modulo, OperadorPlataforma, Plan
from app.plantillas_sector import DIAS_HABILES_POR_DEFECTO, PLANTILLAS, TIPOS_PQRS
from app.security import hash_password, password_temporal

DOMINIO_PUBLICO = os.getenv("DOMINIO_BASE", "").lower() or "valdren.ai"
ESTADOS_ABIERTOS_SQL = "estado NOT IN ('respondida','cerrada','trasladada')"


def _conflicto(mensaje: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, mensaje)


def _invalido(mensaje: str) -> HTTPException:
    return HTTPException(422, mensaje)


def _no_encontrado(mensaje: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, mensaje)


def subdominio(slug: str) -> str:
    return f"{slug}.{DOMINIO_PUBLICO}"


def mes_actual(db: Session) -> date:
    return db.scalar(text("SELECT date_trunc('month', now())::date"))


def leer_mes(valor: str | None) -> date | None:
    """'2026-11' -> date(2026, 11, 1)."""
    if not valor:
        return None
    try:
        anio, mes = valor.split("-")
        return date(int(anio), int(mes), 1)
    except ValueError:
        raise _invalido("mes debe tener el formato AAAA-MM") from None


def olvidar_empresa_en_cache(slug: str) -> None:
    """get_db() de las empresas guarda en memoria las empresas encontradas: al cambiar
    el estado se borra para que una empresa suspendida deje de responder ya (en este proceso)."""
    from app import database

    database._empresas.pop(slug, None)


# ---------------------------------------------------------------------------
# Empresas
# ---------------------------------------------------------------------------
def empresa_out(e: EmpresaPlataforma) -> dict:
    return {
        "id": e.id, "nombre": e.nombre, "nit": e.nit, "slug": e.slug, "subdominio": subdominio(e.slug),
        "sector": e.sector, "estado": e.estado, "plan_id": e.plan_id,
        "plan": {"id": e.plan.id, "codigo": e.plan.codigo, "nombre": e.plan.nombre} if e.plan else None,
        "piloto_hasta": e.piloto_hasta, "prefijo_radicado": e.prefijo_radicado,
        "zona_horaria": e.zona_horaria, "pais": e.pais, "creado_en": e.creado_en,
        "actualizado_en": e.actualizado_en,
    }


def obtener_empresa(db: Session, empresa_id: uuid.UUID) -> EmpresaPlataforma:
    e = db.get(EmpresaPlataforma, empresa_id)
    if e is None:
        raise _no_encontrado("Empresa no encontrada")
    return e


def listar_empresas(db: Session, estado: str | None, plan: str | None, sector: str | None,
                    q: str | None) -> list[EmpresaPlataforma]:
    consulta = select(EmpresaPlataforma).order_by(EmpresaPlataforma.creado_en.desc())
    if estado:
        consulta = consulta.where(EmpresaPlataforma.estado == estado)
    if plan:
        consulta = consulta.where(EmpresaPlataforma.plan.has(Plan.codigo == plan))
    if sector:
        consulta = consulta.where(EmpresaPlataforma.sector == sector)
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(EmpresaPlataforma.nombre.ilike(patron) | EmpresaPlataforma.slug.ilike(patron)
                                  | EmpresaPlataforma.nit.ilike(patron))
    return list(db.scalars(consulta).unique().all())


_CONTEOS = text(f"""
SELECT
  (SELECT count(*) FROM valdren.usuarios WHERE empresa_id = :e AND tipo = 'interno')   AS usuarios_internos,
  (SELECT count(*) FROM valdren.usuarios WHERE empresa_id = :e AND tipo = 'ciudadano') AS ciudadanos,
  (SELECT count(*) FROM valdren.areas WHERE empresa_id = :e)                           AS areas,
  (SELECT count(*) FROM valdren.categorias WHERE empresa_id = :e)                      AS categorias,
  (SELECT count(*) FROM valdren.pqrs WHERE empresa_id = :e)                            AS pqrs_total,
  (SELECT count(*) FROM valdren.pqrs WHERE empresa_id = :e AND {ESTADOS_ABIERTOS_SQL}) AS pqrs_abiertas,
  (SELECT count(*) FROM valdren.pqrs WHERE empresa_id = :e
      AND creado_en >= date_trunc('month', now()))                                     AS pqrs_mes,
  (SELECT count(*) FROM valdren.clasificaciones WHERE empresa_id = :e AND error IS NOT NULL
      AND creado_en >= date_trunc('month', now()))                                     AS clasificaciones_fallidas_mes
""")

_MODULOS_EMPRESA = text("""
SELECT m.codigo, m.nombre, m.descripcion, m.es_nucleo,
       pm.modulo_codigo IS NOT NULL                                   AS incluido_en_plan,
       em.activo                                                      AS excepcion_activo,
       em.hasta                                                       AS hasta,
       em.modulo_codigo IS NOT NULL AND (em.hasta IS NULL OR em.hasta >= current_date) AS excepcion_vigente,
       me.modulo_codigo IS NOT NULL                                   AS activo
  FROM valdren.modulos m
  JOIN valdren.empresas e ON e.id = :e
  LEFT JOIN valdren.plan_modulos pm ON pm.plan_id = e.plan_id AND pm.modulo_codigo = m.codigo
  LEFT JOIN valdren.empresa_modulos em ON em.empresa_id = e.id AND em.modulo_codigo = m.codigo
  LEFT JOIN valdren.modulos_efectivos me ON me.empresa_id = e.id AND me.modulo_codigo = m.codigo
 ORDER BY m.es_nucleo DESC, m.codigo
""")

_USO_EMPRESA = text("""
SELECT u.mes, u.pqrs_radicadas, u.pqrs_whatsapp, u.clasificaciones_ia
  FROM valdren.uso_mensual u WHERE u.empresa_id = :e ORDER BY u.mes DESC LIMIT :n
""")


def modulos_empresa(db: Session, empresa_id: uuid.UUID) -> list[dict]:
    salida = []
    for f in db.execute(_MODULOS_EMPRESA, {"e": empresa_id}).mappings():
        if f["es_nucleo"]:
            origen = "nucleo"
        elif f["excepcion_vigente"]:
            origen = "excepcion"
        elif f["incluido_en_plan"]:
            origen = "plan"
        else:
            origen = None
        salida.append({
            "codigo": f["codigo"], "nombre": f["nombre"], "descripcion": f["descripcion"],
            "es_nucleo": f["es_nucleo"], "incluido_en_plan": f["incluido_en_plan"], "activo": f["activo"],
            "origen": origen, "excepcion_activo": f["excepcion_activo"], "hasta": f["hasta"],
        })
    return salida


def _uso(fila, limite: int | None, mes: date) -> dict:
    radicadas = fila["pqrs_radicadas"] if fila else 0
    return {
        "mes": mes, "pqrs_radicadas": radicadas,
        "pqrs_whatsapp": fila["pqrs_whatsapp"] if fila else 0,
        "clasificaciones_ia": fila["clasificaciones_ia"] if fila else 0,
        "limite_pqrs_mes": limite,
        "uso_pct": round(100 * radicadas / limite, 1) if limite else None,
    }


def detalle_empresa(db: Session, e: EmpresaPlataforma) -> dict:
    conteos = dict(db.execute(_CONTEOS, {"e": e.id}).mappings().one())
    limite = e.plan.limite_pqrs_mes if e.plan else None
    meses = list(db.execute(_USO_EMPRESA, {"e": e.id, "n": 6}).mappings())
    este_mes = mes_actual(db)
    actual = next((m for m in meses if m["mes"] == este_mes), None)
    return {
        **empresa_out(e),
        "conteos": conteos,
        "modulos": modulos_empresa(db, e.id),
        "consumo_mes": _uso(actual, limite, este_mes),
        "consumo_ultimos_meses": [_uso(m, limite, m["mes"]) for m in meses],
    }


def _plan_existente(db: Session, plan_id: int | None) -> Plan | None:
    if plan_id is None:
        return None
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise _invalido(f"El plan {plan_id} no existe")
    return plan


def _traducir_integridad(e: IntegrityError) -> HTTPException:
    restriccion = getattr(getattr(e.orig, "diag", None), "constraint_name", None) or ""
    if restriccion == "empresas_slug_key":
        return _conflicto("Ya existe una empresa con ese subdominio (slug)")
    if restriccion == "empresas_nit_key":
        return _conflicto("Ya existe una empresa con ese NIT")
    if restriccion.endswith("_check"):
        return _invalido(f"Dato inválido ({restriccion})")
    return _conflicto("No se pudo guardar: el dato choca con uno existente")


def crear_empresa(db: Session, datos) -> dict:
    """Empresa + plantilla del sector + primer administrador, en UNA transacción."""
    if db.scalar(select(EmpresaPlataforma.id).where(EmpresaPlataforma.slug == datos.slug)):
        raise _conflicto("Ya existe una empresa con ese subdominio (slug)")
    if datos.nit and db.scalar(select(EmpresaPlataforma.id).where(EmpresaPlataforma.nit == datos.nit)):
        raise _conflicto("Ya existe una empresa con ese NIT")
    _plan_existente(db, datos.plan_id)
    if not db.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_timezone_names WHERE name = :z)"),
                     {"z": datos.zona_horaria}):
        raise _invalido(f"Zona horaria desconocida: {datos.zona_horaria}")

    plantilla = PLANTILLAS[datos.sector]
    clave = password_temporal()
    try:
        e = EmpresaPlataforma(
            id=uuid.uuid4(), nombre=datos.nombre.strip(), nit=datos.nit, slug=datos.slug, sector=datos.sector,
            estado=datos.estado, plan_id=datos.plan_id, piloto_hasta=datos.piloto_hasta,
            prefijo_radicado=datos.prefijo_radicado, zona_horaria=datos.zona_horaria, pais=datos.pais,
        )
        db.add(e)
        db.flush()
        x = lambda sql, **p: db.execute(text(sql), p)  # noqa: E731

        areas = {
            codigo: x("INSERT INTO valdren.areas (empresa_id, codigo, nombre) VALUES (:e, :c, :n) RETURNING id",
                      e=e.id, c=codigo, n=nombre).scalar_one()
            for codigo, nombre in plantilla.areas.items()
        }
        for c in plantilla.categorias:
            x("""INSERT INTO valdren.categorias (empresa_id, codigo, nombre, descripcion_ia, palabras_clave, area_id)
                 VALUES (:e, :c, :n, :d, :p, :a)""",
              e=e.id, c=c.codigo, n=c.nombre, d=c.descripcion_ia, p=list(c.palabras_clave), a=areas[c.area])
        for tipo in TIPOS_PQRS:
            x("""INSERT INTO valdren.politicas_plazo (empresa_id, tipo, dias_habiles)
                 VALUES (:e, CAST(:t AS valdren.tipo_pqrs), :d)""", e=e.id, t=tipo, d=DIAS_HABILES_POR_DEFECTO)

        admin_email = str(datos.admin.email).lower()
        admin_id = x("""INSERT INTO valdren.usuarios (empresa_id, tipo, nombre, email, password_hash)
                        VALUES (:e, 'interno', :n, :m, :h) RETURNING id""",
                     e=e.id, n=datos.admin.nombre.strip(), m=admin_email, h=hash_password(clave)).scalar_one()
        x("INSERT INTO valdren.usuario_roles (empresa_id, usuario_id, rol) VALUES (:e, :u, 'admin_empresa')",
          e=e.id, u=admin_id)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise _traducir_integridad(error) from None

    db.refresh(e)
    return {
        "empresa": empresa_out(e),
        "subdominio": subdominio(e.slug),
        "plantilla": plantilla.sector,
        "areas": len(plantilla.areas),
        "categorias": len(plantilla.categorias),
        "politicas_plazo": len(TIPOS_PQRS),
        "admin": {"nombre": datos.admin.nombre.strip(), "email": admin_email, "password_temporal": clave},
    }


def editar_empresa(db: Session, e: EmpresaPlataforma, datos) -> dict:
    """Cambia estado, plan y/o piloto_hasta. Devuelve los cambios {campo: [antes, después]}."""
    campos = datos.model_fields_set
    cambios: dict[str, list] = {}
    if "plan_id" in campos:
        _plan_existente(db, datos.plan_id)
    for campo in ("estado", "plan_id", "piloto_hasta"):
        if campo in campos and getattr(e, campo) != getattr(datos, campo):
            cambios[campo] = [getattr(e, campo), getattr(datos, campo)]
            setattr(e, campo, getattr(datos, campo))
    if e.estado == "piloto" and e.piloto_hasta is None:
        db.rollback()
        raise _invalido("Una empresa en piloto necesita piloto_hasta")
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise _traducir_integridad(error) from None
    db.refresh(e)
    if "estado" in cambios:
        olvidar_empresa_en_cache(e.slug)
    return cambios


# ---------------------------------------------------------------------------
# Módulos
# ---------------------------------------------------------------------------
def catalogo_modulos(db: Session) -> list[dict]:
    filas = db.execute(text("""
        SELECT m.codigo, m.nombre, m.descripcion, m.es_nucleo,
               COALESCE(array_agg(p.codigo ORDER BY p.id) FILTER (WHERE p.codigo IS NOT NULL), '{}') AS planes,
               (SELECT count(*) FROM valdren.empresa_modulos em WHERE em.modulo_codigo = m.codigo)
                 AS empresas_con_excepcion
          FROM valdren.modulos m
          LEFT JOIN valdren.plan_modulos pm ON pm.modulo_codigo = m.codigo
          LEFT JOIN valdren.planes p ON p.id = pm.plan_id
         GROUP BY m.codigo ORDER BY m.es_nucleo DESC, m.codigo""")).mappings()
    return [dict(f) for f in filas]


def fijar_modulo(db: Session, e: EmpresaPlataforma, codigo: str, activo: bool, hasta: date | None) -> None:
    modulo = db.get(Modulo, codigo)
    if modulo is None:
        raise _no_encontrado(f"El módulo '{codigo}' no existe")
    if modulo.es_nucleo:
        raise _invalido("Los módulos del núcleo siempre están activos")
    if hasta is not None and hasta < db.scalar(text("SELECT current_date")):
        raise _invalido("La fecha 'hasta' ya pasó")
    db.execute(text("""
        INSERT INTO valdren.empresa_modulos (empresa_id, modulo_codigo, activo, hasta) VALUES (:e, :m, :a, :h)
        ON CONFLICT (empresa_id, modulo_codigo) DO UPDATE SET activo = EXCLUDED.activo, hasta = EXCLUDED.hasta"""),
        {"e": e.id, "m": codigo, "a": activo, "h": hasta})
    db.commit()


def quitar_excepcion_modulo(db: Session, e: EmpresaPlataforma, codigo: str) -> bool:
    borradas = db.execute(text("DELETE FROM valdren.empresa_modulos WHERE empresa_id = :e AND modulo_codigo = :m"),
                          {"e": e.id, "m": codigo}).rowcount
    db.commit()
    return bool(borradas)


# ---------------------------------------------------------------------------
# Consumo e inicio
# ---------------------------------------------------------------------------
def consumo(db: Session, mes: date | None, empresa_id: uuid.UUID | None) -> list[dict]:
    """Con mes: una fila por empresa (con ceros si no tuvo uso). Sin mes y con empresa: todos sus meses."""
    if mes is None and empresa_id is None:
        mes = mes_actual(db)
    if mes is not None:
        sql = """
        SELECT e.id AS empresa_id, e.nombre AS empresa, e.slug, p.codigo AS plan, CAST(:mes AS date) AS mes,
               COALESCE(u.pqrs_radicadas, 0) AS pqrs_radicadas, COALESCE(u.pqrs_whatsapp, 0) AS pqrs_whatsapp,
               COALESCE(u.clasificaciones_ia, 0) AS clasificaciones_ia, p.limite_pqrs_mes
          FROM valdren.empresas e
          LEFT JOIN valdren.uso_mensual u ON u.empresa_id = e.id AND u.mes = CAST(:mes AS date)
          LEFT JOIN valdren.planes p ON p.id = e.plan_id
         WHERE (CAST(:emp AS uuid) IS NULL OR e.id = CAST(:emp AS uuid))
         ORDER BY pqrs_radicadas DESC, e.nombre"""
    else:
        sql = """
        SELECT e.id AS empresa_id, e.nombre AS empresa, e.slug, p.codigo AS plan, u.mes,
               u.pqrs_radicadas, u.pqrs_whatsapp, u.clasificaciones_ia, p.limite_pqrs_mes
          FROM valdren.uso_mensual u
          JOIN valdren.empresas e ON e.id = u.empresa_id
          LEFT JOIN valdren.planes p ON p.id = e.plan_id
         WHERE e.id = CAST(:emp AS uuid)
         ORDER BY u.mes DESC"""
    filas = db.execute(text(sql), {"mes": mes, "emp": str(empresa_id) if empresa_id else None}).mappings()
    return [{**f, "uso_pct": round(100 * f["pqrs_radicadas"] / f["limite_pqrs_mes"], 1)
             if f["limite_pqrs_mes"] else None} for f in filas]


def inicio(db: Session) -> dict:
    por_estado = dict(db.execute(select(EmpresaPlataforma.estado, func.count())
                                 .group_by(EmpresaPlataforma.estado)).all())
    pilotos = db.execute(text("""
        SELECT id, nombre, slug, piloto_hasta, piloto_hasta < current_date AS vencido
          FROM valdren.empresas
         WHERE estado = 'piloto' AND piloto_hasta <= current_date + 7
         ORDER BY piloto_hasta""")).mappings().all()
    totales = db.execute(text("""
        SELECT
          (SELECT COALESCE(sum(pqrs_radicadas), 0) FROM valdren.uso_mensual
            WHERE mes = date_trunc('month', now())::date)                                   AS pqrs_mes,
          (SELECT COALESCE(sum(clasificaciones_ia), 0) FROM valdren.uso_mensual
            WHERE mes = date_trunc('month', now())::date)                                   AS clasificaciones_ia_mes,
          (SELECT count(*) FROM valdren.clasificaciones
            WHERE error IS NOT NULL AND creado_en >= date_trunc('month', now()))             AS clasificaciones_fallidas_mes,
          (SELECT count(*) FROM valdren.pqrs WHERE estado_ia = 'fallida')                   AS pqrs_con_ia_fallida
    """)).mappings().one()

    def piloto(f) -> dict:
        return {k: f[k] for k in ("id", "nombre", "slug", "piloto_hasta")}

    return {
        "empresas_total": sum(por_estado.values()),
        "empresas_por_estado": por_estado,
        "pilotos_por_vencer": [piloto(f) for f in pilotos if not f["vencido"]],
        "pilotos_vencidos": [piloto(f) for f in pilotos if f["vencido"]],
        **{k: int(v) for k, v in totales.items()},
    }


# ---------------------------------------------------------------------------
# Planes y festivos
# ---------------------------------------------------------------------------
def planes(db: Session) -> list[dict]:
    uso = dict(db.execute(select(EmpresaPlataforma.plan_id, func.count())
                          .where(EmpresaPlataforma.plan_id.is_not(None))
                          .group_by(EmpresaPlataforma.plan_id)).all())
    return [plan_out(p, uso.get(p.id, 0)) for p in db.scalars(select(Plan).order_by(Plan.id)).all()]


def plan_out(p: Plan, empresas: int) -> dict:
    return {"id": p.id, "codigo": p.codigo, "nombre": p.nombre, "precio_mensual_cop": p.precio_mensual_cop,
            "limite_pqrs_mes": p.limite_pqrs_mes, "limite_usuarios": p.limite_usuarios, "activo": p.activo,
            "modulos": [m.codigo for m in p.modulos], "empresas": empresas}


def editar_plan(db: Session, plan_id: int, datos) -> tuple[Plan, dict]:
    p = db.get(Plan, plan_id)
    if p is None:
        raise _no_encontrado("Plan no encontrado")
    cambios: dict[str, list] = {}
    for campo in ("nombre", "precio_mensual_cop", "limite_pqrs_mes", "limite_usuarios", "activo"):
        if campo in datos.model_fields_set and getattr(p, campo) != getattr(datos, campo):
            cambios[campo] = [getattr(p, campo), getattr(datos, campo)]
            setattr(p, campo, getattr(datos, campo))
    if "modulos" in datos.model_fields_set:
        codigos = sorted(set(datos.modulos))
        modulos = list(db.scalars(select(Modulo).where(Modulo.codigo.in_(codigos))).all())
        faltan = set(codigos) - {m.codigo for m in modulos}
        if faltan:
            raise _invalido(f"Módulos inexistentes: {', '.join(sorted(faltan))}")
        if any(m.es_nucleo for m in modulos):
            raise _invalido("Los módulos del núcleo no se asignan a planes: siempre están activos")
        antes = [m.codigo for m in p.modulos]
        if antes != codigos:
            cambios["modulos"] = [antes, codigos]
            p.modulos = sorted(modulos, key=lambda m: m.codigo)
    db.commit()
    db.refresh(p)
    return p, cambios


def contar_empresas_plan(db: Session, plan_id: int) -> int:
    return db.scalar(select(func.count()).select_from(EmpresaPlataforma)
                     .where(EmpresaPlataforma.plan_id == plan_id))


def listar_festivos(db: Session, pais: str, anio: int | None) -> list[Festivo]:
    consulta = select(Festivo).where(Festivo.pais == pais).order_by(Festivo.fecha)
    if anio:
        consulta = consulta.where(Festivo.fecha >= date(anio, 1, 1), Festivo.fecha <= date(anio, 12, 31))
    return list(db.scalars(consulta).all())


def crear_festivo(db: Session, pais: str, fecha: date, nombre: str) -> Festivo:
    if db.get(Festivo, (pais, fecha)) is not None:
        raise _conflicto(f"Ya existe un festivo el {fecha:%d/%m/%Y} en {pais}")
    f = Festivo(pais=pais, fecha=fecha, nombre=nombre.strip())
    db.add(f)
    db.commit()
    return f


def obtener_festivo(db: Session, pais: str, fecha: date) -> Festivo:
    f = db.get(Festivo, (pais, fecha))
    if f is None:
        raise _no_encontrado("Festivo no encontrado")
    return f


# ---------------------------------------------------------------------------
# Operadores
# ---------------------------------------------------------------------------
def crear_operador(db: Session, nombre: str, email: str, clave: str | None = None) -> tuple[OperadorPlataforma, str]:
    """Crea un operador. Sin clave genera una temporal (la devuelve para mostrarla una vez)."""
    email = email.strip().lower()
    if db.scalar(select(OperadorPlataforma.id).where(func.lower(OperadorPlataforma.email) == email)):
        raise _conflicto("Ya existe un operador con ese correo")
    clave = clave or password_temporal()
    op = OperadorPlataforma(nombre=nombre.strip(), email=email, password_hash=hash_password(clave), activo=True)
    db.add(op)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _conflicto("Ya existe un operador con ese correo") from None
    db.refresh(op)
    return op, clave
