# -*- coding: utf-8 -*-

from odoo import models


class Website(models.Model):
    _inherit = 'website'

    def _get_shop_stock_location(self):
        """Ubicación cuyo stock se muestra y se vende en la tienda.

        Solo la ubicación de existencias del almacén (WH/Stock): no cuenta
        WH/Output (mercadería ya pickeada para despachar) ni el almacén de
        consignación. Almacén = el del sitio o, si no tiene, el primero de
        la compañía.
        """
        self.ensure_one()
        warehouse = self.warehouse_id or self.env['stock.warehouse'].sudo().search(
            [('company_id', '=', self.company_id.id)], limit=1)
        return warehouse.lot_stock_id

    def _get_product_available_qty(self, product, **kwargs):
        location = self._get_shop_stock_location()
        if not location:
            return super()._get_product_available_qty(product, **kwargs)
        return product.with_context(location=location.id).free_qty
