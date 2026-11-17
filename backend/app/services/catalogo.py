"""Catálogos fijos del dominio PQRS (iguales para todas las empresas).

Las categorías y las áreas NO están aquí: cada empresa las configura en las
tablas `categorias` y `areas` (ver services/taxonomia.py). La IA solo puede
elegir categorías de la empresa, y el área sale de Categoria.area_id, así una
alucinación del modelo nunca envía un caso a un área inexistente.
"""
from __future__ import annotations

TIPOS: dict[str, str] = {
    "P": "Petición",
    "Q": "Queja",
    "R": "Reclamo",
    "S": "Sugerencia",
}

TIPOS_DESCRIPCION: dict[str, str] = {
    "P": "Solicita información, un documento, un trámite o un servicio.",
    "Q": "Expresa inconformidad con la conducta o atención de una persona de la organización.",
    "R": "Exige corregir una falla en un producto o servicio (cobros, entregas, garantías) y espera una solución.",
    "S": "Propone una idea o mejora; no reporta un problema propio.",
}

PRIORIDADES: dict[str, str] = {
    "baja": "Baja",
    "media": "Media",
    "alta": "Alta",
    "critica": "Crítica",
}

# Orden para ordenar bandejas (mayor número = más urgente)
PRIORIDAD_PESO: dict[str, int] = {"baja": 1, "media": 2, "alta": 3, "critica": 4}

# Flujo de la PQRS (enum estado_pqrs de la base). El orden es el de la pantalla.
ESTADOS: dict[str, str] = {
    "radicada": "Radicada",
    "en_area": "En el área",
    "asignada": "Asignada",
    "en_gestion": "En gestión",
    "esperando_ciudadano": "Esperando al ciudadano",
    "en_revision": "En revisión",
    "respondida": "Respondida",
    "cerrada": "Cerrada",
    "trasladada": "Trasladada por competencia",
}

# Estados en los que el caso ya salió de la bandeja de trabajo.
ESTADOS_FINALES: frozenset[str] = frozenset({"respondida", "cerrada", "trasladada"})

# La base exige asignado_a_id en estos estados (CHECK de la tabla pqrs).
ESTADOS_CON_RESPONSABLE: frozenset[str] = frozenset({"asignada", "en_gestion", "en_revision"})

# Máquina de estados: única fuente de verdad (la usa services/flujo.py).
TRANSICIONES: dict[str, frozenset[str]] = {
    "radicada": frozenset({"en_area", "asignada", "en_gestion", "trasladada"}),
    "en_area": frozenset({"asignada", "en_gestion", "trasladada"}),
    "asignada": frozenset({"en_area", "en_gestion", "trasladada"}),
    "en_gestion": frozenset({"esperando_ciudadano", "en_revision", "respondida", "trasladada"}),
    "esperando_ciudadano": frozenset({"en_gestion"}),
    "en_revision": frozenset({"en_gestion", "respondida"}),
    "respondida": frozenset({"cerrada", "en_gestion"}),  # en_gestion = reabrir
    "cerrada": frozenset(),
    "trasladada": frozenset(),
}

SEMAFOROS: dict[str, str] = {
    "a_tiempo": "A tiempo",
    "por_vencer": "Por vencer",
    "vencida": "Vencida",
}

ROLES = ("cliente", "empleado", "admin")
