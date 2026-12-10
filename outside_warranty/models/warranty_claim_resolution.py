from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command


class OutsideWarrantyClaim(models.Model):
    """Etapa 2: desde un caso aprobado se genera el documento de la resolución:
    orden de reparación en garantía, pedido de reemplazo a $0 o nota de crédito
    (borrador) por el valor pagado según la factura."""

    _inherit = 'outside.warranty.claim'

    replacement_product_id = fields.Many2one(
        'product.product', string='Producto de reemplazo', tracking=True, copy=False,
        help='El mismo producto u otro equivalente. Por defecto, el producto del caso.')
    repair_id = fields.Many2one('repair.order', string='Orden de reparación', readonly=True, copy=False)
    replacement_order_id = fields.Many2one(
        'sale.order', string='Pedido de reemplazo', readonly=True, copy=False)
    credit_note_id = fields.Many2one(
        'account.move', string='Nota de crédito', readonly=True, copy=False)
    resolution_document_ok = fields.Boolean(compute='_compute_resolution_document_ok')

    @api.depends('repair_id', 'replacement_order_id', 'credit_note_id')
    def _compute_resolution_document_ok(self):
        for claim in self:
            claim.resolution_document_ok = bool(
                claim.repair_id or claim.replacement_order_id or claim.credit_note_id)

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
            'repair_request': '%s\n%s' % (self._resolution_text(), self.description or ''),
            'internal_notes': Markup('<p>%s</p><p>N° de serie: %s</p>') % (
                self._resolution_text(), self.serial_number or '-'),
        })
        self.repair_id = repair
        return repair

    def _generate_replacement(self):
        product = self.replacement_product_id or self.product_id
        if not product:
            raise UserError(self.env._(
                'Selecciona el producto de reemplazo (el mismo u otro equivalente).'))
        order = self.env['sale.order'].create({
            'partner_id': self.commercial_partner_id.id,
            'partner_shipping_id': self.partner_id.id,
            'company_id': self.company_id.id,
            'origin': self.name,
            'client_order_ref': self.customer_ref or self.name,
            'note': self._resolution_text(),
        })
        line = self.env['sale.order.line'].create({
            'order_id': order.id,
            'product_id': product.id,
            'product_uom_qty': 1,
        })
        # Precio 0 después de crear la línea, para que la tarifa no lo recalcule.
        line.write({
            'price_unit': 0.0,
            'discount': 0.0,
            'name': '%s\n%s' % (line.name, self._resolution_text()),
        })
        self.replacement_order_id = order
        if not self.replacement_product_id:
            self.replacement_product_id = product
        return order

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

    def action_view_replacement_order(self):
        return self._open_record(self.replacement_order_id)

    def action_view_credit_note(self):
        return self._open_record(self.credit_note_id)
