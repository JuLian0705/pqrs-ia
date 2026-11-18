"""Registro de las acciones de los operadores de Valcode (logging estructurado).

Cada acción queda como UNA línea JSON en el logger "valdren.plataforma.auditoria":

    {"evento": "accion_plataforma", "accion": "empresa.editar", "operador_id": 3,
     "operador_email": "ana@valcode.co", "entidad": "empresa", "entidad_id": "…",
     "detalle": {"estado": ["piloto", "activa"]}, "ip": "…", "ruta": "PATCH /api/plataforma/…",
     "fecha": "2026-11-17T23:10:00+00:00"}

Nunca se registran contraseñas (ni las temporales) ni datos de ciudadanos.
Para conservarlo, envía ese logger a un archivo o a un colector (Loki, CloudWatch…).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from fastapi import Request

log = logging.getLogger("valdren.plataforma.auditoria")


def _ip(request: Request | None) -> str | None:
    return request.client.host if request is not None and request.client else None


def registrar_accion(
    request: Request | None,
    operador,
    accion: str,
    entidad: str,
    entidad_id: object = None,
    exito: bool = True,
    **detalle: object,
) -> None:
    evento = {
        "evento": "accion_plataforma",
        "accion": accion,
        "exito": exito,
        "operador_id": getattr(operador, "id", None),
        "operador_email": getattr(operador, "email", None),
        "entidad": entidad,
        "entidad_id": None if entidad_id is None else str(entidad_id),
        "detalle": detalle,
        "ip": _ip(request),
        "ruta": f"{request.method} {request.url.path}" if request is not None else "cli",
        "fecha": datetime.now(timezone.utc).isoformat(),
    }
    log.info(json.dumps(evento, ensure_ascii=False, default=str))
