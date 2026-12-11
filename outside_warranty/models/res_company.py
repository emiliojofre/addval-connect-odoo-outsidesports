from odoo import fields, models

WARRANTY_ACCOUNT_CODE = '540109'


class ResCompany(models.Model):
    _inherit = 'res.company'

    warranty_location_id = fields.Many2one(
        'stock.location', string='Ubicación de reemplazos por garantía',
        help='Destino del despacho de reemplazos por garantía (ubicación de desecho '
             'con su propia cuenta de costo).')
    warranty_out_type_id = fields.Many2one(
        'stock.picking.type', string='Tipo de operación de despacho de garantía')

    def _outside_warranty_setup_replacement(self):
        """Crea (si faltan) la cuenta de costo, la ubicación de desecho y el tipo
        de operación 'Despacho garantía' del almacén principal de cada compañía."""
        Account = self.env['account.account']
        Location = self.env['stock.location']
        for company in self:
            warehouse = self.env['stock.warehouse'].search(
                [('company_id', '=', company.id), ('code', '!=', 'CON')], order='id', limit=1)
            if not warehouse:
                continue
            location = company.warranty_location_id
            if not location:
                account = Account.with_company(company).search([
                    ('code', '=', WARRANTY_ACCOUNT_CODE),
                    ('company_ids', 'in', company.id),
                ], limit=1)
                if not account:
                    account = Account.with_company(company).create({
                        'code': WARRANTY_ACCOUNT_CODE,
                        'name': 'Costo de garantías por recuperar',
                        'account_type': 'expense',
                        'company_ids': [(6, 0, company.ids)],
                    })
                location = Location.create({
                    'name': 'Garantías - Reemplazos',
                    'usage': 'inventory',
                    'location_id': self.env.ref('stock.stock_location_locations_virtual').id,
                    'company_id': company.id,
                    'valuation_account_id': account.id,
                })
                company.warranty_location_id = location
            if not company.warranty_out_type_id:
                company.warranty_out_type_id = self.env['stock.picking.type'].create({
                    'name': 'Despacho garantía',
                    'code': 'outgoing',
                    'sequence_code': 'GAR',
                    'warehouse_id': warehouse.id,
                    'company_id': company.id,
                    'default_location_src_id': warehouse.wh_output_stock_loc_id.id,
                    'default_location_dest_id': location.id,
                })
