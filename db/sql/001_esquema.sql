-- =====================================================================
-- Valdren AI · Esquema MVP multiempresa (PostgreSQL 16)
-- ---------------------------------------------------------------------
-- Dos niveles de tablas:
--   1. PLATAFORMA: las administra Valcode (planes, módulos, empresas,
--      festivos). No llevan empresa_id.
--   2. EMPRESA (tenant): todo lo operativo. TODAS llevan empresa_id y
--      quedan protegidas con Row Level Security en 002_seguridad_rls.sql.
--
-- Regla de oro: las llaves foráneas entre tablas de empresa incluyen
-- empresa_id, así es IMPOSIBLE que una PQRS de la empresa A apunte a un
-- área o usuario de la empresa B, aunque el código tenga un error.
-- =====================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS citext;     -- correos sin distinguir mayúsculas
CREATE EXTENSION IF NOT EXISTS unaccent;   -- búsqueda sin tildes

CREATE SCHEMA IF NOT EXISTS valdren;
SET search_path = valdren, public;

-- ---------------------------------------------------------------------
-- Tipos (catálogos cerrados)
-- ---------------------------------------------------------------------
CREATE TYPE estado_empresa  AS ENUM ('prospecto','demo','piloto','activa','suspendida','cancelada');
CREATE TYPE tipo_usuario    AS ENUM ('interno','ciudadano');
CREATE TYPE rol_empresa     AS ENUM ('admin_empresa','coordinador','jefe_area','gestor','revisor','auditor','ciudadano');
CREATE TYPE tipo_pqrs       AS ENUM ('peticion','queja','reclamo','sugerencia','denuncia','felicitacion');
CREATE TYPE prioridad_pqrs  AS ENUM ('critica','alta','media','baja');
CREATE TYPE canal_pqrs      AS ENUM ('web','correo','whatsapp','telefono','presencial','widget','api');
CREATE TYPE estado_pqrs     AS ENUM (
  'radicada',             -- recién entra
  'en_area',              -- tiene área, sin responsable
  'asignada',             -- tiene responsable
  'en_gestion',           -- el gestor trabaja en ella
  'esperando_ciudadano',  -- Ley 1755 art. 17: plazo suspendido
  'en_revision',          -- respuesta esperando aprobación
  'respondida',
  'cerrada',
  'trasladada'            -- remitida a otra entidad por competencia
);
CREATE TYPE estado_ia       AS ENUM ('pendiente','procesando','completada','fallida','omitida');
CREATE TYPE origen_clasif   AS ENUM ('ia','reglas','humano');
CREATE TYPE estrategia_asig AS ENUM ('manual','autoservicio','rotacion','carga');
CREATE TYPE estado_respuesta AS ENUM ('borrador','en_revision','aprobada','rechazada','enviada');

-- ---------------------------------------------------------------------
-- Utilidades
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION tg_actualizado_en() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.actualizado_en := now();
  RETURN NEW;
END $$;

-- =====================================================================
-- 1. PLATAFORMA (Valcode)
-- =====================================================================

CREATE TABLE planes (
  id                 smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  codigo             text NOT NULL UNIQUE,          -- basico, pro, empresarial
  nombre             text NOT NULL,
  precio_mensual_cop numeric(12,0) NOT NULL CHECK (precio_mensual_cop >= 0),
  limite_pqrs_mes    integer,                       -- NULL = ilimitado
  limite_usuarios    integer,
  activo             boolean NOT NULL DEFAULT true
);

CREATE TABLE modulos (
  codigo      text PRIMARY KEY,                     -- canal_whatsapp, ia_borrador, ...
  nombre      text NOT NULL,
  descripcion text NOT NULL,
  es_nucleo   boolean NOT NULL DEFAULT false        -- el núcleo no se puede apagar
);

CREATE TABLE plan_modulos (
  plan_id        smallint NOT NULL REFERENCES planes(id) ON DELETE CASCADE,
  modulo_codigo  text     NOT NULL REFERENCES modulos(codigo),
  PRIMARY KEY (plan_id, modulo_codigo)
);

CREATE TABLE empresas (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nombre           text NOT NULL,
  nit              text UNIQUE,
  slug             text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$'), -- subdominio
  sector           text NOT NULL DEFAULT 'general', -- salud, servicios_publicos, propiedad_horizontal, ...
  estado           estado_empresa NOT NULL DEFAULT 'prospecto',
  plan_id          smallint REFERENCES planes(id),
  piloto_hasta     date,
  prefijo_radicado text NOT NULL DEFAULT 'PQRS' CHECK (prefijo_radicado ~ '^[A-Z0-9]{2,8}$'),
  zona_horaria     text NOT NULL DEFAULT 'America/Bogota',
  pais             char(2) NOT NULL DEFAULT 'CO',
  marca            jsonb NOT NULL DEFAULT '{}'::jsonb,  -- logo, colores
  configuracion    jsonb NOT NULL DEFAULT '{}'::jsonb,  -- ajustes menores sin migración
  creado_en        timestamptz NOT NULL DEFAULT now(),
  actualizado_en   timestamptz NOT NULL DEFAULT now(),
  CHECK (estado <> 'piloto' OR piloto_hasta IS NOT NULL)
);
CREATE TRIGGER empresas_actualizado BEFORE UPDATE ON empresas
  FOR EACH ROW EXECUTE FUNCTION tg_actualizado_en();

-- Módulos activos por empresa: el plan da los de base, aquí se agregan
-- o se quitan excepciones (por ejemplo, WhatsApp de prueba en un piloto).
CREATE TABLE empresa_modulos (
  empresa_id     uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  modulo_codigo  text NOT NULL REFERENCES modulos(codigo),
  activo         boolean NOT NULL,
  hasta          date,                                -- activación temporal
  PRIMARY KEY (empresa_id, modulo_codigo)
);

CREATE TABLE festivos (
  pais    char(2) NOT NULL DEFAULT 'CO',
  fecha   date    NOT NULL,
  nombre  text    NOT NULL,
  PRIMARY KEY (pais, fecha)
);

-- Personal de Valcode (consola de plataforma). Separado de los usuarios
-- de las empresas a propósito: nunca comparten tabla ni sesión.
CREATE TABLE operadores_plataforma (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  nombre         text NOT NULL,
  email          citext NOT NULL UNIQUE,
  password_hash  text NOT NULL,
  activo         boolean NOT NULL DEFAULT true,
  creado_en      timestamptz NOT NULL DEFAULT now()
);

-- =====================================================================
-- 2. EMPRESA (tenant). Todas con empresa_id + RLS.
-- =====================================================================

-- ----- Organización ----------------------------------------------------
CREATE TABLE sedes (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id  uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  nombre      text NOT NULL,
  ciudad      text,
  activo      boolean NOT NULL DEFAULT true,
  UNIQUE (empresa_id, id),
  UNIQUE (empresa_id, nombre)
);

CREATE TABLE usuarios (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id      uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  tipo            tipo_usuario NOT NULL,
  nombre          text NOT NULL,
  email           citext NOT NULL,
  documento       text,                    -- cédula / NIT del ciudadano (opcional)
  telefono        text,
  password_hash   text,                    -- NULL si entra por SSO o enlace mágico
  activo          boolean NOT NULL DEFAULT true,
  ultimo_acceso   timestamptz,
  creado_en       timestamptz NOT NULL DEFAULT now(),
  actualizado_en  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (empresa_id, id),
  UNIQUE (empresa_id, email)               -- el mismo correo puede existir en dos empresas
);
CREATE TRIGGER usuarios_actualizado BEFORE UPDATE ON usuarios
  FOR EACH ROW EXECUTE FUNCTION tg_actualizado_en();

CREATE TABLE areas (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id       uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  codigo           text NOT NULL CHECK (codigo ~ '^[a-z0-9_]+$'),
  nombre           text NOT NULL,
  sede_id          bigint,
  jefe_id          bigint,
  estrategia       estrategia_asig NOT NULL DEFAULT 'autoservicio',
  horas_para_escalar integer NOT NULL DEFAULT 24 CHECK (horas_para_escalar > 0), -- sin tomar → avisa al jefe
  activo           boolean NOT NULL DEFAULT true,
  UNIQUE (empresa_id, id),
  UNIQUE (empresa_id, codigo),
  FOREIGN KEY (empresa_id, sede_id) REFERENCES sedes (empresa_id, id),
  FOREIGN KEY (empresa_id, jefe_id) REFERENCES usuarios (empresa_id, id)
);

CREATE TABLE equipos (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id  uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  area_id     bigint NOT NULL,
  nombre      text NOT NULL,
  UNIQUE (empresa_id, id),
  UNIQUE (empresa_id, area_id, nombre),
  FOREIGN KEY (empresa_id, area_id) REFERENCES areas (empresa_id, id) ON DELETE CASCADE
);

-- Una persona puede tener varios roles; jefe_area/gestor van atados a un área.
CREATE TABLE usuario_roles (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id  uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  usuario_id  bigint NOT NULL,
  rol         rol_empresa NOT NULL,
  area_id     bigint,
  equipo_id   bigint,
  FOREIGN KEY (empresa_id, usuario_id) REFERENCES usuarios (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, area_id)    REFERENCES areas    (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, equipo_id)  REFERENCES equipos  (empresa_id, id) ON DELETE SET NULL (equipo_id),
  CHECK (rol NOT IN ('jefe_area','gestor') OR area_id IS NOT NULL)
);
CREATE UNIQUE INDEX usuario_roles_unico
  ON usuario_roles (empresa_id, usuario_id, rol, COALESCE(area_id, 0));

-- Ley 1581 de 2012: prueba de la autorización de tratamiento de datos.
CREATE TABLE consentimientos (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id       uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  usuario_id       bigint NOT NULL,
  version_politica text NOT NULL,
  aceptado_en      timestamptz NOT NULL DEFAULT now(),
  ip               inet,
  user_agent       text,
  FOREIGN KEY (empresa_id, usuario_id) REFERENCES usuarios (empresa_id, id) ON DELETE CASCADE
);

-- ----- Taxonomía y reglas (lo que cada empresa configura) --------------
-- Categoría = qué temas existen. area_id = matriz de competencias:
-- qué área atiende esa categoría. descripcion_ia se inyecta en el prompt.
CREATE TABLE categorias (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id      uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  codigo          text NOT NULL CHECK (codigo ~ '^[a-z0-9_]+$'),
  nombre          text NOT NULL,
  descripcion_ia  text,
  palabras_clave  text[] NOT NULL DEFAULT '{}',   -- respaldo cuando la IA falla
  area_id         bigint,
  activo          boolean NOT NULL DEFAULT true,
  UNIQUE (empresa_id, id),
  UNIQUE (empresa_id, codigo),
  FOREIGN KEY (empresa_id, area_id) REFERENCES areas (empresa_id, id)
);

-- Plazos de respuesta por tipo (y opcionalmente por categoría).
-- Ley 1755 de 2015: peticiones 15 días hábiles; documentos 10; consultas 30.
CREATE TABLE politicas_plazo (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id     uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  tipo           tipo_pqrs NOT NULL,
  categoria_id   bigint,
  dias_habiles   smallint NOT NULL CHECK (dias_habiles BETWEEN 1 AND 90),
  dias_alerta    smallint NOT NULL DEFAULT 3 CHECK (dias_alerta >= 0),
  FOREIGN KEY (empresa_id, categoria_id) REFERENCES categorias (empresa_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX politicas_plazo_unica
  ON politicas_plazo (empresa_id, tipo, COALESCE(categoria_id, 0));

CREATE TABLE plantillas_respuesta (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id    uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  nombre        text NOT NULL,
  cuerpo        text NOT NULL,            -- admite {{nombre}}, {{radicado}}, ...
  categoria_id  bigint,
  activo        boolean NOT NULL DEFAULT true,
  creado_en     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (empresa_id, nombre),
  FOREIGN KEY (empresa_id, categoria_id) REFERENCES categorias (empresa_id, id) ON DELETE SET NULL (categoria_id)
);

-- ----- PQRS ------------------------------------------------------------
-- Consecutivo de radicado por empresa y año (sin huecos por concurrencia).
CREATE TABLE consecutivos (
  empresa_id  uuid     NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  anio        smallint NOT NULL,
  ultimo      integer  NOT NULL DEFAULT 0,
  PRIMARY KEY (empresa_id, anio)
);

CREATE TABLE pqrs (
  id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id            uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  radicado              text NOT NULL,
  asunto                text NOT NULL CHECK (char_length(asunto) BETWEEN 3 AND 150),
  descripcion           text NOT NULL CHECK (char_length(descripcion) BETWEEN 20 AND 4000),
  canal                 canal_pqrs NOT NULL DEFAULT 'web',
  ciudadano_id          bigint NOT NULL,
  sede_id               bigint,
  datos_extra           jsonb NOT NULL DEFAULT '{}'::jsonb,  -- campos personalizados de la empresa

  -- Clasificación vigente (el detalle de cada intento queda en clasificaciones)
  tipo                  tipo_pqrs,
  categoria_id          bigint,
  prioridad             prioridad_pqrs,
  resumen               text,
  clasificado_por       origen_clasif,
  estado_ia             estado_ia NOT NULL DEFAULT 'pendiente',
  intentos_ia           smallint NOT NULL DEFAULT 0,

  -- Flujo
  estado                estado_pqrs NOT NULL DEFAULT 'radicada',
  area_id               bigint,
  asignado_a_id         bigint,

  -- Plazos (Ley 1755)
  fecha_vencimiento     date NOT NULL,
  vencimiento_original  date NOT NULL,
  prorrogada            boolean NOT NULL DEFAULT false,
  suspendida_desde      date,              -- mientras está 'esperando_ciudadano'

  creado_en             timestamptz NOT NULL DEFAULT now(),
  actualizado_en        timestamptz NOT NULL DEFAULT now(),
  respondida_en         timestamptz,
  cerrada_en            timestamptz,

  busqueda tsvector GENERATED ALWAYS AS (
    to_tsvector('spanish', coalesce(radicado,'') || ' ' || asunto || ' ' || descripcion)
  ) STORED,

  UNIQUE (empresa_id, id),
  UNIQUE (empresa_id, radicado),
  FOREIGN KEY (empresa_id, ciudadano_id)  REFERENCES usuarios   (empresa_id, id),
  FOREIGN KEY (empresa_id, asignado_a_id) REFERENCES usuarios   (empresa_id, id),
  FOREIGN KEY (empresa_id, area_id)       REFERENCES areas      (empresa_id, id),
  FOREIGN KEY (empresa_id, categoria_id)  REFERENCES categorias (empresa_id, id),
  FOREIGN KEY (empresa_id, sede_id)       REFERENCES sedes      (empresa_id, id),
  CHECK (estado <> 'esperando_ciudadano' OR suspendida_desde IS NOT NULL),
  CHECK (estado NOT IN ('asignada','en_gestion','en_revision') OR asignado_a_id IS NOT NULL)
);
CREATE TRIGGER pqrs_actualizado BEFORE UPDATE ON pqrs
  FOR EACH ROW EXECUTE FUNCTION tg_actualizado_en();

-- Índices pensados para las pantallas reales
CREATE INDEX pqrs_bandeja      ON pqrs (empresa_id, estado, prioridad, creado_en);       -- Bandeja
CREATE INDEX pqrs_por_area     ON pqrs (empresa_id, area_id, estado);                     -- Bandeja del área
CREATE INDEX pqrs_mis_casos    ON pqrs (empresa_id, asignado_a_id) WHERE estado NOT IN ('respondida','cerrada','trasladada');
CREATE INDEX pqrs_ciudadano    ON pqrs (empresa_id, ciudadano_id, creado_en DESC);        -- Mis solicitudes
CREATE INDEX pqrs_vencimiento  ON pqrs (empresa_id, fecha_vencimiento) WHERE estado NOT IN ('respondida','cerrada','trasladada');
CREATE INDEX pqrs_cola_ia      ON pqrs (creado_en) WHERE estado_ia = 'pendiente';         -- worker de IA
CREATE INDEX pqrs_busqueda     ON pqrs USING gin (busqueda);

-- Cada ejecución de la IA (o corrección humana) queda registrada:
-- alimenta la métrica "% corrección humana" y los ejemplos para el prompt.
CREATE TABLE clasificaciones (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id     uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  pqrs_id        bigint NOT NULL,
  origen         origen_clasif NOT NULL,
  modelo         text,                       -- llama3.2:3b, reglas-v1, ...
  tipo           tipo_pqrs,
  categoria_id   bigint,
  prioridad      prioridad_pqrs,
  resumen        text,
  justificacion  text,
  confianza      numeric(4,3) CHECK (confianza BETWEEN 0 AND 1),
  duracion_ms    integer,
  error          text,
  respuesta_cruda jsonb,                     -- salida del modelo, para depurar
  usuario_id     bigint,                     -- quien corrigió (origen = humano)
  creado_en      timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (empresa_id, pqrs_id)      REFERENCES pqrs       (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, categoria_id) REFERENCES categorias (empresa_id, id),
  FOREIGN KEY (empresa_id, usuario_id)   REFERENCES usuarios   (empresa_id, id)
);
CREATE INDEX clasificaciones_pqrs ON clasificaciones (empresa_id, pqrs_id, creado_en);

CREATE TABLE respuestas (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id       uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  pqrs_id          bigint NOT NULL,
  autor_id         bigint NOT NULL,
  cuerpo           text NOT NULL,
  es_nota_interna  boolean NOT NULL DEFAULT false,
  estado           estado_respuesta NOT NULL DEFAULT 'borrador',
  generada_por_ia  boolean NOT NULL DEFAULT false,
  revisor_id       bigint,
  revisada_en      timestamptz,
  enviada_en       timestamptz,
  creado_en        timestamptz NOT NULL DEFAULT now(),
  UNIQUE (empresa_id, id),
  FOREIGN KEY (empresa_id, pqrs_id)    REFERENCES pqrs     (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, autor_id)   REFERENCES usuarios (empresa_id, id),
  FOREIGN KEY (empresa_id, revisor_id) REFERENCES usuarios (empresa_id, id),
  CHECK (NOT es_nota_interna OR estado IN ('borrador','enviada'))
);
CREATE INDEX respuestas_pqrs ON respuestas (empresa_id, pqrs_id, creado_en);

-- Apoyo pedido a otra área: el caso sigue siendo del área original.
CREATE TABLE consultas_internas (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id        uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  pqrs_id           bigint NOT NULL,
  area_consultada_id bigint NOT NULL,
  solicitada_por_id bigint NOT NULL,
  pregunta          text NOT NULL,
  respuesta         text,
  respondida_por_id bigint,
  creado_en         timestamptz NOT NULL DEFAULT now(),
  respondida_en     timestamptz,
  FOREIGN KEY (empresa_id, pqrs_id)            REFERENCES pqrs     (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, area_consultada_id) REFERENCES areas    (empresa_id, id),
  FOREIGN KEY (empresa_id, solicitada_por_id)  REFERENCES usuarios (empresa_id, id),
  FOREIGN KEY (empresa_id, respondida_por_id)  REFERENCES usuarios (empresa_id, id)
);

CREATE TABLE adjuntos (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id     uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  pqrs_id        bigint NOT NULL,
  respuesta_id   bigint,
  nombre         text NOT NULL,
  tipo_mime      text NOT NULL,
  tamano_bytes   bigint NOT NULL CHECK (tamano_bytes BETWEEN 1 AND 26214400), -- 25 MB
  ruta           text NOT NULL,     -- clave en S3/MinIO: {empresa_id}/{pqrs_id}/{uuid}
  sha256         text,
  subido_por_id  bigint,
  creado_en      timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (empresa_id, pqrs_id)       REFERENCES pqrs       (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, respuesta_id)  REFERENCES respuestas (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, subido_por_id) REFERENCES usuarios   (empresa_id, id)
);

-- Historial: solo inserción (ver trigger más abajo). Es la trazabilidad legal.
CREATE TABLE historial_pqrs (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id        uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  pqrs_id           bigint NOT NULL,
  usuario_id        bigint,                  -- NULL = sistema
  evento            text NOT NULL,           -- radicada, clasificada, asignada, estado, respuesta, nota, prorroga, ...
  detalle           text NOT NULL,
  estado_anterior   estado_pqrs,
  estado_nuevo      estado_pqrs,
  visible_ciudadano boolean NOT NULL DEFAULT false,
  datos             jsonb NOT NULL DEFAULT '{}'::jsonb,
  creado_en         timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (empresa_id, pqrs_id)    REFERENCES pqrs     (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, usuario_id) REFERENCES usuarios (empresa_id, id)
);
CREATE INDEX historial_pqrs_caso ON historial_pqrs (empresa_id, pqrs_id, creado_en);

-- Quién vio o cambió qué (auditoría de acceso, Ley 1581).
CREATE TABLE auditoria (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id  uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  usuario_id  bigint,
  accion      text NOT NULL,               -- ver_pqrs, exportar, cambiar_rol, ...
  entidad     text NOT NULL,
  entidad_id  text,
  ip          inet,
  creado_en   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX auditoria_fecha ON auditoria (empresa_id, creado_en DESC);

-- ---------------------------------------------------------------------
-- Inmutabilidad del historial y la auditoría
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION tg_solo_insercion() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% es de solo inserción: no se puede %', TG_TABLE_NAME, lower(TG_OP)
    USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE TRIGGER historial_inmutable BEFORE UPDATE OR DELETE ON historial_pqrs
  FOR EACH ROW EXECUTE FUNCTION tg_solo_insercion();
CREATE TRIGGER auditoria_inmutable BEFORE UPDATE OR DELETE ON auditoria
  FOR EACH ROW EXECUTE FUNCTION tg_solo_insercion();
-- Consecuencia buscada: una PQRS con historial no se puede borrar. El único
-- camino para retirar datos es purgar_empresa() (más abajo), al terminar un
-- contrato, ejecutada por el dueño del esquema.

-- =====================================================================
-- 3. Reglas de negocio en la base de datos
-- =====================================================================

-- Suma N días hábiles a una fecha (excluye sábados, domingos y festivos).
-- Ley 1755: el término empieza a contar el día hábil siguiente a la radicación.
CREATE OR REPLACE FUNCTION sumar_dias_habiles(desde date, dias integer, p_pais char(2) DEFAULT 'CO')
RETURNS date LANGUAGE plpgsql STABLE AS $$
DECLARE
  d date := desde;
  n integer := 0;
BEGIN
  IF dias < 0 THEN RAISE EXCEPTION 'dias debe ser >= 0'; END IF;
  WHILE n < dias LOOP
    d := d + 1;
    IF extract(isodow FROM d) < 6
       AND NOT EXISTS (SELECT 1 FROM valdren.festivos f WHERE f.pais = p_pais AND f.fecha = d) THEN
      n := n + 1;
    END IF;
  END LOOP;
  RETURN d;
END $$;

-- Días hábiles entre dos fechas (para "te quedan X días hábiles").
CREATE OR REPLACE FUNCTION dias_habiles_entre(desde date, hasta date, p_pais char(2) DEFAULT 'CO')
RETURNS integer LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN hasta <= desde THEN -(
           SELECT count(*) FROM generate_series(hasta + 1, desde, interval '1 day') g(d)
           WHERE extract(isodow FROM g.d) < 6
             AND NOT EXISTS (SELECT 1 FROM valdren.festivos f WHERE f.pais = p_pais AND f.fecha = g.d::date))::integer
         ELSE (
           SELECT count(*) FROM generate_series(desde + 1, hasta, interval '1 day') g(d)
           WHERE extract(isodow FROM g.d) < 6
             AND NOT EXISTS (SELECT 1 FROM valdren.festivos f WHERE f.pais = p_pais AND f.fecha = g.d::date))::integer
         END
$$;

-- Radicado atómico: PREFIJO-AAAA-NNNNNN, consecutivo propio de cada empresa.
-- SECURITY DEFINER porque consecutivos no se expone a la aplicación.
CREATE OR REPLACE FUNCTION siguiente_radicado(p_empresa uuid, p_fecha timestamptz DEFAULT now())
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = valdren, public AS $$
DECLARE
  v_anio smallint;
  v_num  integer;
  v_pref text;
  v_tz   text;
BEGIN
  SELECT prefijo_radicado, zona_horaria INTO v_pref, v_tz FROM empresas WHERE id = p_empresa;
  IF v_pref IS NULL THEN RAISE EXCEPTION 'Empresa % no existe', p_empresa; END IF;
  v_anio := extract(year FROM p_fecha AT TIME ZONE v_tz);

  INSERT INTO consecutivos (empresa_id, anio, ultimo) VALUES (p_empresa, v_anio, 1)
  ON CONFLICT (empresa_id, anio) DO UPDATE SET ultimo = consecutivos.ultimo + 1
  RETURNING ultimo INTO v_num;

  RETURN format('%s-%s-%s', v_pref, v_anio, lpad(v_num::text, 6, '0'));
END $$;

-- Al radicar: asigna radicado y calcula el vencimiento si el backend no lo envió.
-- Mientras la IA no clasifica, se usa el plazo general de peticiones.
CREATE OR REPLACE FUNCTION tg_pqrs_al_radicar() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_dias smallint;
  v_tz   text;
  v_pais char(2);
BEGIN
  SELECT zona_horaria, pais INTO v_tz, v_pais FROM valdren.empresas WHERE id = NEW.empresa_id;

  IF NEW.radicado IS NULL THEN
    NEW.radicado := valdren.siguiente_radicado(NEW.empresa_id, NEW.creado_en);
  END IF;

  IF NEW.fecha_vencimiento IS NULL THEN
    SELECT p.dias_habiles INTO v_dias
      FROM valdren.politicas_plazo p
     WHERE p.empresa_id = NEW.empresa_id
       AND p.tipo = COALESCE(NEW.tipo, 'peticion')
       AND p.categoria_id IS NOT DISTINCT FROM NULL
     LIMIT 1;
    NEW.fecha_vencimiento := valdren.sumar_dias_habiles(
      (NEW.creado_en AT TIME ZONE v_tz)::date, COALESCE(v_dias, 15), v_pais);
  END IF;

  NEW.vencimiento_original := COALESCE(NEW.vencimiento_original, NEW.fecha_vencimiento);
  RETURN NEW;
END $$;

CREATE TRIGGER pqrs_al_radicar BEFORE INSERT ON pqrs
  FOR EACH ROW EXECUTE FUNCTION tg_pqrs_al_radicar();

-- Retiro completo de una empresa (fin de contrato + plazo de retención).
-- Solo la usa la consola de Valcode con el rol administrador.
CREATE OR REPLACE FUNCTION purgar_empresa(p_empresa uuid) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  ALTER TABLE valdren.historial_pqrs DISABLE TRIGGER historial_inmutable;
  ALTER TABLE valdren.auditoria      DISABLE TRIGGER auditoria_inmutable;
  DELETE FROM valdren.empresas WHERE id = p_empresa;
  ALTER TABLE valdren.historial_pqrs ENABLE TRIGGER historial_inmutable;
  ALTER TABLE valdren.auditoria      ENABLE TRIGGER auditoria_inmutable;
END $$;

-- =====================================================================
-- 4. Vistas para pantallas y cobro
-- =====================================================================

-- Módulos efectivos de cada empresa = los del plan ± excepciones vigentes.
CREATE OR REPLACE VIEW modulos_efectivos WITH (security_invoker = true) AS
SELECT e.id AS empresa_id, m.codigo AS modulo_codigo
  FROM empresas e
  JOIN modulos m ON true
  LEFT JOIN plan_modulos pm ON pm.plan_id = e.plan_id AND pm.modulo_codigo = m.codigo
  LEFT JOIN empresa_modulos em ON em.empresa_id = e.id AND em.modulo_codigo = m.codigo
       AND (em.hasta IS NULL OR em.hasta >= current_date)
 WHERE m.es_nucleo
    OR COALESCE(em.activo, pm.modulo_codigo IS NOT NULL);

-- Uso mensual por empresa (medición para facturar).
CREATE OR REPLACE VIEW uso_mensual WITH (security_invoker = true) AS
WITH radicadas AS (
  SELECT empresa_id, date_trunc('month', creado_en)::date AS mes,
         count(*) AS pqrs_radicadas,
         count(*) FILTER (WHERE canal = 'whatsapp') AS pqrs_whatsapp
    FROM pqrs GROUP BY 1, 2
), ia AS (
  SELECT empresa_id, date_trunc('month', creado_en)::date AS mes, count(*) AS clasificaciones_ia
    FROM clasificaciones WHERE origen = 'ia' GROUP BY 1, 2
)
SELECT r.empresa_id, r.mes, r.pqrs_radicadas, r.pqrs_whatsapp,
       COALESCE(ia.clasificaciones_ia, 0) AS clasificaciones_ia
  FROM radicadas r
  LEFT JOIN ia ON ia.empresa_id = r.empresa_id AND ia.mes = r.mes;

-- Semáforo para la bandeja: días hábiles restantes de los casos abiertos.
CREATE OR REPLACE VIEW pqrs_semaforo WITH (security_invoker = true) AS
SELECT p.empresa_id, p.id, p.radicado, p.estado, p.fecha_vencimiento,
       dias_habiles_entre(current_date, p.fecha_vencimiento, e.pais) AS dias_habiles_restantes,
       CASE
         WHEN p.fecha_vencimiento < current_date THEN 'vencida'
         WHEN dias_habiles_entre(current_date, p.fecha_vencimiento, e.pais)
              <= COALESCE(pp.dias_alerta, 3) THEN 'por_vencer'
         ELSE 'a_tiempo'
       END AS semaforo
  FROM pqrs p
  JOIN empresas e ON e.id = p.empresa_id
  LEFT JOIN politicas_plazo pp ON pp.empresa_id = p.empresa_id
       AND pp.tipo = COALESCE(p.tipo, 'peticion') AND pp.categoria_id IS NULL
 WHERE p.estado NOT IN ('respondida','cerrada','trasladada');

COMMIT;
