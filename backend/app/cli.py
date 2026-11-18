"""Comandos de administración de la plataforma.

    python -m app.cli crear-operador --nombre "Ana Pérez" --email ana@valcode.co

Pide la contraseña por consola (no se muestra ni queda en el historial de la
terminal). Usa la conexión de plataforma: necesita DATABASE_URL_PLATAFORMA.
"""
from __future__ import annotations

import argparse
import getpass
import sys

from fastapi import HTTPException

MINIMO_CLAVE_OPERADOR = 12


def _pedir_clave() -> str:
    for _ in range(3):
        clave = getpass.getpass("Contraseña del operador: ")
        from app.security import password_segura

        if not password_segura(clave, MINIMO_CLAVE_OPERADOR):
            print(f"Debe tener al menos {MINIMO_CLAVE_OPERADOR} caracteres, con letras y números.", file=sys.stderr)
            continue
        if getpass.getpass("Repítela: ") != clave:
            print("Las contraseñas no coinciden.", file=sys.stderr)
            continue
        return clave
    sys.exit("Demasiados intentos.")


def crear_operador(nombre: str, email: str) -> int:
    from app.database_plataforma import consola_configurada, sesion_plataforma
    from app.services import plataforma
    from app.services.auditoria_plataforma import registrar_accion

    if not consola_configurada():
        sys.exit("Define DATABASE_URL_PLATAFORMA (usuario valdren_plataforma) en el entorno o en backend/.env")
    clave = _pedir_clave()
    with sesion_plataforma() as db:
        try:
            op, _ = plataforma.crear_operador(db, nombre, email, clave)
        except HTTPException as e:
            sys.exit(str(e.detail))
    registrar_accion(None, None, "operador.crear", "operador", op.id, email=op.email, origen="cli")
    print(f"Operador creado: {op.nombre} <{op.email}> (id {op.id})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Administración de la plataforma Valdren")
    sub = parser.add_subparsers(dest="comando", required=True)
    p = sub.add_parser("crear-operador", help="Crea un operador de la consola de Valcode")
    p.add_argument("--nombre", required=True)
    p.add_argument("--email", required=True)
    args = parser.parse_args(argv)

    if args.comando == "crear-operador":
        if len(args.nombre.strip()) < 3 or "@" not in args.email:
            parser.error("Nombre de al menos 3 caracteres y un correo válido")
        return crear_operador(args.nombre, args.email)
    return 1


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
