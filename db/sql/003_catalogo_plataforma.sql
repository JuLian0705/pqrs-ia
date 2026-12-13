-- =====================================================================
-- Valdren AI · Catálogo de la plataforma: módulos y planes
-- Los precios quedan en 0 hasta que Valcode defina la tarifa.
-- =====================================================================
BEGIN;
SET search_path = valdren, public;

INSERT INTO modulos (codigo, nombre, descripcion, es_nucleo) VALUES
  -- Núcleo: toda empresa lo tiene
  ('nucleo_radicacion',  'Radicación',              'Formulario web, radicado consecutivo y constancia', true),
  ('nucleo_bandeja',     'Bandeja y gestión',       'Bandeja, asignación, respuestas y notas internas',  true),
  ('nucleo_plazos',      'Plazos legales',          'Días hábiles con festivos, semáforo y alertas',      true),
  ('nucleo_trazabilidad','Trazabilidad',            'Historial inmutable y auditoría de accesos',         true),
  ('ia_clasificacion',   'Clasificación con IA',    'Tipo, categoría, prioridad, resumen y enrutamiento', true),
  -- Activables por plan
  ('canal_correo',       'Canal correo',            'Buzón que convierte cada correo en una PQRS',        false),
  ('canal_whatsapp',     'Canal WhatsApp',          'Radicación y notificaciones por WhatsApp Business',  false),
  ('canal_widget',       'Widget web',              'Asistente incrustable en la página del cliente',     false),
  ('ia_asistente',       'Asistente de redacción',  'Chat que ayuda al ciudadano a redactar su PQRS',     false),
  ('ia_borrador',        'Borrador de respuesta',   'La IA propone la respuesta al gestor',               false),
  ('flujo_aprobacion',   'Aprobación de respuestas','Revisión por jefe, jurídica o calidad antes de enviar', false),
  ('analitica',          'Métricas avanzadas',      'Indicadores por área, gestor y tendencias',          false),
  ('reportes_sector',    'Reportes regulatorios',   'Informes para Supersalud, SIC y Superservicios',     false),
  ('multisede',          'Multisede',               'Sedes con bandejas y métricas propias',              false),
  ('api_webhooks',       'API y webhooks',          'Integración con CRM y sistemas propios',             false),
  ('sso',                'Inicio de sesión único',  'Microsoft 365 / Google Workspace',                   false)
ON CONFLICT (codigo) DO UPDATE
  SET nombre = EXCLUDED.nombre, descripcion = EXCLUDED.descripcion, es_nucleo = EXCLUDED.es_nucleo;

INSERT INTO planes (codigo, nombre, precio_mensual_cop, limite_pqrs_mes, limite_usuarios) VALUES
  ('basico',      'Básico',      0, 100,  5),
  ('pro',         'Pro',         0, 1000, 25),
  ('empresarial', 'Empresarial', 0, NULL, NULL)
ON CONFLICT (codigo) DO NOTHING;

INSERT INTO plan_modulos (plan_id, modulo_codigo)
SELECT p.id, m.codigo
  FROM planes p
  JOIN (VALUES
    ('basico',      ARRAY['canal_correo','ia_asistente']),
    ('pro',         ARRAY['canal_correo','canal_whatsapp','canal_widget','ia_asistente','ia_borrador',
                          'flujo_aprobacion','analitica','reportes_sector']),
    ('empresarial', ARRAY['canal_correo','canal_whatsapp','canal_widget','ia_asistente','ia_borrador',
                          'flujo_aprobacion','analitica','reportes_sector','multisede','api_webhooks','sso'])
  ) AS x(plan, mods) ON x.plan = p.codigo
  JOIN modulos m ON m.codigo = ANY (x.mods)
ON CONFLICT DO NOTHING;

COMMIT;
