{
    'name': 'Outside Sports - Gestión de garantías',
    'version': '19.0.1.2.1',
    'category': 'Sales/Sales',
    'summary': 'Solicitudes de garantía desde el portal B2B y reporte para fabricantes',
    'description': """
Gestión de garantías B2B
========================
* Portal (Mi cuenta > Garantías, solo en el sitio B2B): el cliente ingresa la
  solicitud con marca, SKU, su referencia interna, la
  descripción del defecto y fotografías obligatorias del defecto y del número
  de serie; ve el estado de sus casos.
* N° de caso = AAAAMMDD + correlativo de dos dígitos del día.
* Estados: Ingresado, En análisis, Aprobado / Rechazado, Resuelto. En cada
  cambio el cliente recibe un correo (plantillas editables).
* Ventas > Garantías: kanban por estado y reporte para fabricantes (filtros por
  cliente, marca y fecha) con un link público por caso para descargar las
  fotografías.
* Caso aprobado: botón "Generar documento" según la resolución: orden de
  reparación en garantía; reemplazo (mismo producto u otro equivalente) con
  PICK -> OUT 'Despacho garantía' hacia la ubicación 'Garantías - Reemplazos'
  (cuenta 540109, guía de despacho motivo 6; al validar el OUT el caso queda
  Resuelto); o nota de crédito en borrador por una unidad al precio de la
  factura asociada (referencia SII: corrige montos).
    """,
    'author': 'Outside Sports',
    'license': 'LGPL-3',
    'depends': ['sale_management', 'account', 'repair', 'portal', 'website', 'website_product_brands'],
    'data': [
        'security/ir.model.access.csv',
        'security/security.xml',
        'data/mail_templates.xml',
        'data/ir_exports.xml',
        'views/warranty_claim_views.xml',
        'views/portal_templates.xml',
        'views/photos_templates.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
