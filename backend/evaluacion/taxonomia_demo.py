"""Taxonomía de la empresa demo (la que tenía el prototipo con SQLite).

En producción las categorías salen de la tabla `categorias` de cada empresa.
Este archivo solo existe para evaluar el clasificador sin base de datos
(evaluar_clasificador.py y las pruebas unitarias): el dataset etiquetado usa
estos códigos. También sirve de referencia para cargar `categorias` y `areas`
de una empresa nueva.
"""
from __future__ import annotations

from app.services.clasificador import CategoriaPermitida

# codigo -> (nombre, descripcion_ia, palabras_clave, codigo de área)
CATEGORIAS: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "facturacion": (
        "Facturación y pagos",
        "cobros, facturas, pagos, reembolsos, tarifas, cartera",
        ("factur", "cobr", "pago", "pague", "reembols", "tarifa", "saldo", "cargo", "tarjeta",
         "debit", "cartera", "valor", "compras en mi cuenta", "extracto"),
        "facturacion_cartera",
    ),
    "soporte_tecnico": (
        "Soporte técnico",
        "fallas de la plataforma, app, internet, contraseñas, errores de sistema",
        ("aplicacion", "app ", "plataforma", "pagina web", "sitio web", "contrasena", "clave",
         "error", "no carga", "caida", "sistema", "internet", "conexion", "conectarme", "modem",
         "iniciar sesion", "modo oscuro", "configuracion"),
        "soporte_tecnico",
    ),
    "entregas": (
        "Entregas y logística",
        "envíos, pedidos retrasados, domicilios, paquetes perdidos o dañados en transporte",
        ("pedido", "envio", "entrega", "domicili", "paquete", "transportadora", "guia", "despacho",
         "no ha llegado"),
        "logistica",
    ),
    "calidad_producto": (
        "Calidad del producto o servicio",
        "producto defectuoso, garantía, servicio prestado con mala calidad",
        ("defectuos", "danad", "garantia", "mala calidad", "roto", "vencid", "no sirve",
         "dejo de funcionar", "explot", "olla", "ventilador", "producto"),
        "calidad",
    ),
    "atencion_servicio": (
        "Atención y servicio al cliente",
        "trato del personal, tiempos de espera, canales de atención",
        ("atencion", "asesor", "trato", "espera", "fila", "llamada", "grosero", "grosera",
         "call center", "linea", "funcionari", "vigilante", "me colgaron", "canal", "sede"),
        "atencion_cliente",
    ),
    "datos_personales": (
        "Datos personales y privacidad",
        "uso de datos, habeas data, eliminar o actualizar información personal",
        ("datos personales", "habeas data", "mis datos", "privacidad", "autorizacion de datos",
         "eliminar mi informacion", "informacion personal"),
        "juridica",
    ),
    "otro": (
        "Otro",
        "cualquier tema que no encaje claramente en las anteriores",
        (),
        "atencion_cliente",
    ),
}

AREAS: dict[str, str] = {
    "atencion_cliente": "Atención al Cliente",
    "facturacion_cartera": "Facturación y Cartera",
    "soporte_tecnico": "Soporte Técnico",
    "logistica": "Logística",
    "calidad": "Calidad",
    "juridica": "Jurídica y Protección de Datos",
}


def categorias_permitidas() -> list[CategoriaPermitida]:
    return [CategoriaPermitida(codigo=c, nombre=n, descripcion=d, palabras_clave=p)
            for c, (n, d, p, _area) in CATEGORIAS.items()]
