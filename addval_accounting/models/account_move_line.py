# -*- coding: utf-8 -*-
from odoo import api, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.depends('partner_id')
    def _compute_account_id(self):
        """En facturas de proveedor, las líneas de producto usan la
        "Cuenta Activo o Gasto" del proveedor cuando está definida.

        En 16 (Addval) la regla se aplicaba también a facturas de cliente;
        aquí solo a compras.
        """
        super()._compute_account_id()
        for line in self:
            move = line.move_id
            if line.display_type != 'product' or not move.is_purchase_document(include_receipts=True):
                continue
            partner = (line.partner_id or move.partner_id).commercial_partner_id
            if not partner:
                continue
            account = partner.with_company(line.company_id).property_account_assets_or_expenses_id
            if not account:
                continue
            if move.fiscal_position_id:
                account = move.fiscal_position_id.map_account(account)
            line.account_id = account

    # Costos en destino: en 19 "is_landed_costs_line" solo se marca con el
    # onchange del producto en pantalla. Las facturas importadas del SII traen
    # el producto (p. ej. "[CD-0001] Costo en Destino Flete") sin pasar por el
    # onchange, la casilla queda desmarcada y no aparece el botón "Crear costos
    # en destino". Se marca al crear o cambiar el producto de la línea.

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._outside_flag_landed_cost_lines()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if 'product_id' in vals:
            self._outside_flag_landed_cost_lines()
        return res

    def _outside_flag_landed_cost_lines(self):
        to_flag = self.filtered(
            lambda l: not l.is_landed_costs_line
            and l.display_type == 'product'
            and l.product_id.landed_cost_ok
            and l.product_id.type == 'service'
            and l.move_id.move_type in ('in_invoice', 'in_refund', 'in_receipt')
        )
        if to_flag:
            to_flag.write({'is_landed_costs_line': True})
