from odoo import api, fields, models
from odoo.exceptions import UserError


class StockLocation(models.Model):
    _inherit = 'stock.location'

    consignment_partner_id = fields.Many2one(
        'res.partner', string='Contacto responsable', index=True,
        help='Cliente responsable de esta ubicación de consignación. Los '
             'contactos de su empresa la ven en el portal (Mi cuenta > '
             'Gestión de consignación) y pueden ingresar conteos.')
    consignment_count_ids = fields.One2many(
        'stock.consignment.count', 'location_id', string='Conteos de consignación')
    consignment_report_ids = fields.One2many(
        'stock.consignment.report', 'location_id', string='Stock y último conteo')
    consignment_last_count_id = fields.Many2one(
        'stock.consignment.count', string='Último conteo',
        compute='_compute_consignment_last_count')
    consignment_last_count_date = fields.Datetime(
        string='Fecha último conteo', compute='_compute_consignment_last_count')
    consignment_last_count_state = fields.Selection(
        related='consignment_last_count_id.state', string='Estado último conteo')
    consignment_count_number = fields.Integer(
        string='N° de conteos', compute='_compute_consignment_last_count')
    consignment_product_count = fields.Integer(
        string='Productos en consignación', compute='_compute_consignment_stock')
    consignment_qty_total = fields.Float(
        string='Unidades en consignación', compute='_compute_consignment_stock',
        digits='Product Unit')

    @api.depends('consignment_count_ids.date')
    def _compute_consignment_last_count(self):
        for location in self:
            counts = location.consignment_count_ids.sorted(
                lambda c: (c.date, c.id), reverse=True)
            location.consignment_last_count_id = counts[:1]
            location.consignment_last_count_date = counts[:1].date
            location.consignment_count_number = len(counts)

    def _compute_consignment_stock(self):
        for location in self:
            stock = location._get_consignment_stock()
            location.consignment_product_count = len(stock)
            location.consignment_qty_total = sum(stock.values())

    def _get_consignment_stock(self):
        """Stock en Odoo de la ubicación (sin sububicaciones), agrupado por
        producto. Devuelve {product.product: cantidad} solo con cantidades
        positivas, ordenado por referencia interna y nombre."""
        self.ensure_one()
        if not self.id:
            return {}
        groups = self.env['stock.quant'].sudo()._read_group(
            [('location_id', '=', self.id)],
            groupby=['product_id'], aggregates=['quantity:sum'])
        stock = {product: qty for product, qty in groups if qty > 0}
        products = sorted(
            stock, key=lambda p: ((p.default_code or '').lower(), (p.name or '').lower()))
        return {product: stock[product] for product in products}

    @api.model
    def _get_portal_consignment_locations(self, partner):
        """Ubicaciones de consignación visibles en el portal para el contacto:
        las de cualquier contacto de su misma empresa."""
        commercial = partner.commercial_partner_id
        return self.sudo().search([
            ('consignment_partner_id', '!=', False),
            ('consignment_partner_id.commercial_partner_id', '=', commercial.id),
            ('usage', '=', 'internal'),
        ], order='complete_name')

    def action_open_consignment_counts(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'outside_consignment.action_stock_consignment_count')
        action['domain'] = [('location_id', '=', self.id)]
        action['context'] = {'default_location_id': self.id}
        return action

    def action_open_consignment_moves(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'stock.stock_move_line_action')
        action['domain'] = ['|', ('location_id', '=', self.id),
                            ('location_dest_id', '=', self.id)]
        action['context'] = {'search_default_done': 1}
        return action

    def action_generate_consignment_moves(self):
        self.ensure_one()
        count = self.consignment_last_count_id
        if not count:
            raise UserError(self.env._(
                '%s aún no tiene conteos: no hay movimientos que generar.', self.display_name))
        return count.action_generate_moves()
