from odoo import models

# Rutas que un visitante sin sesión puede abrir en un sitio con login B2B.
_PUBLIC_EXACT = {
    '/',
    '/registro-b2b',
    '/registro-b2b/enviar',
    '/registro-b2b/gracias',
    # Páginas enlazadas desde el pie de página y desde el formulario.
    '/condiciones-de-uso',
    '/envios-y-entregas',
    '/devoluciones-y-reembolsos',
    '/pagos-y-precios',
    '/robots.txt',
}
_PUBLIC_PREFIXES = (
    '/b2b-landing/',
)


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _addval_b2b_path_whitelisted(cls, path):
        if path in _PUBLIC_EXACT or path.startswith(_PUBLIC_PREFIXES):
            return True
        return super()._addval_b2b_path_whitelisted(path)
