from odoo import fields, models, tools


class StockConsignmentReport(models.Model):
    """Vista SQL: por ubicación de consignación y producto, el stock actual en
    Odoo junto al último conteo ingresado por el cliente."""

    _name = 'stock.consignment.report'
    _description = 'Stock y último conteo de consignación'
    _auto = False
    _order = 'location_id, product_id'

    location_id = fields.Many2one('stock.location', string='Ubicación', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Contacto responsable', readonly=True)
    product_id = fields.Many2one('product.product', string='Producto', readonly=True)
    product_uom_id = fields.Many2one(related='product_id.uom_id', string='Unidad')
    qty_stock = fields.Float(string='Stock actual', digits='Product Unit', readonly=True)
    in_last_count = fields.Boolean(string='En último conteo', readonly=True)
    qty_counted = fields.Float(string='Último conteo', digits='Product Unit', readonly=True)
    qty_system_at_count = fields.Float(
        string='Stock al conteo', digits='Product Unit', readonly=True,
        help='Stock que Odoo tenía en la ubicación cuando el cliente ingresó el conteo.')
    qty_difference = fields.Float(
        string='Diferencia del conteo', digits='Product Unit', readonly=True,
        help='Stock al conteo menos el conteo del cliente '
             '(positivo = unidades vendidas o faltantes).')
    last_count_id = fields.Many2one('stock.consignment.count', string='Conteo', readonly=True)
    last_count_date = fields.Datetime(string='Fecha último conteo', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                WITH cons_loc AS (
                    SELECT id, consignment_partner_id
                      FROM stock_location
                     WHERE consignment_partner_id IS NOT NULL
                ),
                stock AS (
                    SELECT q.location_id, q.product_id, SUM(q.quantity) AS qty
                      FROM stock_quant q
                      JOIN cons_loc l ON l.id = q.location_id
                  GROUP BY q.location_id, q.product_id
                ),
                last_count AS (
                    SELECT DISTINCT ON (c.location_id) c.id, c.location_id, c.date
                      FROM stock_consignment_count c
                      JOIN cons_loc l ON l.id = c.location_id
                  ORDER BY c.location_id, c.date DESC, c.id DESC
                ),
                counted AS (
                    SELECT lc.location_id, ln.product_id,
                           SUM(ln.qty_counted) AS qty_counted,
                           SUM(ln.qty_system) AS qty_system
                      FROM stock_consignment_count_line ln
                      JOIN last_count lc ON lc.id = ln.count_id
                  GROUP BY lc.location_id, ln.product_id
                ),
                merged AS (
                    SELECT COALESCE(s.location_id, c.location_id) AS location_id,
                           COALESCE(s.product_id, c.product_id) AS product_id,
                           COALESCE(s.qty, 0) AS qty_stock,
                           c.product_id IS NOT NULL AS in_last_count,
                           COALESCE(c.qty_counted, 0) AS qty_counted,
                           COALESCE(c.qty_system, 0) AS qty_system_at_count
                      FROM stock s
                 FULL JOIN counted c
                        ON c.location_id = s.location_id
                       AND c.product_id = s.product_id
                )
                SELECT m.location_id::bigint * 1000000000 + m.product_id AS id,
                       m.location_id,
                       l.consignment_partner_id AS partner_id,
                       m.product_id,
                       m.qty_stock,
                       m.in_last_count,
                       m.qty_counted,
                       m.qty_system_at_count,
                       CASE WHEN m.in_last_count
                            THEN m.qty_system_at_count - m.qty_counted
                            ELSE 0 END AS qty_difference,
                       lc.id AS last_count_id,
                       lc.date AS last_count_date
                  FROM merged m
                  JOIN cons_loc l ON l.id = m.location_id
             LEFT JOIN last_count lc ON lc.location_id = m.location_id
                 WHERE m.qty_stock <> 0 OR m.in_last_count
            )
        """)
