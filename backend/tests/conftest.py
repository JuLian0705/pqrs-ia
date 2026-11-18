"""Configuración de pruebas contra PostgreSQL (esquema multiempresa valdren).

Variables:
    TEST_DATABASE_URL  Base DESECHABLE para pruebas, con un usuario que pueda
                       crear el esquema (dueño de la base o superusuario).
                       Ej.: postgresql+psycopg://postgres:clave@localhost:5432/valdren_test
                       Por seguridad el nombre de la base debe contener "test" o "prueba":
                       el esquema valdren se BORRA y se vuelve a crear en cada corrida.
    VALDREN_SQL        Ruta del SQL del esquema (por defecto db/sql/valdren_todo_en_uno.sql).
    TEST_APP_ROLE      Rol con el que corre la API en las pruebas (por defecto valdren_app).
                       La API hace SET ROLE a ese rol para que el RLS se aplique igual que
                       en producción (un superusuario se saltaría el RLS).
    TEST_PLATAFORMA_ROLE  Rol de la consola de Valcode (por defecto valdren_plataforma).

Sin TEST_DATABASE_URL solo corren las pruebas unitarias; las de base de datos se omiten.
"""
from __future__ import annotations

import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import pytest

RAIZ_BACKEND = Path(__file__).resolve().parent.parent
RAIZ_REPO = RAIZ_BACKEND.parent

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
VALDREN_SQL = Path(os.getenv("VALDREN_SQL", RAIZ_REPO / "db" / "sql" / "valdren_todo_en_uno.sql"))
TEST_APP_ROLE = os.getenv("TEST_APP_ROLE", "valdren_app")
TEST_PLATAFORMA_ROLE = os.getenv("TEST_PLATAFORMA_ROLE", "valdren_plataforma")

# Debe ir ANTES de importar la app: la configuración se lee al importar.
# Sin base de pruebas se apunta a una dirección inexistente: nunca se toca la base de desarrollo del .env.
_SIN_BASE = "postgresql+psycopg://sin_base_de_pruebas@127.0.0.1:9/ninguna"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL or _SIN_BASE
# La consola usa la misma base de pruebas, con SET ROLE al rol de plataforma (ver bd_admin).
os.environ["DATABASE_URL_PLATAFORMA"] = TEST_DATABASE_URL or _SIN_BASE
os.environ["IA_HABILITADA"] = "false"
os.environ["PRECALENTAR_MODELO"] = "false"
os.environ["PASSWORD_ITERACIONES"] = "1000"
os.environ["SECRET_KEY"] = "clave-de-pruebas-con-al-menos-32-caracteres"

sys.path.insert(0, str(RAIZ_BACKEND))


# ---------------------------------------------------------------------------
# Esquema
# ---------------------------------------------------------------------------
def _sql_sin_metacomandos(ruta: Path) -> str:
    """Quita líneas de psql (\\set, \\echo, ...) para ejecutar el archivo con psycopg."""
    return "\n".join(l for l in ruta.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("\\"))


@pytest.fixture(scope="session")
def bd_admin():
    """Crea el esquema desde el SQL y devuelve un engine con permisos de administración."""
    if not TEST_DATABASE_URL:
        pytest.skip("Define TEST_DATABASE_URL para correr las pruebas contra PostgreSQL")
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    nombre_bd = make_url(TEST_DATABASE_URL).database or ""
    if "test" not in nombre_bd.lower() and "prueba" not in nombre_bd.lower():
        pytest.exit(f"TEST_DATABASE_URL apunta a '{nombre_bd}': usa una base desechable cuyo nombre "
                    "contenga 'test' o 'prueba' (el esquema valdren se borra en cada corrida)", returncode=2)
    if not VALDREN_SQL.is_file():
        pytest.exit(f"No encuentro el SQL del esquema en {VALDREN_SQL} (variable VALDREN_SQL)", returncode=2)

    admin = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as con:
        con.exec_driver_sql("DROP SCHEMA IF EXISTS valdren CASCADE")
        con.connection.driver_connection.execute(_sql_sin_metacomandos(VALDREN_SQL))
        rol = con.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :r"),
                          {"r": TEST_APP_ROLE}).first()
    if rol is None:
        pytest.exit(f"El SQL no creó el rol {TEST_APP_ROLE} (variable TEST_APP_ROLE)", returncode=2)
    if rol.rolsuper or rol.rolbypassrls:
        pytest.exit(f"El rol {TEST_APP_ROLE} se salta el RLS: las pruebas de aislamiento no valdrían", returncode=2)
    with admin.connect() as con:
        if con.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": TEST_PLATAFORMA_ROLE}).first() is None:
            pytest.exit(f"El SQL no creó el rol {TEST_PLATAFORMA_ROLE} (variable TEST_PLATAFORMA_ROLE)", returncode=2)

    # La API de pruebas trabaja con el rol de la aplicación: el RLS se aplica como en producción.
    from sqlalchemy import event

    from app.database import engine

    @event.listens_for(engine, "connect")
    def _rol_app(dbapi_con, _registro):
        with dbapi_con.cursor() as cur:
            cur.execute(f'SET ROLE "{TEST_APP_ROLE}"')
        dbapi_con.commit()

    engine.dispose()

    from app.database_plataforma import engine_plataforma

    @event.listens_for(engine_plataforma(), "connect")
    def _rol_plataforma(dbapi_con, _registro):
        with dbapi_con.cursor() as cur:
            cur.execute(f'SET ROLE "{TEST_PLATAFORMA_ROLE}"')
        dbapi_con.commit()

    engine_plataforma().dispose()
    yield admin
    admin.dispose()


# ---------------------------------------------------------------------------
# Empresas de prueba
# ---------------------------------------------------------------------------
@dataclass
class EmpresaPrueba:
    id: uuid.UUID
    slug: str
    prefijo: str
    areas: dict[str, int] = field(default_factory=dict)       # codigo -> id
    categorias: dict[str, int] = field(default_factory=dict)  # codigo -> id

    @property
    def cabecera(self) -> dict:
        return {"X-Empresa": self.slug}


@pytest.fixture()
def nueva_empresa(bd_admin):
    """Crea empresas de prueba con las áreas y categorías de la empresa demo."""
    from sqlalchemy import text

    from evaluacion import taxonomia_demo

    def _crear(prefijo: str = "PRB") -> EmpresaPrueba:
        e = EmpresaPrueba(id=uuid.uuid4(), slug=f"prueba-{uuid.uuid4().hex[:10]}", prefijo=prefijo)
        with bd_admin.connect() as con, con.begin():
            # Se fija la empresa como lo hace la API, así funciona también si el usuario
            # administrador está sujeto al RLS (FORCE ROW LEVEL SECURITY).
            con.execute(text("SELECT set_config('app.empresa_id', :e, true)"), {"e": str(e.id)})
            con.execute(text(
                "INSERT INTO valdren.empresas (id, nombre, slug, estado, prefijo_radicado) "
                "VALUES (:id, :nombre, :slug, 'activa', :prefijo)"),
                {"id": e.id, "nombre": f"Empresa {e.slug}", "slug": e.slug, "prefijo": prefijo})
            for codigo, nombre in taxonomia_demo.AREAS.items():
                e.areas[codigo] = con.execute(text(
                    "INSERT INTO valdren.areas (empresa_id, codigo, nombre) VALUES (:e, :c, :n) RETURNING id"),
                    {"e": e.id, "c": codigo, "n": nombre}).scalar_one()
            for codigo, (nombre, descripcion, palabras, area) in taxonomia_demo.CATEGORIAS.items():
                e.categorias[codigo] = con.execute(text(
                    "INSERT INTO valdren.categorias (empresa_id, codigo, nombre, descripcion_ia, palabras_clave, area_id)"
                    " VALUES (:e, :c, :n, :d, :p, :a) RETURNING id"),
                    {"e": e.id, "c": codigo, "n": nombre, "d": descripcion, "p": list(palabras),
                     "a": e.areas[area]}).scalar_one()
        return e

    return _crear


@pytest.fixture()
def empresa(nueva_empresa) -> EmpresaPrueba:
    return nueva_empresa()


def cliente_http(empresa: EmpresaPrueba):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, headers=empresa.cabecera)


@pytest.fixture()
def client(empresa):
    """Cliente HTTP que trabaja dentro de la empresa de prueba (cabecera X-Empresa)."""
    with cliente_http(empresa) as c:
        yield c


# ---------------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------------
def crear_usuario(empresa: EmpresaPrueba, email: str, rol: str = "empleado", area_codigo: str | None = None) -> int:
    from app.database import sesion_para
    from app.models import Usuario
    from app.security import hash_password

    with sesion_para(empresa.id) as db:
        u = Usuario(nombre=email.split("@")[0].title(), email=email, rol=rol,
                    password_hash=hash_password("Clave1234"),
                    area_id=empresa.areas[area_codigo] if area_codigo else None)
        db.add(u)
        db.commit()
        return u.id


def auth(empresa: EmpresaPrueba, usuario_id: int, rol: str) -> dict:
    from app.security import crear_token

    return {"Authorization": f"Bearer {crear_token(usuario_id, rol, empresa.id)}"}


@pytest.fixture()
def crear_personal(empresa):
    """Crea un empleado o admin directamente en BD y devuelve sus encabezados de autenticación."""

    def _crear(email: str, rol: str = "empleado", area_codigo: str | None = None) -> dict:
        return auth(empresa, crear_usuario(empresa, email, rol, area_codigo), rol)

    return _crear


@pytest.fixture()
def cliente_auth(client):
    """Registra un ciudadano y devuelve sus encabezados de autenticación."""

    def _registrar(email: str = "ciudadano@correo.com") -> dict:
        r = client.post("/api/auth/registro",
                        json={"nombre": "Ciudadano Prueba", "email": email, "password": "Clave1234"})
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _registrar


@pytest.fixture()
def bd(empresa):
    """Sesión de base de datos dentro de la empresa de prueba (para verificar filas)."""
    from app.database import sesion_para

    with sesion_para(empresa.id) as s:
        yield s


# ---------------------------------------------------------------------------
# Consola de plataforma
# ---------------------------------------------------------------------------
@pytest.fixture()
def consola(bd_admin):
    """Cliente HTTP de la consola (sin X-Empresa)."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def operador(bd_admin):
    """Crea un operador de Valcode y devuelve sus datos y encabezados (token de plataforma)."""
    from app.database_plataforma import sesion_plataforma
    from app.security import crear_token_plataforma
    from app.services.plataforma import crear_operador

    with sesion_plataforma() as db:
        op, clave = crear_operador(db, "Operadora Valcode", f"op-{uuid.uuid4().hex[:8]}@valcode.co",
                                   "ClaveOperador123")
    return {"id": op.id, "email": op.email, "clave": clave,
            "headers": {"Authorization": f"Bearer {crear_token_plataforma(op.id)}"}}
