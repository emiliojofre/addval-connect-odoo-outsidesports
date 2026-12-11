import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Reemplazo por garantía vía PICK -> OUT: crea la cuenta 540109, la ubicación
    'Garantías - Reemplazos' y el tipo de operación 'Despacho garantía'."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    try:
        with cr.savepoint():
            env['res.company'].search([])._outside_warranty_setup_replacement()
    except Exception:
        # Si falla, se crea al generar el primer reemplazo (y el error queda en el log).
        _logger.exception('outside_warranty: no se pudo crear la configuración de reemplazos')
