from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Reemplazo por garantía vía PICK -> OUT: crea la cuenta 540109, la ubicación
    'Garantías - Reemplazos' y el tipo de operación 'Despacho garantía'."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['res.company'].search([])._outside_warranty_setup_replacement()
