from odoo import fields, models


class Website(models.Model):
    _inherit = 'website'

    warranty_portal = fields.Boolean(
        string='Garantías en el portal',
        help='Muestra la sección de garantías en Mi cuenta de este sitio (B2B).')
