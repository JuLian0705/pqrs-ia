"""Plantillas de configuración inicial por sector.

Al crear una empresa desde la consola se copian a sus tablas `areas`,
`categorias` (con área, descripcion_ia y palabras_clave) y `politicas_plazo`.
Después cada empresa las ajusta a su gusto: la plantilla solo es el punto de partida.

Reglas que verifica tests/test_plataforma_unit.py:
  - códigos en minúscula, números y guion bajo (CHECK de la base);
  - cada categoría apunta a un área de la misma plantilla;
  - toda plantilla tiene la categoría comodín "otro" (respaldo del clasificador por reglas).
Las palabras clave son raíces sin tildes: "cobr" encuentra "cobro" y "cobraron".
"""
from __future__ import annotations

from dataclasses import dataclass

# Ley 1755 de 2015: regla general de 15 días hábiles para todas las PQRS.
DIAS_HABILES_POR_DEFECTO = 15
TIPOS_PQRS = ("peticion", "queja", "reclamo", "sugerencia", "denuncia", "felicitacion")


@dataclass(frozen=True)
class CategoriaPlantilla:
    codigo: str
    nombre: str
    descripcion_ia: str
    area: str
    palabras_clave: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plantilla:
    sector: str
    nombre: str
    areas: dict[str, str]  # codigo -> nombre
    categorias: tuple[CategoriaPlantilla, ...]


C = CategoriaPlantilla

GENERAL = Plantilla(
    sector="general",
    nombre="Empresa de bienes y servicios",
    areas={
        "atencion_cliente": "Atención al Cliente",
        "facturacion_cartera": "Facturación y Cartera",
        "soporte_tecnico": "Soporte Técnico",
        "logistica": "Logística",
        "calidad": "Calidad",
        "juridica": "Jurídica y Protección de Datos",
    },
    categorias=(
        C("facturacion", "Facturación y pagos", "cobros, facturas, pagos, reembolsos, tarifas, cartera",
          "facturacion_cartera",
          ("factur", "cobr", "pago", "pague", "reembols", "tarifa", "saldo", "cargo", "tarjeta",
           "debit", "cartera", "valor", "compras en mi cuenta", "extracto")),
        C("soporte_tecnico", "Soporte técnico",
          "fallas de la plataforma, app, internet, contraseñas, errores de sistema", "soporte_tecnico",
          ("aplicacion", "app ", "plataforma", "pagina web", "sitio web", "contrasena", "clave",
           "error", "no carga", "caida", "sistema", "internet", "conexion", "conectarme", "modem",
           "iniciar sesion", "modo oscuro", "configuracion")),
        C("entregas", "Entregas y logística",
          "envíos, pedidos retrasados, domicilios, paquetes perdidos o dañados en transporte", "logistica",
          ("pedido", "envio", "entrega", "domicili", "paquete", "transportadora", "guia", "despacho",
           "no ha llegado")),
        C("calidad_producto", "Calidad del producto o servicio",
          "producto defectuoso, garantía, servicio prestado con mala calidad", "calidad",
          ("defectuos", "danad", "garantia", "mala calidad", "roto", "vencid", "no sirve",
           "dejo de funcionar", "explot", "olla", "ventilador", "producto")),
        C("atencion_servicio", "Atención y servicio al cliente",
          "trato del personal, tiempos de espera, canales de atención", "atencion_cliente",
          ("atencion", "asesor", "trato", "espera", "fila", "llamada", "grosero", "grosera",
           "call center", "linea", "funcionari", "vigilante", "me colgaron", "canal", "sede")),
        C("datos_personales", "Datos personales y privacidad",
          "uso de datos, habeas data, eliminar o actualizar información personal", "juridica",
          ("datos personales", "habeas data", "mis datos", "privacidad", "autorizacion de datos",
           "eliminar mi informacion", "informacion personal")),
        C("otro", "Otro", "cualquier tema que no encaje claramente en las anteriores", "atencion_cliente"),
    ),
)

SALUD = Plantilla(
    sector="salud",
    nombre="IPS / EPS (sector salud)",
    areas={
        "siau": "Atención al Usuario (SIAU)",
        "citas": "Citas y Agendamiento",
        "autorizaciones": "Autorizaciones",
        "farmacia": "Farmacia y Medicamentos",
        "facturacion": "Facturación y Copagos",
        "calidad": "Calidad y Seguridad del Paciente",
        "juridica": "Jurídica y Protección de Datos",
    },
    categorias=(
        C("citas_medicas", "Citas médicas",
          "asignación, cancelación o demora de citas con médico general o especialista", "citas",
          ("cita", "agenda", "especialista", "medico general", "no hay agenda", "cancelaron", "reprogram")),
        C("autorizaciones", "Autorizaciones de servicios",
          "autorización de procedimientos, exámenes, cirugías, remisiones y órdenes médicas", "autorizaciones",
          ("autoriz", "orden medica", "procedimiento", "cirugia", "examen", "remision", "negaron")),
        C("medicamentos", "Entrega de medicamentos",
          "medicamentos pendientes, no entregados, incompletos o sin formular", "farmacia",
          ("medicament", "farmacia", "formula", "pendiente", "dispens", "no entregaron")),
        C("atencion_trato", "Atención y trato al paciente",
          "trato del personal de salud o administrativo, tiempos de espera en urgencias o consulta", "siau",
          ("trato", "grosero", "grosera", "maltrat", "espera", "urgencias", "enfermer", "vigilante")),
        C("facturacion_copagos", "Facturación, copagos y cuotas moderadoras",
          "cobros de copagos, cuotas moderadoras, facturas y reembolsos", "facturacion",
          ("copago", "cuota moderadora", "factur", "cobr", "reembols", "pago")),
        C("seguridad_paciente", "Calidad y seguridad del paciente",
          "eventos adversos, errores en la atención, infecciones o daño al paciente", "calidad",
          ("evento adverso", "error medico", "infeccion", "caida", "equivocaron", "negligencia")),
        C("historia_clinica", "Historia clínica y datos personales",
          "copia de la historia clínica, certificados, uso o corrección de datos personales", "juridica",
          ("historia clinica", "certificado", "incapacidad", "datos personales", "habeas data")),
        C("otro", "Otro", "cualquier tema que no encaje claramente en las anteriores", "siau"),
    ),
)

PROPIEDAD_HORIZONTAL = Plantilla(
    sector="propiedad_horizontal",
    nombre="Conjunto residencial o edificio (propiedad horizontal)",
    areas={
        "administracion": "Administración",
        "contabilidad": "Contabilidad y Cartera",
        "mantenimiento": "Mantenimiento",
        "seguridad": "Seguridad y Portería",
        "convivencia": "Comité de Convivencia",
    },
    categorias=(
        C("cuotas_administracion", "Cuotas de administración",
          "cobro de cuotas, intereses de mora, paz y salvo, estados de cuenta", "contabilidad",
          ("cuota", "administracion", "mora", "interes", "paz y salvo", "estado de cuenta", "cobr")),
        C("mantenimiento_zonas_comunes", "Mantenimiento de zonas comunes",
          "daños en ascensores, piscina, fachada, iluminación, filtraciones y aseo de zonas comunes",
          "mantenimiento",
          ("ascensor", "piscina", "fachada", "filtracion", "humedad", "luz", "bombill", "aseo", "dano")),
        C("seguridad_porteria", "Seguridad y portería",
          "control de acceso, vigilancia, objetos perdidos, robos dentro del conjunto", "seguridad",
          ("porter", "vigilan", "celador", "acceso", "robo", "hurto", "visitante", "seguridad")),
        C("convivencia_ruido", "Convivencia y ruido",
          "ruido, mascotas, conflictos entre vecinos, incumplimiento del manual de convivencia", "convivencia",
          ("ruido", "musica", "fiesta", "mascota", "perro", "vecino", "convivencia", "manual")),
        C("parqueaderos", "Parqueaderos",
          "asignación, uso indebido o daños en parqueaderos y bicicleteros", "administracion",
          ("parqueadero", "carro", "moto", "bicicleta", "estacion")),
        C("asambleas_documentos", "Asambleas y documentos",
          "convocatorias, actas, presupuesto, reglamento y solicitud de documentos", "administracion",
          ("asamblea", "acta", "presupuesto", "reglamento", "certificado", "consejo")),
        C("otro", "Otro", "cualquier tema que no encaje claramente en las anteriores", "administracion"),
    ),
)

SERVICIOS_PUBLICOS = Plantilla(
    sector="servicios_publicos",
    nombre="Empresa de servicios públicos domiciliarios",
    areas={
        "atencion_usuario": "Atención al Usuario",
        "facturacion": "Facturación",
        "operacion_red": "Operación y Mantenimiento de Red",
        "medicion": "Medición",
        "nuevas_conexiones": "Nuevas Conexiones",
        "juridica": "Jurídica",
    },
    categorias=(
        C("facturacion_cobros", "Facturación y cobros",
          "cobros excesivos, consumos facturados, refacturación, acuerdos de pago", "facturacion",
          ("factur", "cobr", "consumo", "alto", "excesiv", "refactur", "acuerdo de pago", "recibo")),
        C("interrupcion_servicio", "Interrupción del servicio",
          "suspensión, corte o falta del servicio sin aviso", "operacion_red",
          ("sin agua", "sin luz", "sin gas", "corte", "suspen", "interrup", "no llega")),
        C("calidad_servicio", "Calidad del servicio",
          "baja presión, agua turbia, variaciones de voltaje, fugas de gas", "operacion_red",
          ("presion", "turbia", "voltaje", "fuga", "olor", "calidad")),
        C("medidores_lecturas", "Medidores y lecturas",
          "lectura errada, medidor dañado, revisión o cambio de medidor", "medicion",
          ("medidor", "contador", "lectura", "revision")),
        C("conexiones_nuevas", "Conexiones nuevas",
          "solicitud de nuevas acometidas, instalaciones o cambio de titular", "nuevas_conexiones",
          ("conexion", "acometida", "instalacion", "nuevo servicio", "titular")),
        C("danos_infraestructura", "Daños en infraestructura",
          "postes, tuberías rotas, alcantarillas, tapas o redes en mal estado", "operacion_red",
          ("poste", "tuberia", "alcantarill", "tapa", "cable", "red", "hueco")),
        C("atencion_trato", "Atención al usuario",
          "trato del personal, tiempos de espera, canales de atención", "atencion_usuario",
          ("atencion", "trato", "asesor", "espera", "grosero", "grosera", "linea")),
        C("otro", "Otro", "cualquier tema que no encaje claramente en las anteriores", "atencion_usuario"),
    ),
)

PLANTILLAS: dict[str, Plantilla] = {p.sector: p for p in (GENERAL, SALUD, PROPIEDAD_HORIZONTAL, SERVICIOS_PUBLICOS)}
