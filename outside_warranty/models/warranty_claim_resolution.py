from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command


class OutsideWarrantyClaim(models.Model):
    """Etapa 2: desde un caso aprobado se genera el documento de la resolución:
    orden de reparación en garantía, despacho del reemplazo (PICK -> OUT hacia la
    ubicación de desecho de garantías, con guía de despacho 'no venta') o nota de
    crédito (borrador) por el valor pagado según la factura."""

    _inherit = 'outside.warranty.claim'

    replacement_product_id = fields.Many2one(
        'product.product', string='Producto de reemplazo', tracking=True, copy=False,
        help='El mismo producto u otro equivalente. Por defecto, el producto del caso.')
    repair_id = fields.Many2one('repair.order', string='Orden de reparación', readonly=True, copy=False)
    replacement_picking_ids = fields.Many2many(
        'stock.picking', 'outside_warranty_claim_picking_rel', 'claim_id', 'picking_id',
        string='Despacho del reemplazo', readonly=True, copy=False)
    replacement_picking_count = fields.Integer(compute='_compute_resolution_document_ok')
    credit_note_id = fields.Many2one(
        'account.move', string='Nota de crédito', readonly=True, copy=False)
    resolution_document_ok = fields.Boolean(compute='_compute_resolution_document_ok')

    @api.depends('repair_id', 'replacement_picking_ids', 'credit_note_id')
    def _compute_resolution_document_ok(self):
        for claim in self:
            claim.replacement_picking_count = len(claim.replacement_picking_ids)
            claim.resolution_document_ok = bool(
                claim.repair_id or claim.replacement_picking_ids or claim.credit_note_id)

    @api.onchange('resolution', 'product_id')
    def _onchange_resolution_replacement(self):
        if self.resolution == 'replace' and not self.replacement_product_id:
            self.replacement_product_id = self.product_id

    # ------------------------------------------------------------------
    # Generar documento
    # ------------------------------------------------------------------

    def action_generate_resolution(self):
        self.ensure_one()
        _ = self.env._
        if self.state != 'approved':
            raise UserError(_('El documento se genera desde un caso aprobado.'))
        if self.resolution_document_ok:
            raise UserError(_('Este caso ya tiene su documento de resolución.'))
        if self.resolution == 'repair':
            record = self._generate_repair()
        elif self.resolution == 'replace':
            record = self._generate_replacement()
        elif self.resolution == 'credit_note':
            record = self._generate_credit_note()
        else:
            raise UserError(_('Indica la resolución del caso.'))
        self.message_post(
            body=Markup('%s <a href="#" data-oe-model="%s" data-oe-id="%s">%s</a>') % (
                _('Documento de resolución generado:'), record._name, record.id,
                record.display_name),
            subtype_xmlid='mail.mt_note')
        return {
            'type': 'ir.actions.act_window',
            'res_model': record._name,
            'res_id': record.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _require_product(self):
        if not self.product_id:
            raise UserError(self.env._(
                'El SKU %s no está asociado a un producto de nuestro catálogo: '
                'selecciona el producto en la ficha antes de generar el documento.', self.sku))

    def _resolution_text(self):
        return self.env._('Garantía %(case)s (ref. cliente: %(ref)s)',
                          case=self.name, ref=self.customer_ref or '-')

    def _generate_repair(self):
        self._require_product()
        picking_type = self.env['stock.picking.type'].search([
            ('code', '=', 'repair_operation'),
            ('company_id', '=', self.company_id.id),
            ('warehouse_id.code', '!=', 'CON'),
        ], order='sequence, id', limit=1)
        if not picking_type:
            raise UserError(self.env._('No hay un tipo de operación de reparación en el almacén.'))
        repair = self.env['repair.order'].create({
            'partner_id': self.partner_id.id,
            'company_id': self.company_id.id,
            'picking_type_id': picking_type.id,
            'product_id': self.product_id.id,
            'product_qty': 1,
            'under_warranty': True,
            'user_id': self.user_id.id or self.env.user.id,
            'internal_notes': Markup('<p>%s</p><p>N° de serie: %s</p><p>Defecto: %s</p>') % (
                self._resolution_text(), self.serial_number or '-', self.description or ''),
        })
        self.repair_id = repair
        return repair

    def _generate_replacement(self):
        """PICK (Stock -> Salida, el picking habitual de la bodega) encadenado con
        el WH/OUT habitual, pero con destino la ubicación de reemplazos por garantía
        (Salida -> Garantías - Reemplazos) en lugar del cliente.
        Al validar el OUT se emite la guía de despacho y el caso pasa a Resuelto."""
        _ = self.env._
        product = self.replacement_product_id or self.product_id
        if not product:
            raise UserError(_('Selecciona el producto de reemplazo (el mismo u otro equivalente).'))
        company = self.company_id
        if not company.warranty_location_id:
            company.sudo()._outside_warranty_setup_replacement()
        warehouse = company._outside_warranty_warehouse()
        if not warehouse:
            raise UserError(_('No se encontró la bodega principal de %s.', company.name))
        out_type = warehouse.out_type_id
        pick_type = warehouse.pick_type_id
        output = warehouse.wh_output_stock_loc_id
        destination = company.warranty_location_id
        common = {
            'partner_id': self.partner_id.id,
            'origin': self.name,
            'company_id': company.id,
        }
        move_common = {
            'product_id': product.id,
            'product_uom_qty': 1,
            'product_uom': product.uom_id.id,
            'origin': self.name,
            'company_id': company.id,
            'partner_id': self.partner_id.id,
        }
        Picking = self.env['stock.picking']
        out_vals = dict(common, picking_type_id=out_type.id,
                        location_id=output.id, location_dest_id=destination.id,
                        note=self._resolution_text())
        if 'l10n_cl_delivery_guide_reason' in Picking._fields:
            out_vals['l10n_cl_delivery_guide_reason'] = '6'  # otros traslados no venta
        out_picking = Picking.create(out_vals)
        out_move = self.env['stock.move'].create(dict(
            move_common, picking_id=out_picking.id, picking_type_id=out_type.id,
            location_id=output.id, location_dest_id=destination.id,
            procure_method='make_to_order'))
        pick = Picking.create(dict(
            common, picking_type_id=pick_type.id,
            location_id=warehouse.lot_stock_id.id, location_dest_id=output.id))
        self.env['stock.move'].create(dict(
            move_common, picking_id=pick.id, picking_type_id=pick_type.id,
            location_id=warehouse.lot_stock_id.id, location_dest_id=output.id,
            location_final_id=destination.id,
            move_dest_ids=[Command.link(out_move.id)]))
        (pick | out_picking).action_confirm()
        pick.action_assign()
        self.replacement_picking_ids = pick | out_picking
        if not self.replacement_product_id:
            self.replacement_product_id = product
        return pick

    def _generate_credit_note(self):
        _ = self.env._
        self._require_product()
        invoice = self.invoice_id
        if not invoice:
            raise UserError(_('Indica la factura de venta del producto (pestaña Análisis y resolución).'))
        if invoice.state != 'posted' or invoice.move_type != 'out_invoice':
            raise UserError(_('La factura %s no es una factura de cliente publicada.', invoice.name))
        line = invoice.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product' and l.product_id == self.product_id)[:1]
        if not line:
            raise UserError(_('La factura %(inv)s no tiene una línea de %(prod)s.',
                              inv=invoice.name, prod=self.product_id.display_name))

        wizard_vals = {
            'move_ids': [Command.set(invoice.ids)],
            'journal_id': invoice.journal_id.id,
            'reason': self._resolution_text(),
        }
        Wizard = self.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=invoice.ids)
        if 'l10n_cl_edi_reference_doc_code' in Wizard._fields:
            wizard_vals['l10n_cl_edi_reference_doc_code'] = '3'  # corrige montos
        wizard = Wizard.create(wizard_vals)
        wizard.refund_moves()
        credit_note = wizard.new_move_ids[:1]
        if not credit_note:
            raise UserError(_('No se pudo crear la nota de crédito.'))

        # Solo una unidad del producto, al precio pagado (con su descuento).
        keep = credit_note.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product' and l.product_id == self.product_id)[:1]
        commands = [Command.unlink(l.id) for l in credit_note.invoice_line_ids
                    if l != keep and l.display_type in ('product', 'line_section', 'line_note')]
        commands.append(Command.update(keep.id, {'quantity': 1}))
        credit_note.write({'invoice_line_ids': commands})
        self.credit_note_id = credit_note
        return credit_note

    # ------------------------------------------------------------------
    # Botones inteligentes
    # ------------------------------------------------------------------

    def _open_record(self, record):
        return {
            'type': 'ir.actions.act_window',
            'res_model': record._name,
            'res_id': record.id,
            'view_mode': 'form',
        }

    def action_view_repair(self):
        return self._open_record(self.repair_id)

    def action_view_credit_note(self):
        return self._open_record(self.credit_note_id)

    def action_view_replacement_pickings(self):
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Despacho del reemplazo'),
            'res_model': 'stock.picking',
            'domain': [('id', 'in', self.replacement_picking_ids.ids)],
            'view_mode': 'list,form',
        }


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _action_done(self):
        res = super()._action_done()
        # Al validar el despacho del reemplazo (OUT hacia la ubicación de garantías),
        # el caso de garantía queda resuelto.
        done_out = self.filtered(
            lambda p: p.state == 'done' and p.company_id.warranty_location_id
            and p.location_dest_id == p.company_id.warranty_location_id)
        if done_out:
            claims = self.env['outside.warranty.claim'].sudo().search([
                ('replacement_picking_ids', 'in', done_out.ids), ('state', '=', 'approved')])
            claims.action_done()
        return res
