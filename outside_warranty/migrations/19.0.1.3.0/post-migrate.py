import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """El reemplazo por garantía deja de usar el tipo 'Despacho garantía' (GAR) y
    usa el WH/OUT habitual: los despachos GAR pendientes pasan a WH/OUT (con su
    numeración) y el tipo GAR se archiva."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    gar_types = env['stock.picking.type'].with_context(active_test=False).search([
        ('sequence_code', '=', 'GAR'), ('name', '=', 'Despacho garantía')])
    for gar in gar_types:
        out_type = gar.warehouse_id.out_type_id
        if not out_type:
            continue
        pickings = env['stock.picking'].search([
            ('picking_type_id', '=', gar.id), ('state', 'not in', ('done', 'cancel'))])
        for picking in pickings:
            old_name = picking.name
            src, dest = picking.location_id, picking.location_dest_id
            picking.move_ids.write({'picking_type_id': out_type.id})
            picking.write({
                'picking_type_id': out_type.id,
                'name': out_type.sequence_id.next_by_id() or old_name,
            })
            # El cambio de tipo recalcula las ubicaciones (Clientes): se restauran
            # las originales en el despacho, sus movimientos y sus líneas.
            picking.write({'location_id': src.id, 'location_dest_id': dest.id})
            picking.move_ids.write({'location_id': src.id, 'location_dest_id': dest.id})
            picking.move_ids.move_line_ids.write({'location_dest_id': dest.id})
            _logger.info('outside_warranty: %s pasa a %s', old_name, picking.name)
        gar.active = False
