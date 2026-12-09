from odoo import http
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal


class ConsignmentPortal(CustomerPortal):

    def _prepare_portal_layout_values(self):
        values = super()._prepare_portal_layout_values()
        partner = request.env.user.partner_id
        values['consignment_location_count'] = len(
            request.env['stock.location']._get_portal_consignment_locations(partner))
        return values

    @staticmethod
    def _consignment_parse_qty(value):
        """Cantidad ingresada por el cliente: None si viene vacía o inválida."""
        value = (value or '').strip().replace(',', '.')
        if not value:
            return None
        try:
            qty = float(value)
        except ValueError:
            return None
        return qty if qty >= 0 else None

    def _consignment_locations(self):
        partner = request.env.user.partner_id
        return request.env['stock.location']._get_portal_consignment_locations(partner)

    def _render_consignment(self, locations, saved_count=None, error=None,
                            error_location=None, posted=None):
        values = self._prepare_portal_layout_values()
        values.update({
            'page_name': 'consignment',
            'consignment_data': [{
                'location': location,
                'stock': location._get_consignment_stock(),
                'last_count': location.consignment_last_count_id,
            } for location in locations],
            'saved_count': saved_count,
            'error': error,
            'error_location': error_location,
            'posted': posted or {},
        })
        return request.render('outside_consignment.portal_my_consignment', values)

    @http.route(['/my/consignment'], type='http', auth='user', website=True)
    def portal_my_consignment(self, saved=None, **kw):
        locations = self._consignment_locations()
        saved_count = None
        if saved and saved.isdigit():
            saved_count = request.env['stock.consignment.count'].sudo().search([
                ('id', '=', int(saved)), ('location_id', 'in', locations.ids)])
        return self._render_consignment(locations, saved_count=saved_count)

    @http.route(['/my/consignment/submit'], type='http', auth='user', website=True,
                methods=['POST'])
    def portal_my_consignment_submit(self, location_id=None, note=None, **post):
        locations = self._consignment_locations()
        location = locations.filtered(lambda l: str(l.id) == str(location_id))
        if not location:
            return request.redirect('/my/consignment')

        stock = location._get_consignment_stock()
        lines = []
        missing = False
        for product, qty_system in stock.items():
            qty_counted = self._consignment_parse_qty(post.get(f'qty_{product.id}'))
            if qty_counted is None:
                missing = True
                continue
            lines.append((0, 0, {
                'product_id': product.id,
                'qty_system': qty_system,
                'qty_counted': qty_counted,
            }))
        if missing or not lines:
            return self._render_consignment(
                locations, error='missing' if missing else 'empty',
                error_location=location, posted=dict(post, note=note or ''))

        partner = request.env.user.partner_id
        count = request.env['stock.consignment.count'].sudo().create({
            'location_id': location.id,
            'partner_id': partner.id,
            'user_id': request.env.user.id,
            'note': (note or '').strip() or False,
            'line_ids': lines,
        })
        count.message_post(
            body=request.env._('Conteo ingresado desde el portal por %s.', partner.name),
            author_id=partner.id,
        )
        return request.redirect(f'/my/consignment?saved={count.id}')
