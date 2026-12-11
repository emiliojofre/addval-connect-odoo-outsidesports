# -*- coding: utf-8 -*-

from odoo import models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _get_free_qty(self, product):
        # Mismo stock que la tienda (solo WH/Stock) al validar el carrito.
        location = self.website_id and self.website_id._get_shop_stock_location()
        if not location:
            return super()._get_free_qty(product)
        return product.with_context(location=location.id).free_qty
