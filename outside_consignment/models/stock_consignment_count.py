from odoo import api, fields, models


class StockConsignmentCount(models.Model):
    """Conteo que el cliente ingresa desde el portal para su ubicación de
    consignación. Guarda, por producto, el stock que Odoo tenía en ese
    momento y la cantidad que el cliente contó."""

    _name = 'stock.consignment.count'
    _description = 'Conteo de consignación'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'

    name = fields.Char(
        string='Referencia', required=True, readonly=True, copy=False,
        default=lambda self: self.env._('Nuevo'))
    location_id = fields.Many2one(
        'stock.location', string='Ubicación', required=True, index=True,
        ondelete='cascade', tracking=True)
    partner_id = fields.Many2one(
        'res.partner', string='Cliente', index=True,
        help='Contacto responsable de la ubicación cuando se ingresó el conteo.')
    user_id = fields.Many2one(
        'res.users', string='Ingresado por', readonly=True,
        default=lambda self: self.env.user)
    date = fields.Datetime(
        string='Fecha del conteo', required=True, readonly=True,
        default=fields.Datetime.now)
    note = fields.Text(string='Comentario del cliente')
    line_ids = fields.One2many(
        'stock.consignment.count.line', 'count_id', string='Líneas')
    company_id = fields.Many2one(
        'res.company', related='location_id.company_id', store=True)
    total_qty_system = fields.Float(
        string='Stock en Odoo', compute='_compute_totals', store=True,
        digits='Product Unit')
    total_qty_counted = fields.Float(
        string='Unidades contadas', compute='_compute_totals', store=True,
        digits='Product Unit')
    total_qty_difference = fields.Float(
        string='Diferencia', compute='_compute_totals', store=True,
        digits='Product Unit')

    @api.depends('line_ids.qty_system', 'line_ids.qty_counted')
    def _compute_totals(self):
        for count in self:
            count.total_qty_system = sum(count.line_ids.mapped('qty_system'))
            count.total_qty_counted = sum(count.line_ids.mapped('qty_counted'))
            count.total_qty_difference = count.total_qty_system - count.total_qty_counted

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals['name'] == self.env._('Nuevo'):
                vals['name'] = self.env['ir.sequence'].next_by_code(
                    'stock.consignment.count') or self.env._('Nuevo')
        return super().create(vals_list)


class StockConsignmentCountLine(models.Model):
    _name = 'stock.consignment.count.line'
    _description = 'Línea de conteo de consignación'
    _order = 'count_id, product_id'

    count_id = fields.Many2one(
        'stock.consignment.count', string='Conteo', required=True,
        ondelete='cascade', index=True)
    location_id = fields.Many2one(
        related='count_id.location_id', store=True, index=True)
    date = fields.Datetime(related='count_id.date', store=True)
    product_id = fields.Many2one(
        'product.product', string='Producto', required=True, index=True)
    product_uom_id = fields.Many2one(related='product_id.uom_id')
    qty_system = fields.Float(
        string='Stock en Odoo', digits='Product Unit',
        help='Stock de la ubicación en Odoo al momento del conteo.')
    qty_counted = fields.Float(
        string='Conteo del cliente', digits='Product Unit')
    qty_difference = fields.Float(
        string='Diferencia', compute='_compute_qty_difference', store=True,
        digits='Product Unit',
        help='Stock en Odoo menos el conteo del cliente '
             '(positivo = unidades vendidas o faltantes).')

    @api.depends('qty_system', 'qty_counted')
    def _compute_qty_difference(self):
        for line in self:
            line.qty_difference = line.qty_system - line.qty_counted
