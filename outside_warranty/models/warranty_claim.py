import uuid

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

STATES = [
    ('new', 'Ingresado'),
    ('analysis', 'En análisis'),
    ('approved', 'Aprobado'),
    ('rejected', 'Rechazado'),
    ('done', 'Resuelto'),
]

# Correo que recibe el cliente al llegar a cada estado.
STATE_TEMPLATES = {
    'new': 'outside_warranty.mail_template_claim_new',
    'analysis': 'outside_warranty.mail_template_claim_analysis',
    'approved': 'outside_warranty.mail_template_claim_approved',
    'rejected': 'outside_warranty.mail_template_claim_rejected',
    'done': 'outside_warranty.mail_template_claim_done',
}


class OutsideWarrantyClaim(models.Model):
    """Solicitud de garantía que un cliente B2B ingresa desde el portal."""

    _name = 'outside.warranty.claim'
    _description = 'Solicitud de garantía'
    _inherit = ['portal.mixin', 'mail.thread', 'mail.activity.mixin']
    _order = 'date desc, name desc'
    _rec_names_search = ['name', 'sku', 'serial_number', 'customer_ref']

    name = fields.Char(
        string='N° de caso', required=True, readonly=True, copy=False, index=True,
        default='/', help='Año, mes y día de ingreso más un correlativo del día.')
    state = fields.Selection(
        STATES, string='Estado', required=True, default='new', tracking=True,
        copy=False, index=True, group_expand=True)
    company_id = fields.Many2one(
        'res.company', string='Compañía', required=True, default=lambda self: self.env.company)
    partner_id = fields.Many2one(
        'res.partner', string='Contacto', required=True, tracking=True, index=True,
        help='Persona que ingresó la solicitud: recibe los correos del caso.')
    commercial_partner_id = fields.Many2one(
        'res.partner', string='Cliente', related='partner_id.commercial_partner_id',
        store=True, index=True)
    date = fields.Date(
        string='Fecha de ingreso', required=True, readonly=True, copy=False,
        default=fields.Date.context_today)
    customer_ref = fields.Char(string='Referencia interna del cliente', tracking=True)

    brand_id = fields.Many2one(
        'wk.product.brand', string='Marca', required=True, tracking=True, index=True)
    sku = fields.Char(string='SKU', required=True, tracking=True, index=True)
    product_name = fields.Char(
        string='Producto (según cliente)',
        help='Nombre o descripción que ingresó el cliente; útil si el SKU ya no existe.')
    product_id = fields.Many2one(
        'product.product', string='Producto', tracking=True,
        help='Producto de nuestro catálogo con ese SKU. Vacío si es un producto '
             'discontinuado o que no está en la base.')
    serial_number = fields.Char(
        string='Número de serie', tracking=True,
        help='El cliente solo sube la fotografía del número de serie: lo transcribe '
             'el equipo durante el análisis (sale en el reporte para fabricantes).')
    description = fields.Text(string='Descripción del presunto defecto', required=True)

    photo_ids = fields.One2many('outside.warranty.photo', 'claim_id', string='Fotografías')
    photo_count = fields.Integer(compute='_compute_photo_count', string='N° de fotos')
    photo_token = fields.Char(
        string='Token de fotos', required=True, readonly=True, copy=False,
        default=lambda self: uuid.uuid4().hex, groups='base.group_user')
    photos_url = fields.Char(
        string='Link a fotografías', compute='_compute_photos_url',
        help='Página pública (sin inicio de sesión) con las fotografías del caso, '
             'para enviar al fabricante.')

    product_shipment_required = fields.Boolean(
        string='Exige envío del producto', tracking=True, copy=False)
    product_received_date = fields.Date(
        string='Producto recibido el', tracking=True, copy=False)
    invoice_id = fields.Many2one(
        'account.move', string='Factura de venta', tracking=True, copy=False,
        domain="[('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),"
               " ('commercial_partner_id', '=', commercial_partner_id)]",
        help='Factura con la que se vendió el producto (se busca durante el análisis).')
    resolution = fields.Selection(
        [('repair', 'Reparación gratuita'),
         ('replace', 'Reemplazo del producto'),
         ('credit_note', 'Nota de crédito')],
        string='Resolución', tracking=True, copy=False)
    resolution_label = fields.Char(compute='_compute_resolution_label')
    resolution_note = fields.Text(string='Detalle para el cliente', copy=False)
    rejection_reason = fields.Text(string='Motivo del rechazo', copy=False)
    user_id = fields.Many2one(
        'res.users', string='Responsable', tracking=True,
        domain="[('share', '=', False)]")

    _name_uniq = models.Constraint(
        'unique (name, company_id)', 'El número de caso debe ser único.')

    # ------------------------------------------------------------------
    # Cálculos
    # ------------------------------------------------------------------

    @api.depends('photo_ids')
    def _compute_photo_count(self):
        for claim in self:
            claim.photo_count = len(claim.photo_ids)

    @api.depends('resolution')
    def _compute_resolution_label(self):
        labels = dict(self._fields['resolution']._description_selection(self.env))
        for claim in self:
            claim.resolution_label = labels.get(claim.resolution, '')

    def _compute_photos_url(self):
        for claim in self:
            token = claim.sudo().photo_token
            claim.photos_url = (
                f'{claim.get_base_url()}/garantias/fotos/{claim.id}/{token}'
                if claim.id and token else False)

    def _compute_access_url(self):
        super()._compute_access_url()
        for claim in self:
            claim.access_url = f'/my/warranty/{claim.id}'

    @api.model
    def _find_product(self, sku):
        sku = (sku or '').strip()
        if not sku:
            return self.env['product.product']
        products = self.env['product.product'].sudo().with_context(active_test=False).search(
            [('default_code', '=ilike', sku)], limit=2)
        return products if len(products) == 1 else self.env['product.product']

    @api.onchange('sku')
    def _onchange_sku(self):
        product = self._find_product(self.sku)
        if product:
            self.product_id = product
            if not self.brand_id and product.product_brand_id:
                self.brand_id = product.product_brand_id

    # ------------------------------------------------------------------
    # Creación y número de caso: AAAAMMDD + correlativo del día (2 dígitos)
    # ------------------------------------------------------------------

    def _next_case_number(self, date):
        prefix = fields.Date.to_date(date).strftime('%Y%m%d')
        # Evita que dos solicitudes simultáneas tomen el mismo correlativo.
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s)', [int(prefix)])
        self.env.cr.execute(
            "SELECT name FROM outside_warranty_claim WHERE name LIKE %s",
            [f'{prefix}%'])
        last = 0
        for (name,) in self.env.cr.fetchall():
            suffix = name[len(prefix):]
            if suffix.isdigit():
                last = max(last, int(suffix))
        return f'{prefix}{last + 1:02d}'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('sku'):
                vals['sku'] = vals['sku'].strip()
                if not vals.get('product_id'):
                    product = self._find_product(vals['sku'])
                    if product:
                        vals['product_id'] = product.id
            if not vals.get('name') or vals['name'] == '/':
                date = vals.get('date') or fields.Date.context_today(self)
                vals['date'] = date
                vals['name'] = self._next_case_number(date)
        claims = super().create(vals_list)
        for claim in claims:
            claim._send_state_mail()
        return claims

    def write(self, vals):
        if 'state' not in vals:
            return super().write(vals)
        changed = self.filtered(lambda c: c.state != vals['state'])
        res = super().write(vals)
        for claim in changed:
            claim._send_state_mail()
        return res

    @api.constrains('state', 'rejection_reason', 'resolution')
    def _check_state_data(self):
        for claim in self:
            if claim.state == 'rejected' and not (claim.rejection_reason or '').strip():
                raise ValidationError(self.env._(
                    'Indica el motivo del rechazo del caso %s: el cliente lo recibe por correo.',
                    claim.name))
            if claim.state in ('approved', 'done') and not claim.resolution:
                raise ValidationError(self.env._(
                    'Indica la resolución del caso %s (reparación, reemplazo o nota de crédito).',
                    claim.name))

    def _send_state_mail(self):
        """Envía al cliente el correo del estado actual y lo deja en el historial."""
        self.ensure_one()
        template = self.env.ref(STATE_TEMPLATES[self.state], raise_if_not_found=False)
        if template and self.partner_id.email:
            # Si el cambio lo hace el portal (el propio cliente), el correo sale a nombre de la empresa.
            author = (self.company_id.partner_id if self.env.user.share
                      else self.env.user.partner_id)
            self.message_post_with_source(
                template, message_type='comment', subtype_xmlid='mail.mt_comment',
                author_id=author.id)

    # ------------------------------------------------------------------
    # Botones
    # ------------------------------------------------------------------

    def action_start_analysis(self):
        self.filtered(lambda c: c.state == 'new').write({'state': 'analysis'})

    def action_approve(self):
        for claim in self:
            if claim.state != 'analysis':
                raise UserError(self.env._('Solo se aprueban casos en análisis.'))
        self.write({'state': 'approved'})

    def action_reject(self):
        for claim in self:
            if claim.state not in ('new', 'analysis'):
                raise UserError(self.env._('Solo se rechazan casos ingresados o en análisis.'))
        self.write({'state': 'rejected'})

    def action_done(self):
        for claim in self:
            if claim.state != 'approved':
                raise UserError(self.env._('Solo se resuelven casos aprobados.'))
        self.write({'state': 'done'})

    def action_back_to_analysis(self):
        self.write({'state': 'analysis'})

    def action_request_product(self):
        template = self.env.ref('outside_warranty.mail_template_claim_product_request')
        for claim in self:
            claim.product_shipment_required = True
            if claim.partner_id.email:
                claim.message_post_with_source(
                    template, message_type='comment', subtype_xmlid='mail.mt_comment')

    def action_product_received(self):
        self.write({'product_received_date': fields.Date.context_today(self)})

    def action_open_photos(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.photos_url, 'target': 'new'}

    def action_regenerate_photo_token(self):
        """Invalida el link de fotos enviado antes (por si se compartió de más)."""
        for claim in self:
            claim.photo_token = uuid.uuid4().hex

    # ------------------------------------------------------------------
    # Portal
    # ------------------------------------------------------------------

    @api.model
    def _portal_domain(self, partner):
        return [('commercial_partner_id', '=', partner.commercial_partner_id.id)]
