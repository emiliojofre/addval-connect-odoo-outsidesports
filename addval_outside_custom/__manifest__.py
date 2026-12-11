# -*- coding: utf-8 -*-
{
   'name': "Customizaciones para Outsidesports",

    'summary': """
        Se añaden customizaciones específicas""",

    'description': """
        En el website se añade el SKU y el PVP en los productos. 
        Se incluye la opción de calcular tarifas por marca.
        La descripción de la línea de factura muestra solo el nombre de la variante.
        En el DTE, el ítem lleva ese nombre y no se envía la descripción larga.
    """,

    "author": "Addval Connect",
    "website": "http://www.addval.cl",
    "category": "Product",
    "license": "Other proprietary",
    'version': '19.0.1.0.4',

    'depends': [
        'base',
        'sale',
        'account',
        'product',
        'website_product_brands',
        'website_sale',
        'website_sale_stock',
        'l10n_cl_edi',
    ],

    'data': [
        # 'security/ir.model.access.csv',
        'views/pricelist_item.xml',
        'views/dte_template.xml',

    ],

    'assets': {
        'web.assets_backend': [
            'addval_outside_custom/static/src/scss/product_button_box.scss',
            'addval_outside_custom/static/src/xml/activity_list_popover_item.xml',
        ],
    },



    'installable': True,
    'application': True,
    'auto_install': False,
}
