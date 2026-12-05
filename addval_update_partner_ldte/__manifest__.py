# -*- coding: utf-8 -*-
{
    'name': "Actualización Partner LibreDTE",
    'summary': "Botón 'Actualizar Datos SII' en contactos (API de LibreDTE)",
    'description': """
Port a Odoo 19 (Outside Sports), reescrito. Añade junto al RUT del contacto el
botón 'Actualizar Datos SII', que consulta la ficha del contribuyente en LibreDTE
y actualiza razón social, giro, dirección y comuna (y correo/teléfono si están
vacíos). La llave está en el parámetro del sistema api_key_web_libredte.
""",
    'author': "Outside Sports",
    'category': "Localization",
    'license': "LGPL-3",
    'version': '19.0.1.1.0',
    'depends': ['l10n_cl', 'base_address_extended', 'sales_team', 'mail'],
    'data': ['views/res_partner_views.xml'],
    'installable': True,
    'application': False,
    'auto_install': False,
}
