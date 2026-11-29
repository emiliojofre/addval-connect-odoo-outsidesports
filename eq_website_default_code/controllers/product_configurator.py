# Port 19 (Outside Sports): el diálogo "Configurar" (selección de variante antes
# de añadir al carrito) muestra el SKU de la variante elegida.
from odoo.addons.website_sale.controllers.product_configurator import (
    WebsiteSaleProductConfiguratorController,
)


class EqProductConfiguratorController(WebsiteSaleProductConfiguratorController):

    def _get_basic_product_information(self, product_or_template, pricelist, combination, **kwargs):
        values = super()._get_basic_product_information(
            product_or_template, pricelist, combination, **kwargs
        )
        values['default_code'] = product_or_template.default_code or False
        return values
