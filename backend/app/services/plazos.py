"""Plazos de respuesta (Ley 1755 de 2015) calculados por la base de datos.

- El radicado y la fecha de vencimiento los pone el trigger pqrs_al_radicar
  al insertar (consecutivo por empresa, días hábiles con festivos).
- Los días hábiles restantes y el semáforo salen de la vista pqrs_semaforo,
  que usa dias_habiles_entre() y politicas_plazo.dias_alerta de la empresa.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

_CONSULTA_SEMAFORO = text(
    "SELECT id, dias_habiles_restantes, semaforo FROM valdren.pqrs_semaforo WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))

# Fecha de hoy en la zona horaria de la empresa de la sesión (la conexión trabaja en UTC).
HOY_EMPRESA = text(
    "(now() AT TIME ZONE (SELECT e.zona_horaria FROM valdren.empresas e"
    " WHERE e.id = valdren.app_empresa_id()))::date"
)


@dataclass(frozen=True)
class Semaforo:
    dias_habiles_restantes: int | None
    semaforo: str | None  # a_tiempo | por_vencer | vencida; None si el caso ya está respondido o cerrado


SIN_SEMAFORO = Semaforo(None, None)


def semaforos(db: Session, ids: Iterable[int]) -> dict[int, Semaforo]:
    """Semáforo de varias PQRS en una sola consulta.

    La vista solo incluye casos abiertos: los respondidos, cerrados o
    trasladados no aparecen y quedan con SIN_SEMAFORO."""
    ids = list(ids)
    if not ids:
        return {}
    return {f.id: Semaforo(f.dias_habiles_restantes, f.semaforo)
            for f in db.execute(_CONSULTA_SEMAFORO, {"ids": ids})}


def semaforo(db: Session, pqrs_id: int) -> Semaforo:
    return semaforos(db, [pqrs_id]).get(pqrs_id, SIN_SEMAFORO)
