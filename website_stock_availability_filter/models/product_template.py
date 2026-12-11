# -*- coding: utf-8 -*-
# Part of Odoo Module Developed by Bizople Solutions Pvt. Ltd.
# See LICENSE file for full copyright and licensing details.

from odoo import models, api


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    @api.model
    def _search_get_detail(self, website, order, options):
        res = super()._search_get_detail(website=website, order=order, options=options)
        if options.get('show_instock'):
            # Outside: solo stock en WH/Stock (ubicación de existencias del
            # almacén del sitio o, si no tiene, del primero de la compañía).
            warehouse = website.warehouse_id or self.env['stock.warehouse'].sudo().search(
                [('company_id', '=', website.company_id.id)], limit=1)
            if warehouse.lot_stock_id:
                # sudo: el visitante anónimo no puede leer stock.quant.
                quants = self.env['stock.quant'].sudo()._read_group(
                    [('location_id', 'child_of', warehouse.lot_stock_id.id),
                     ('quantity', '>', 0)],
                    groupby=['product_id'])
                tmpl_ids = list({product.product_tmpl_id.id for product, in quants})
                res['base_domain'].append([('id', 'in', tmpl_ids)])
            else:
                res['base_domain'].append([('qty_available', '>', 0)])
        return res
