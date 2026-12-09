from odoo import fields, models


class OutsideWarrantyPhoto(models.Model):
    """Fotografía de una solicitud de garantía (defecto o número de serie)."""

    _name = 'outside.warranty.photo'
    _description = 'Fotografía de garantía'
    _order = 'claim_id, kind, sequence, id'

    claim_id = fields.Many2one(
        'outside.warranty.claim', string='Caso', required=True, ondelete='cascade', index=True)
    kind = fields.Selection(
        [('defect', 'Defecto'), ('serial', 'Número de serie')],
        string='Tipo', required=True, default='defect')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Archivo')
    image = fields.Image(string='Fotografía', required=True, max_width=2560, max_height=2560)
    image_256 = fields.Image(related='image', max_width=256, max_height=256, store=True)

    def _download_name(self, index):
        """Nombre del archivo dentro del ZIP: <caso>_<tipo>_<n>.<ext>."""
        self.ensure_one()
        extension = (self.name or '').rsplit('.', 1)[-1].lower() if '.' in (self.name or '') else ''
        if extension not in ('jpg', 'jpeg', 'png', 'webp', 'gif'):
            extension = 'jpg'
        kind = 'serie' if self.kind == 'serial' else 'defecto'
        return f'{self.claim_id.name}_{kind}_{index}.{extension}'
