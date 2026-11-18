"""Carga la empresa demo en el esquema valdren: empresa, áreas, categorías,
políticas de plazo y usuarios de demostración.

Se puede correr varias veces: lo que ya existe no se duplica.

Necesita un usuario con permiso para crear empresas (el dueño del esquema,
postgres, o valdren_plataforma). valdren_app NO sirve: solo puede leer empresas.

Uso (desde la carpeta backend, con su entorno virtual):
    $env:DATABASE_ADMIN_URL="postgresql+psycopg://postgres:CLAVE@localhost:5432/valdren"
    python ..\\db\\scripts\\cargar_demo.py

Los festivos no se cargan aquí: los trae el SQL del esquema.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.security import hash_password  # noqa: E402
from evaluacion.taxonomia_demo import AREAS, CATEGORIAS  # noqa: E402

EMPRESA = {
    "slug": os.getenv("EMPRESA_POR_DEFECTO", "demo").lower(),
    "nombre": "Empresa Demo PQRS",
    "estado": "demo",
    "prefijo": "PQRS",
    "zona": "America/Bogota",
}

# Credenciales SOLO para la demostración (documentadas en el README).
# (nombre, correo, contraseña, rol en usuario_roles, código de área)
USUARIOS_DEMO = [
    ("Administrador PQRS", "admin@demo-pqrs.co", "Admin123*", "admin_empresa", None),
    ("Camila Ortiz", "facturacion@demo-pqrs.co", "Empleado123*", "gestor", "facturacion_cartera"),
    ("Diego Ramírez", "soporte@demo-pqrs.co", "Empleado123*", "gestor", "soporte_tecnico"),
    ("Paula Medina", "atencion@demo-pqrs.co", "Empleado123*", "gestor", "atencion_cliente"),
    ("Laura Gómez", "cliente@demo-pqrs.co", "Cliente123*", "ciudadano", None),
    ("Andrés Rojas", "cliente2@demo-pqrs.co", "Cliente123*", "ciudadano", None),
]

# Ley 1755 de 2015: regla general de 15 días hábiles. Ajustable por empresa.
PLAZOS = {"peticion": 15, "queja": 15, "reclamo": 15, "sugerencia": 15, "denuncia": 15, "felicitacion": 15}


def main() -> None:
    url = os.getenv("DATABASE_ADMIN_URL")
    if not url:
        sys.exit("Define DATABASE_ADMIN_URL (usuario con permiso para crear empresas; valdren_app no sirve).")

    engine = create_engine(url)
    with engine.begin() as con:
        x = lambda sql, **p: con.execute(text(sql), p)  # noqa: E731

        empresa_id = x("SELECT id FROM valdren.empresas WHERE slug = :s", s=EMPRESA["slug"]).scalar()
        if empresa_id is None:
            empresa_id = x("SELECT gen_random_uuid()").scalar()
        # Se fija la empresa como lo hace la API: así funciona aunque el usuario esté sujeto al RLS.
        x("SELECT set_config('app.empresa_id', :e, true)", e=str(empresa_id))
        x("""INSERT INTO valdren.empresas (id, nombre, slug, estado, prefijo_radicado, zona_horaria)
             VALUES (:id, :nombre, :slug, :estado, :prefijo, :zona)
             ON CONFLICT (slug) DO NOTHING""",
          id=empresa_id, nombre=EMPRESA["nombre"], slug=EMPRESA["slug"], estado=EMPRESA["estado"],
          prefijo=EMPRESA["prefijo"], zona=EMPRESA["zona"])

        areas = {}
        for codigo, nombre in AREAS.items():
            x("""INSERT INTO valdren.areas (empresa_id, codigo, nombre) VALUES (:e, :c, :n)
                 ON CONFLICT (empresa_id, codigo) DO NOTHING""", e=empresa_id, c=codigo, n=nombre)
            areas[codigo] = x("SELECT id FROM valdren.areas WHERE empresa_id = :e AND codigo = :c",
                              e=empresa_id, c=codigo).scalar_one()

        for codigo, (nombre, descripcion, palabras, area) in CATEGORIAS.items():
            x("""INSERT INTO valdren.categorias (empresa_id, codigo, nombre, descripcion_ia, palabras_clave, area_id)
                 VALUES (:e, :c, :n, :d, :p, :a)
                 ON CONFLICT (empresa_id, codigo) DO UPDATE
                   SET descripcion_ia = EXCLUDED.descripcion_ia, palabras_clave = EXCLUDED.palabras_clave,
                       area_id = EXCLUDED.area_id""",
              e=empresa_id, c=codigo, n=nombre, d=descripcion, p=list(palabras), a=areas[area])

        for tipo, dias in PLAZOS.items():
            x("""INSERT INTO valdren.politicas_plazo (empresa_id, tipo, dias_habiles)
                 SELECT :e, CAST(:t AS valdren.tipo_pqrs), :d
                 WHERE NOT EXISTS (SELECT 1 FROM valdren.politicas_plazo
                                   WHERE empresa_id = :e AND tipo = CAST(:t AS valdren.tipo_pqrs)
                                     AND categoria_id IS NULL)""", e=empresa_id, t=tipo, d=dias)

        creados = 0
        for nombre, email, clave, rol, area in USUARIOS_DEMO:
            usuario_id = x("SELECT id FROM valdren.usuarios WHERE empresa_id = :e AND email = :m",
                           e=empresa_id, m=email).scalar()
            if usuario_id is None:
                tipo = "ciudadano" if rol == "ciudadano" else "interno"
                usuario_id = x("""INSERT INTO valdren.usuarios (empresa_id, tipo, nombre, email, password_hash)
                                  VALUES (:e, CAST(:t AS valdren.tipo_usuario), :n, :m, :h) RETURNING id""",
                               e=empresa_id, t=tipo, n=nombre, m=email, h=hash_password(clave)).scalar_one()
                x("""INSERT INTO valdren.usuario_roles (empresa_id, usuario_id, rol, area_id)
                     VALUES (:e, :u, CAST(:r AS valdren.rol_empresa), :a)""",
                  e=empresa_id, u=usuario_id, r=rol, a=areas[area] if area else None)
                if rol == "ciudadano":
                    x("""INSERT INTO valdren.consentimientos (empresa_id, usuario_id, version_politica)
                         VALUES (:e, :u, '2026-11')""", e=empresa_id, u=usuario_id)
                creados += 1

    print(f"Empresa '{EMPRESA['slug']}' lista ({empresa_id}): {len(AREAS)} áreas, {len(CATEGORIAS)} categorías, "
          f"{creados} usuarios nuevos.")


if __name__ == "__main__":
    main()
