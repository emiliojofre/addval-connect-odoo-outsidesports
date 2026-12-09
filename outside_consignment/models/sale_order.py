from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    consignment_location_id = fields.Many2one(
        'stock.location', string='Ubicación de consignación', copy=False,
        domain="[('consignment_partner_id', '!=', False)]",
        help='Si se indica, al confirmar el pedido la entrega sale de esta '
             'ubicación (la consignación del cliente) en vez del stock del almacén.')

    def _action_confirm(self):
        res = super()._action_confirm()
        for order in self.filtered('consignment_location_id'):
            location = order.consignment_location_id
            pickings = order.picking_ids.filtered(
                lambda p: p.picking_type_code == 'outgoing'
                and p.state not in ('done', 'cancel')
                and p.location_id != location)
            if pickings:
                pickings.do_unreserve()
                pickings.write({'location_id': location.id})
                pickings.action_assign()
        return res
