-- =====================================================================
-- Valdren AI · Seguridad multiempresa (Row Level Security)
-- ---------------------------------------------------------------------
-- Roles:
--   dueño del esquema      → el usuario que corre las migraciones (POSTGRES_USER).
--   valdren_app            → el que usa FastAPI y el worker de IA. SIN bypass de RLS:
--                            solo ve la empresa que se fije en la transacción con
--                              SET LOCAL app.empresa_id = '<uuid>';
--   valdren_plataforma     → consola de Valcode y reportes globales (BYPASSRLS).
--
-- Si a una consulta se le olvida fijar la empresa, NO ve nada (0 filas)
-- y cualquier INSERT falla. Nunca se filtran datos de otra empresa.
-- =====================================================================

BEGIN;
SET search_path = valdren, public;

-- ---------------------------------------------------------------------
-- Roles (contraseñas de desarrollo: cámbialas en producción)
-- ---------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'valdren_app') THEN
    CREATE ROLE valdren_app LOGIN PASSWORD 'app_dev_cambiar' NOBYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'valdren_plataforma') THEN
    CREATE ROLE valdren_plataforma LOGIN PASSWORD 'plataforma_dev_cambiar' BYPASSRLS;
  END IF;
END $$;

REVOKE ALL ON SCHEMA valdren FROM PUBLIC;
GRANT USAGE ON SCHEMA valdren TO valdren_app, valdren_plataforma;
ALTER ROLE valdren_app        SET search_path = valdren, public;
ALTER ROLE valdren_plataforma SET search_path = valdren, public;

-- Empresa de la transacción actual (NULL si no se fijó)
CREATE OR REPLACE FUNCTION app_empresa_id() RETURNS uuid
LANGUAGE sql STABLE AS $$
  SELECT NULLIF(current_setting('app.empresa_id', true), '')::uuid
$$;

-- ---------------------------------------------------------------------
-- RLS en todas las tablas de empresa
-- ---------------------------------------------------------------------
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'sedes','usuarios','areas','equipos','usuario_roles','consentimientos',
    'categorias','politicas_plazo','plantillas_respuesta','consecutivos',
    'pqrs','clasificaciones','respuestas','consultas_internas','adjuntos',
    'historial_pqrs','auditoria','empresa_modulos'
  ] LOOP
    EXECUTE format('ALTER TABLE valdren.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE valdren.%I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY aislamiento_empresa ON valdren.%I
         USING (empresa_id = valdren.app_empresa_id())
         WITH CHECK (empresa_id = valdren.app_empresa_id())', t);
  END LOOP;
END $$;

-- La empresa solo se ve a sí misma.
ALTER TABLE empresas ENABLE ROW LEVEL SECURITY;
ALTER TABLE empresas FORCE ROW LEVEL SECURITY;
CREATE POLICY aislamiento_empresa ON empresas
  USING (id = valdren.app_empresa_id());

-- El dueño del esquema (migraciones, triggers SECURITY DEFINER) trabaja sin filtro.
DO $$
DECLARE t text; v_owner text := current_user;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'empresas','sedes','usuarios','areas','equipos','usuario_roles','consentimientos',
    'categorias','politicas_plazo','plantillas_respuesta','consecutivos',
    'pqrs','clasificaciones','respuestas','consultas_internas','adjuntos',
    'historial_pqrs','auditoria','empresa_modulos'
  ] LOOP
    EXECUTE format('CREATE POLICY acceso_dueno ON valdren.%I TO %I USING (true) WITH CHECK (true)', t, v_owner);
  END LOOP;
END $$;

-- ---------------------------------------------------------------------
-- Permisos de la aplicación (mínimo necesario)
-- ---------------------------------------------------------------------
GRANT SELECT ON planes, modulos, plan_modulos, festivos, empresas, empresa_modulos TO valdren_app;
GRANT UPDATE (marca, configuracion) ON empresas TO valdren_app;   -- admin de empresa edita su marca

GRANT SELECT, INSERT, UPDATE ON
  sedes, usuarios, areas, equipos, categorias, politicas_plazo,
  plantillas_respuesta, pqrs, respuestas, consultas_internas, adjuntos
TO valdren_app;
GRANT DELETE ON usuario_roles, equipos, politicas_plazo, plantillas_respuesta, adjuntos TO valdren_app;
GRANT SELECT, INSERT ON usuario_roles TO valdren_app;

-- Registros legales: solo leer e insertar (y los triggers impiden cambiarlos)
GRANT SELECT, INSERT ON historial_pqrs, auditoria, clasificaciones, consentimientos TO valdren_app;

-- consecutivos: sin acceso directo; se usa siguiente_radicado()
GRANT SELECT ON modulos_efectivos, uso_mensual, pqrs_semaforo TO valdren_app;
GRANT EXECUTE ON FUNCTION app_empresa_id(), sumar_dias_habiles(date,integer,char),
  dias_habiles_entre(date,date,char) TO valdren_app;
REVOKE EXECUTE ON FUNCTION purgar_empresa(uuid) FROM PUBLIC;

-- Plataforma: todo, menos borrar registros legales
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA valdren TO valdren_plataforma;
REVOKE UPDATE, DELETE ON historial_pqrs, auditoria FROM valdren_plataforma;

-- ---------------------------------------------------------------------
-- Funciones puente (SECURITY DEFINER): lo único que cruza empresas
-- ---------------------------------------------------------------------

-- Login por subdominio: antes de saber la empresa, la API la resuelve aquí.
-- Solo devuelve datos públicos.
CREATE OR REPLACE FUNCTION empresa_por_slug(p_slug text)
RETURNS TABLE (id uuid, nombre text, estado estado_empresa, marca jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = valdren, public AS $$
  SELECT e.id, e.nombre, e.estado, e.marca
    FROM empresas e
   WHERE e.slug = lower(p_slug)
     AND e.estado IN ('demo','piloto','activa')
$$;

-- Cola de IA sin Redis: el worker toma la siguiente PQRS pendiente de
-- CUALQUIER empresa de forma segura entre varios workers (SKIP LOCKED),
-- la marca 'procesando' y devuelve a qué empresa pertenece. Después el
-- worker fija app.empresa_id y trabaja con RLS como cualquier petición.
CREATE OR REPLACE FUNCTION tomar_trabajo_ia(p_max_intentos smallint DEFAULT 3)
RETURNS TABLE (empresa_id uuid, pqrs_id bigint)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = valdren, public AS $$
  UPDATE pqrs p
     SET estado_ia = 'procesando', intentos_ia = p.intentos_ia + 1
   WHERE p.id = (
         SELECT q.id FROM pqrs q
           JOIN empresas e ON e.id = q.empresa_id AND e.estado IN ('demo','piloto','activa')
          WHERE q.estado_ia = 'pendiente' AND q.intentos_ia < p_max_intentos
          ORDER BY q.creado_en
          FOR UPDATE OF q SKIP LOCKED
          LIMIT 1)
  RETURNING p.empresa_id, p.id
$$;

-- Si un worker se cae a mitad de clasificación, se devuelve a la cola.
CREATE OR REPLACE FUNCTION liberar_trabajos_ia_colgados(p_minutos integer DEFAULT 10)
RETURNS integer
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = valdren, public AS $$
  WITH x AS (
    UPDATE pqrs SET estado_ia = 'pendiente'
     WHERE estado_ia = 'procesando' AND actualizado_en < now() - make_interval(mins => p_minutos)
    RETURNING 1)
  SELECT count(*)::integer FROM x
$$;

REVOKE EXECUTE ON FUNCTION empresa_por_slug(text), tomar_trabajo_ia(smallint),
  liberar_trabajos_ia_colgados(integer), siguiente_radicado(uuid, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION empresa_por_slug(text), tomar_trabajo_ia(smallint),
  liberar_trabajos_ia_colgados(integer) TO valdren_app;

-- El trigger de radicación llama a siguiente_radicado como dueño; la app no la invoca.
ALTER FUNCTION tg_pqrs_al_radicar() SECURITY DEFINER SET search_path = valdren, public;

COMMIT;
