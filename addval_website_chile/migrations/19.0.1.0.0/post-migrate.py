# Upgrade 16 -> 19 (Outside Sports):
# 1) Borra las vistas del módulo que ya no están en su XML (y sus copias por
#    sitio) antes de que Odoo valide las vistas del módulo.
# 2) En 19 mostrar precios con o sin IVA es un ajuste por sitio: el B2C (id 3)
#    con IVA incluido y los demás sin IVA, como hacía este módulo en 16.
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

MODULE = 'addval_website_chile'
B2C_WEBSITE_ID = 3


def _drop_obsolete_views(env):
    loaded = env.registry.loaded_xmlids
    imds = env['ir.model.data'].search([('module', '=', MODULE), ('model', '=', 'ir.ui.view')])
    obsolete = imds.filtered(lambda d: '%s.%s' % (d.module, d.name) not in loaded)
    View = env['ir.ui.view']
    views = View.browse(obsolete.mapped('res_id')).exists()
    if views:
        keys = [k for k in views.mapped('key') if k != 'auth_signup.signup']
        cows = View.search([('key', 'in', keys), ('website_id', '!=', False)])
        cows -= views
        _logger.info("upgrade19 %s: borrando vistas obsoletas %s y copias %s", MODULE, views.ids, cows.ids)
        (cows | views).with_context(no_cow=True, _force_unlink=True).unlink()
    obsolete.exists().unlink()


def _set_tax_display(env):
    for website in env['website'].search([]):
        value = 'tax_included' if website.id == B2C_WEBSITE_ID else 'tax_excluded'
        if website.show_line_subtotals_tax_selection != value:
            website.show_line_subtotals_tax_selection = value
            _logger.info("upgrade19 %s: sitio %s -> %s", MODULE, website.id, value)


def _set_signup_scope(env):
    """Registro libre solo en el B2C; en los demás sitios, por invitación.
    En 16 se conseguía editando a mano auth_signup.signup (vista genérica),
    pero el upgrade de Odoo restablece esa vista."""
    for website in env['website'].search([]):
        value = 'b2c' if website.id == B2C_WEBSITE_ID else 'b2b'
        if website.auth_signup_uninvited != value:
            website.auth_signup_uninvited = value
            _logger.info("upgrade19 %s: registro sitio %s -> %s", MODULE, website.id, value)


TAX_INDICATION_B2B = """<t t-name="website_sale.tax_indication">
        <span t-if="website.show_line_subtotals_tax_selection == 'tax_excluded'" class="fs-6 fw-normal text-muted text-nowrap">+ IVA</span>
        <span t-else="" class="fs-6 fw-normal text-muted text-nowrap">IVA incluido</span>
    </t>"""


def _set_b2b_tax_indication(env):
    """La copia B2B de website_sale.tax_indication viene de 16 con la etiqueta
    vacía (un carácter invisible): en el editor web de 19 el texto que se
    escribe junto al precio cae dentro del campo "Precio de venta" y el editor
    intenta guardar "$ 151.008 + IVA" como precio (error de validación).
    Se reescribe con la estructura de 19 y el texto "+ IVA" de 16."""
    views = env['ir.ui.view'].search([
        ('key', '=', 'website_sale.tax_indication'),
        ('website_id', '!=', False),
        ('website_id', '!=', B2C_WEBSITE_ID),
    ])
    for view in views:
        view.with_context(no_cow=True).write({'arch': TAX_INDICATION_B2B})
    _logger.info("upgrade19 %s: etiqueta de impuestos '+ IVA' en %s", MODULE, views.ids)


def _disable_base_unit_price(env):
    """En 19 el "Precio de referencia por unidad" (website_sale.group_show_uom_price)
    se muestra en todas las fichas de producto ("$ 217.588 / Unidad(es)").
    Outside Sports no lo usa: se desactiva como lo hace Ajustes > Sitio web."""
    implied = env.ref('website_sale.group_show_uom_price', raise_if_not_found=False)
    if not implied:
        return
    groups = env.ref('base.group_user') | env.ref('base.group_portal') | env.ref('base.group_public')
    groups.sudo()._remove_group(implied)
    implied.sudo().write({'user_ids': [(5, 0, 0)]})
    _logger.info("upgrade19 %s: precio por unidad de referencia desactivado", MODULE)


HIDDEN_HEADER_VIEWS = ['website.header_text_element', 'website.header_call_to_action']
HEADER_WEBSITE_IDS = [2, B2C_WEBSITE_ID]  # B2B y B2C


def _hide_header_phone_and_cta(env):
    """Oculta en el encabezado el teléfono (bloque de texto) y el botón
    "Contáctenos" en B2B y B2C, igual que las opciones "Visuales: T" y
    "Acciones: llamada a la acción" del editor (vistas por sitio)."""
    View = env['ir.ui.view']
    for website_id in HEADER_WEBSITE_IDS:
        for key in HIDDEN_HEADER_VIEWS:
            view = View.search([('key', '=', key), ('website_id', '=', website_id)], limit=1)
            if not view:
                generic = View.search([('key', '=', key), ('website_id', '=', False)], limit=1)
                if not generic:
                    continue
                # Escribir con website_id en el contexto crea la copia del sitio.
                generic.with_context(website_id=website_id).write({'active': False})
            elif view.active:
                view.write({'active': False})
    _logger.info("upgrade19 %s: teléfono y Contáctenos ocultos en el encabezado de %s",
                 MODULE, HEADER_WEBSITE_IDS)


# Paleta del B2B en 16 (sin tema: paleta por defecto de Odoo 16), leída del
# sitio en producción el 28-11-2026. En 19 la paleta por defecto cambió (morado).
B2B_WEBSITE_ID = 2
B2B_PALETTE_16 = {
    'o-color-1': '#35979c',
    'o-color-2': '#685563',
    'o-color-3': '#F6F6F6',
    'o-color-4': '#FFFFFF',
    'o-color-5': '#383E45',
    # Pie con la combinación 5 (gris oscuro) como en 16; en 19 por defecto es
    # la 2 (gris claro). Copyright con el velo oscuro de 16 (en 19 es transparente).
    'footer': '5',
    'copyright-custom': 'rgba(0, 0, 0, 0.15)',
}


B2B_WEBSITE_VALUES_16 = {
    'font': "'SYSTEM_FONTS'",
    'headings-font': "'SYSTEM_FONTS'",
    'h1-font-size': '2.5rem',
    'h2-font-size': '2rem',
    'h3-font-size': '1.75rem',
}


def _set_b2b_palette(env):
    """Colores del tema del B2B como en 16, igual que los guarda el editor
    (personalización de user_color_palette.scss del sitio)."""
    env['website.assets'].with_context(website_id=B2B_WEBSITE_ID).make_scss_customization(
        '/website/static/src/scss/options/colors/user_color_palette.scss', dict(B2B_PALETTE_16),
    )
    # Fuentes y títulos como en 16: fuente del sistema (en 19 por defecto Inter /
    # Inter Tight) y h1-h3 con los tamaños de Bootstrap 5 (en 19 son mayores).
    env['website.assets'].with_context(website_id=B2B_WEBSITE_ID).make_scss_customization(
        '/website/static/src/scss/options/user_values.scss', dict(B2B_WEBSITE_VALUES_16),
    )
    # Fotos del listado completas (sin recortar), como en 16 donde la opción
    # "Rellenar" (products_thumb_cover) estaba desactivada en el B2B.
    website = env['website'].browse(B2B_WEBSITE_ID)
    # Tampoco descripción en el listado (en 16 products_description estaba
    # desactivada en el B2B) ni segunda foto al pasar el ratón (no existía en 16).
    classes = (website.shop_opt_products_design_classes or '').split()
    # Sin ícono de lista de deseos en el listado del B2B (pedido 29-11-2026).
    drop = {'o_wsale_products_opt_thumb_cover', 'o_wsale_products_opt_has_description',
            'o_wsale_products_opt_img_secondary_show', 'o_wsale_products_opt_has_wishlist'}
    kept = [c for c in classes if c not in drop]
    if kept != classes:
        website.shop_opt_products_design_classes = ' '.join(kept)
    _logger.info("upgrade19 %s: paleta, pie, fuentes y fotos de 16 en el sitio %s", MODULE, B2B_WEBSITE_ID)


def _set_b2c_listing(env):
    """Listado del B2C sin descripción del producto (pedido 29-11-2026) y
    fuentes/títulos como en 16 (las fotos ya rellenan 1:1 como en 16)."""
    env['website.assets'].with_context(website_id=B2C_WEBSITE_ID).make_scss_customization(
        '/website/static/src/scss/options/user_values.scss', dict(B2B_WEBSITE_VALUES_16),
    )
    website = env['website'].browse(B2C_WEBSITE_ID)
    classes = (website.shop_opt_products_design_classes or '').split()
    kept = [c for c in classes if c != 'o_wsale_products_opt_has_description']
    if kept != classes:
        website.shop_opt_products_design_classes = ' '.join(kept)
    _logger.info("upgrade19 %s: listado B2C sin descripción y fuentes de 16", MODULE)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    _drop_obsolete_views(env)
    _set_tax_display(env)
    _set_signup_scope(env)
    _set_b2b_tax_indication(env)
    _disable_base_unit_price(env)
    _hide_header_phone_and_cta(env)
    _set_b2b_palette(env)
    _set_b2c_listing(env)
