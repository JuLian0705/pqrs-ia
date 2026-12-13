-- Valdren AI · Migración 005 · Verificación (solo lectura, no cambia nada)
SET search_path = valdren, public;

-- Debe mostrar 3 filas: claves_api, notificaciones, verificaciones
SELECT tablename, rowsecurity AS rls_activo
  FROM pg_tables WHERE schemaname = 'valdren'
   AND tablename IN ('claves_api','verificaciones','notificaciones') ORDER BY 1;

-- Columnas nuevas de pqrs: deben salir 5
SELECT column_name FROM information_schema.columns
 WHERE table_schema = 'valdren' AND table_name = 'pqrs'
   AND column_name IN ('nivel_riesgo','vence_en','agrupada_en_id','marcas','referencia_externa');

-- Toda PQRS existente debe tener vence_en coherente con su fecha: debe dar 0
SELECT count(*) AS incoherentes FROM pqrs p JOIN empresas e ON e.id = p.empresa_id
 WHERE (p.vence_en AT TIME ZONE e.zona_horaria)::date <> p.fecha_vencimiento;

-- Prueba del cálculo: un reclamo radicado el viernes 4 de diciembre de 2026
-- sin política en horas debe vencer el 29 de diciembre (salta 8 y 25 de diciembre)
SELECT (calcular_vencimiento(e.id, 'reclamo', NULL, NULL, '2026-12-04 17:00-05')
        AT TIME ZONE 'America/Bogota')::date AS debe_ser_2026_12_29
  FROM empresas e WHERE e.slug = 'demo';
