from . import controllers
from . import models


def post_init_hook(env):
    """Activa la sección de garantías en el sitio B2B."""
    env['website'].search([('name', 'ilike', 'B2B')]).write({'warranty_portal': True})
