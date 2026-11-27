{
    "name": "Bank Statement Sync (Addval)",
    "summary": "Sincronización automática de cartolas bancarias con Fintoc",
    "description": """
Sincronización automática de extractos bancarios con la API de Fintoc
(original de Addval Connect, 16.0.2.3).

Port a Odoo 19 (Outside Sports), mismo nombre técnico para conservar la
configuración (clave Fintoc, link token y cuenta de cada diario), los eventos
de webhook y las tareas programadas:
- odoo.tools.defaultdict ya no existe: collections.defaultdict.
- El decorador de caché de addval_utils se incluye en el módulo.
- Vistas a la sintaxis de 19 (sin attrs, list en vez de tree).
- Librería fintoc==2.4.0 (la de producción) en requirements.txt del repo.
""",
    "author": "Addval Connect",
    "website": "http://www.addval.cl",
    "category": "Accounting",
    "license": "LGPL-3",
    "version": "19.0.1.0.0",
    "depends": [
        "account",
        "account_online_synchronization",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/update_bank_statement.xml",
        "data/addval_bank_sync.xml",
        "views/account_journal_link_token.xml",
        "views/res_config_settings_view.xml",
        "views/account_journal_dashboard_view_sync.xml",
        "views/fintoc_event_views.xml",
        "views/account_menuitem.xml",
    ],
    "external_dependencies": {"python": ["fintoc"]},
    "installable": True,
    "application": False,
    "auto_install": False,
}
