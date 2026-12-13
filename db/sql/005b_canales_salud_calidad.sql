-- =====================================================================
-- Valdren AI · Migración 005 · PASO 2 de 2
--   A. Ciudadanos solo con celular (sin correo)
--   B. Plazos en horas y nivel de riesgo (sector salud)
--   C. Agrupación de duplicados y marcas de la IA
--   D. Ingreso desde formularios externos (claves API, sin duplicados)
--   E. Verificación por código (radicar sin cuenta)
--   F. Notificaciones (cola de envíos por correo / WhatsApp / SMS)
-- Todo en una transacción: si algo falla, no queda nada a medias.
-- =====================================================================
BEGIN;
SET search_path = valdren, public;

-- ---------------------------------------------------------------------
-- A. Ciudadanos sin correo (llegan por WhatsApp o teléfono)
-- ---------------------------------------------------------------------
ALTER TABLE usuarios ALTER COLUMN email DROP NOT NULL;
ALTER TABLE usuarios
  ADD COLUMN email_verificado    boolean NOT NULL DEFAULT false,
  ADD COLUMN telefono_verificado boolean NOT NULL DEFAULT false,
  ADD CONSTRAINT usuarios_contacto CHECK (email IS NOT NULL OR telefono IS NOT NULL);
CREATE UNIQUE INDEX usuarios_telefono_ciudadano
  ON usuarios (empresa_id, telefono) WHERE tipo = 'ciudadano' AND telefono IS NOT NULL;

-- ---------------------------------------------------------------------
-- B. Plazos en horas + nivel de riesgo
-- ---------------------------------------------------------------------
ALTER TABLE politicas_plazo
  ADD COLUMN unidad       unidad_plazo NOT NULL DEFAULT 'dias_habiles',
  ADD COLUMN horas        smallint CHECK (horas BETWEEN 1 AND 720),
  ADD COLUMN horas_alerta smallint NOT NULL DEFAULT 4 CHECK (horas_alerta >= 0),
  ADD COLUMN nivel_riesgo nivel_riesgo;
ALTER TABLE politicas_plazo ALTER COLUMN dias_habiles DROP NOT NULL;
ALTER TABLE politicas_plazo ADD CONSTRAINT politicas_plazo_unidad CHECK (
  (unidad = 'dias_habiles' AND dias_habiles IS NOT NULL) OR
  (unidad = 'horas'        AND horas        IS NOT NULL));

DROP INDEX politicas_plazo_unica;
CREATE UNIQUE INDEX politicas_plazo_unica ON politicas_plazo
  (empresa_id, tipo, categoria_id, nivel_riesgo) NULLS NOT DISTINCT;  -- requiere PostgreSQL 15+

ALTER TABLE pqrs
  ADD COLUMN nivel_riesgo nivel_riesgo,
  ADD COLUMN vence_en     timestamptz;          -- momento exacto (horas o fin del día hábil)
ALTER TABLE clasificaciones ADD COLUMN nivel_riesgo nivel_riesgo;

-- Rellena vence_en de las PQRS existentes: fin del día de su fecha de vencimiento
UPDATE pqrs p
   SET vence_en = ((p.fecha_vencimiento + time '23:59:59') AT TIME ZONE e.zona_horaria)
  FROM empresas e WHERE e.id = p.empresa_id AND p.vence_en IS NULL;
ALTER TABLE pqrs ALTER COLUMN vence_en SET NOT NULL;

CREATE INDEX pqrs_vence_en ON pqrs (empresa_id, vence_en)
  WHERE estado NOT IN ('respondida','cerrada','trasladada');
CREATE INDEX pqrs_riesgo_vital ON pqrs (empresa_id, vence_en)
  WHERE nivel_riesgo = 'vital' AND estado NOT IN ('respondida','cerrada','trasladada');

-- Calcula el vencimiento según la política más específica que aplique:
-- primero la de la categoría y el nivel de riesgo, luego las generales.
CREATE OR REPLACE FUNCTION calcular_vencimiento(
  p_empresa uuid, p_tipo tipo_pqrs, p_riesgo nivel_riesgo, p_categoria bigint, p_desde timestamptz)
RETURNS timestamptz LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = valdren, public AS $$
DECLARE
  v_pol  politicas_plazo%ROWTYPE;
  v_tz   text;
  v_pais char(2);
BEGIN
  SELECT zona_horaria, pais INTO v_tz, v_pais FROM empresas WHERE id = p_empresa;

  SELECT * INTO v_pol FROM politicas_plazo pp
   WHERE pp.empresa_id = p_empresa
     AND pp.tipo = COALESCE(p_tipo, 'peticion')
     AND (pp.categoria_id IS NULL OR pp.categoria_id = p_categoria)
     AND (pp.nivel_riesgo IS NULL OR pp.nivel_riesgo = p_riesgo)
   ORDER BY (pp.nivel_riesgo IS NOT NULL) DESC, (pp.categoria_id IS NOT NULL) DESC
   LIMIT 1;

  IF FOUND AND v_pol.unidad = 'horas' THEN
    RETURN p_desde + make_interval(hours => v_pol.horas);   -- horas corridas: no se detiene en festivos
  END IF;

  RETURN (sumar_dias_habiles((p_desde AT TIME ZONE v_tz)::date,
                             COALESCE(v_pol.dias_habiles, 15), v_pais)
          + time '23:59:59') AT TIME ZONE v_tz;
END $$;

-- El trigger de radicación ahora usa calcular_vencimiento()
CREATE OR REPLACE FUNCTION tg_pqrs_al_radicar() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = valdren, public AS $$
DECLARE
  v_tz text;
BEGIN
  SELECT zona_horaria INTO v_tz FROM empresas WHERE id = NEW.empresa_id;

  IF NEW.radicado IS NULL THEN
    NEW.radicado := siguiente_radicado(NEW.empresa_id, NEW.creado_en);
  END IF;

  IF NEW.vence_en IS NULL THEN
    IF NEW.fecha_vencimiento IS NOT NULL THEN       -- el backend fijó la fecha a mano
      NEW.vence_en := (NEW.fecha_vencimiento + time '23:59:59') AT TIME ZONE v_tz;
    ELSE
      NEW.vence_en := calcular_vencimiento(NEW.empresa_id, NEW.tipo, NEW.nivel_riesgo,
                                           NEW.categoria_id, NEW.creado_en);
    END IF;
  END IF;

  NEW.fecha_vencimiento    := (NEW.vence_en AT TIME ZONE v_tz)::date;
  NEW.vencimiento_original := COALESCE(NEW.vencimiento_original, NEW.fecha_vencimiento);
  RETURN NEW;
END $$;

-- Semáforo: ahora entiende plazos en horas (se agregan columnas al final)
CREATE OR REPLACE VIEW pqrs_semaforo WITH (security_invoker = true) AS
SELECT p.empresa_id, p.id, p.radicado, p.estado, p.fecha_vencimiento,
       dias_habiles_entre(current_date, p.fecha_vencimiento, e.pais) AS dias_habiles_restantes,
       CASE
         WHEN p.vence_en < now() THEN 'vencida'
         WHEN pp.unidad = 'horas'
              AND p.vence_en - now() <= make_interval(hours => pp.horas_alerta) THEN 'por_vencer'
         WHEN COALESCE(pp.unidad, 'dias_habiles') = 'dias_habiles'
              AND dias_habiles_entre(current_date, p.fecha_vencimiento, e.pais)
                  <= COALESCE(pp.dias_alerta, 3) THEN 'por_vencer'
         ELSE 'a_tiempo'
       END AS semaforo,
       p.vence_en,
       round(extract(epoch FROM p.vence_en - now()) / 3600.0, 1) AS horas_restantes,
       p.nivel_riesgo
  FROM pqrs p
  JOIN empresas e ON e.id = p.empresa_id
  LEFT JOIN LATERAL (
       SELECT * FROM politicas_plazo x
        WHERE x.empresa_id = p.empresa_id AND x.tipo = COALESCE(p.tipo, 'peticion')
          AND (x.categoria_id IS NULL OR x.categoria_id = p.categoria_id)
          AND (x.nivel_riesgo IS NULL OR x.nivel_riesgo = p.nivel_riesgo)
        ORDER BY (x.nivel_riesgo IS NOT NULL) DESC, (x.categoria_id IS NOT NULL) DESC
        LIMIT 1) pp ON true
 WHERE p.estado NOT IN ('respondida','cerrada','trasladada');

-- ---------------------------------------------------------------------
-- C. Duplicados y marcas de la IA
-- ---------------------------------------------------------------------
ALTER TABLE pqrs
  ADD COLUMN agrupada_en_id bigint,
  ADD COLUMN marcas         text[] NOT NULL DEFAULT '{}',   -- posible_duplicado, irrespetuoso, reiterativa
  ADD CONSTRAINT pqrs_agrupada_fk FOREIGN KEY (empresa_id, agrupada_en_id) REFERENCES pqrs (empresa_id, id),
  ADD CONSTRAINT pqrs_no_auto_agrupada CHECK (agrupada_en_id IS DISTINCT FROM id);
CREATE INDEX pqrs_agrupadas ON pqrs (empresa_id, agrupada_en_id) WHERE agrupada_en_id IS NOT NULL;

-- ---------------------------------------------------------------------
-- D. Formularios externos (Google Forms, Microsoft Forms, webhooks)
-- ---------------------------------------------------------------------
ALTER TABLE pqrs ADD COLUMN referencia_externa text;   -- id de la respuesta en el sistema de origen
CREATE UNIQUE INDEX pqrs_referencia_externa
  ON pqrs (empresa_id, canal, referencia_externa) WHERE referencia_externa IS NOT NULL;

CREATE TABLE claves_api (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id     uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  nombre         text NOT NULL,                 -- "Google Form sitio web"
  prefijo        text NOT NULL,                 -- primeros 8 caracteres, para reconocerla en pantalla
  hash_sha256    text NOT NULL UNIQUE,          -- nunca se guarda la clave completa
  creado_por_id  bigint,
  creado_en      timestamptz NOT NULL DEFAULT now(),
  ultimo_uso     timestamptz,
  revocada_en    timestamptz,
  UNIQUE (empresa_id, nombre),
  FOREIGN KEY (empresa_id, creado_por_id) REFERENCES usuarios (empresa_id, id)
);

-- ---------------------------------------------------------------------
-- E. Verificación por código (radicar sin cuenta)
-- ---------------------------------------------------------------------
CREATE TABLE verificaciones (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id   uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  canal        canal_notificacion NOT NULL,
  destino      text NOT NULL,                  -- correo o celular
  codigo_hash  text NOT NULL,                  -- nunca el código en texto plano
  proposito    text NOT NULL DEFAULT 'radicar' CHECK (proposito IN ('radicar','seguimiento','acceso')),
  intentos     smallint NOT NULL DEFAULT 0 CHECK (intentos <= 5),
  expira_en    timestamptz NOT NULL DEFAULT now() + interval '10 minutes',
  usado_en     timestamptz,
  ip           inet,
  creado_en    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX verificaciones_destino ON verificaciones (empresa_id, destino, creado_en DESC);

-- ---------------------------------------------------------------------
-- F. Notificaciones (cola de salida)
-- ---------------------------------------------------------------------
CREATE TABLE notificaciones (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id      uuid NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  pqrs_id         bigint,
  usuario_id      bigint,
  canal           canal_notificacion NOT NULL,
  destino         text NOT NULL,
  plantilla       text NOT NULL,                -- radicada, solicitud_informacion, respuesta, cierre, alerta_vencimiento, alerta_riesgo_vital
  datos           jsonb NOT NULL DEFAULT '{}'::jsonb,
  estado          estado_notificacion NOT NULL DEFAULT 'pendiente',
  intentos        smallint NOT NULL DEFAULT 0,
  error           text,
  programada_para timestamptz NOT NULL DEFAULT now(),
  enviada_en      timestamptz,
  creado_en       timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (empresa_id, pqrs_id)    REFERENCES pqrs     (empresa_id, id) ON DELETE CASCADE,
  FOREIGN KEY (empresa_id, usuario_id) REFERENCES usuarios (empresa_id, id)
);
CREATE INDEX notificaciones_cola ON notificaciones (programada_para) WHERE estado = 'pendiente';
CREATE INDEX notificaciones_pqrs ON notificaciones (empresa_id, pqrs_id);

-- ---------------------------------------------------------------------
-- Seguridad de las tablas nuevas (mismo esquema que el resto)
-- ---------------------------------------------------------------------
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['claves_api','verificaciones','notificaciones'] LOOP
    EXECUTE format('ALTER TABLE valdren.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE valdren.%I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY aislamiento_empresa ON valdren.%I
                      USING (empresa_id = valdren.app_empresa_id())
                      WITH CHECK (empresa_id = valdren.app_empresa_id())', t);
    EXECUTE format('CREATE POLICY acceso_dueno ON valdren.%I TO %I USING (true) WITH CHECK (true)',
                   t, current_user);
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON claves_api, verificaciones, notificaciones TO valdren_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON claves_api, verificaciones, notificaciones TO valdren_plataforma;
GRANT EXECUTE ON FUNCTION calcular_vencimiento(uuid, tipo_pqrs, nivel_riesgo, bigint, timestamptz) TO valdren_app;

-- Formulario externo: resuelve la empresa a partir de la clave (antes de saber la empresa)
CREATE OR REPLACE FUNCTION empresa_por_clave_api(p_hash text)
RETURNS TABLE (empresa_id uuid, clave_id bigint)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = valdren, public AS $$
  UPDATE claves_api c SET ultimo_uso = now()
    FROM empresas e
   WHERE c.hash_sha256 = p_hash AND c.revocada_en IS NULL
     AND e.id = c.empresa_id AND e.estado IN ('demo','piloto','activa')
  RETURNING c.empresa_id, c.id
$$;

-- Worker de notificaciones: toma un lote de cualquier empresa sin chocar con otros workers
CREATE OR REPLACE FUNCTION tomar_notificaciones(p_limite integer DEFAULT 20)
RETURNS TABLE (id bigint, empresa_id uuid)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = valdren, public AS $$
  UPDATE notificaciones n SET estado = 'enviando', intentos = n.intentos + 1
   WHERE n.id IN (SELECT x.id FROM notificaciones x
                   WHERE x.estado = 'pendiente' AND x.programada_para <= now()
                   ORDER BY x.programada_para
                   FOR UPDATE SKIP LOCKED LIMIT p_limite)
  RETURNING n.id, n.empresa_id
$$;

REVOKE EXECUTE ON FUNCTION empresa_por_clave_api(text), tomar_notificaciones(integer) FROM PUBLIC;
GRANT  EXECUTE ON FUNCTION empresa_por_clave_api(text), tomar_notificaciones(integer) TO valdren_app;

-- ---------------------------------------------------------------------
-- Catálogo: módulo nuevo de formularios externos
-- ---------------------------------------------------------------------
INSERT INTO modulos (codigo, nombre, descripcion, es_nucleo) VALUES
  ('ingreso_externo', 'Formularios externos', 'Google Forms, Microsoft Forms y webhooks llegan como PQRS', false)
ON CONFLICT (codigo) DO NOTHING;
INSERT INTO plan_modulos (plan_id, modulo_codigo)
SELECT id, 'ingreso_externo' FROM planes WHERE codigo IN ('pro','empresarial')
ON CONFLICT DO NOTHING;

COMMIT;
