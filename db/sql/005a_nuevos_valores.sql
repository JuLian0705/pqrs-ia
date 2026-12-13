-- =====================================================================
-- Valdren AI · Migración 005 · PASO 1 de 2: valores nuevos en catálogos
-- Ejecutar SOLO, antes de 005b (PostgreSQL no deja usar un valor de enum
-- nuevo en la misma transacción en que se crea).
-- =====================================================================
SET search_path = valdren, public;

ALTER TYPE tipo_pqrs  ADD VALUE IF NOT EXISTS 'solicitud' AFTER 'peticion';
ALTER TYPE canal_pqrs ADD VALUE IF NOT EXISTS 'formulario' AFTER 'widget';

DO $$ BEGIN
  CREATE TYPE nivel_riesgo AS ENUM ('vital','priorizado','simple');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
  CREATE TYPE unidad_plazo AS ENUM ('dias_habiles','horas');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
  CREATE TYPE canal_notificacion AS ENUM ('correo','whatsapp','sms');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
  CREATE TYPE estado_notificacion AS ENUM ('pendiente','enviando','enviada','fallida','cancelada');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
