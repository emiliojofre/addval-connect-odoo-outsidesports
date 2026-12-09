import base64
import hmac
import io
import zipfile

from odoo import http
from odoo.exceptions import UserError
from odoo.http import content_disposition, request

from odoo.addons.portal.controllers.portal import CustomerPortal, pager as portal_pager

MAX_PHOTO_SIZE = 15 * 1024 * 1024
MAX_DEFECT_PHOTOS = 8
IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.gif')


class WarrantyPortal(CustomerPortal):

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------

    @staticmethod
    def _warranty_enabled():
        return bool(getattr(request, 'website', None) and request.website.warranty_portal)

    def _warranty_domain(self):
        return request.env['outside.warranty.claim']._portal_domain(request.env.user.partner_id)

    def _warranty_get(self, claim_id):
        return request.env['outside.warranty.claim'].sudo().search(
            self._warranty_domain() + [('id', '=', claim_id)], limit=1)

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if 'warranty_count' in counters:
            values['warranty_count'] = (
                request.env['outside.warranty.claim'].sudo().search_count(self._warranty_domain())
                if self._warranty_enabled() else 0)
        return values

    def _prepare_portal_layout_values(self):
        values = super()._prepare_portal_layout_values()
        values['warranty_enabled'] = self._warranty_enabled()
        return values

    @staticmethod
    def _read_photo(upload):
        """Devuelve (nombre, base64) o un mensaje de error."""
        data = upload.read() if upload else b''
        name = (upload.filename or '') if upload else ''
        if not data:
            return None
        if len(data) > MAX_PHOTO_SIZE:
            return request.env._('La foto %s supera los 15 MB.', name)
        mimetype = (upload.mimetype or '').lower()
        if not (mimetype in ('image/jpeg', 'image/png', 'image/webp', 'image/gif')
                or name.lower().endswith(IMAGE_EXTENSIONS)):
            return request.env._('El archivo %s no es una imagen JPG, PNG o WEBP.', name)
        return name, base64.b64encode(data)

    # ------------------------------------------------------------------
    # Listado, formulario y detalle
    # ------------------------------------------------------------------

    @http.route(['/my/warranty', '/my/warranty/page/<int:page>'], type='http', auth='user',
                website=True)
    def portal_my_warranty(self, page=1, **kw):
        if not self._warranty_enabled():
            return request.redirect('/my')
        Claim = request.env['outside.warranty.claim'].sudo()
        domain = self._warranty_domain()
        pager = portal_pager(url='/my/warranty', total=Claim.search_count(domain),
                             page=page, step=20)
        values = self._prepare_portal_layout_values()
        values.update({
            'page_name': 'warranty',
            'claims': Claim.search(domain, limit=20, offset=pager['offset']),
            'pager': pager,
            'created': kw.get('created'),
        })
        return request.render('outside_warranty.portal_my_warranty', values)

    def _render_warranty_form(self, error=None, posted=None):
        values = self._prepare_portal_layout_values()
        values.update({
            'page_name': 'warranty_new',
            'brands': request.env['wk.product.brand'].sudo().search([], order='name'),
            'error': error or [],
            'posted': posted or {},
            'max_defect_photos': MAX_DEFECT_PHOTOS,
        })
        return request.render('outside_warranty.portal_warranty_new', values)

    @http.route(['/my/warranty/new'], type='http', auth='user', website=True)
    def portal_warranty_new(self, **kw):
        if not self._warranty_enabled():
            return request.redirect('/my')
        return self._render_warranty_form()

    @http.route(['/my/warranty/submit'], type='http', auth='user', website=True,
                methods=['POST'])
    def portal_warranty_submit(self, **post):
        if not self._warranty_enabled():
            return request.redirect('/my')
        _ = request.env._
        errors = []
        fields_text = {
            key: (post.get(key) or '').strip()
            for key in ('brand_id', 'sku', 'product_name', 'serial_number',
                        'customer_ref', 'description')
        }
        brand = request.env['wk.product.brand'].sudo().browse(
            int(fields_text['brand_id'])) if fields_text['brand_id'].isdigit() else None
        if not brand or not brand.exists():
            errors.append(_('Selecciona la marca del producto.'))
        if not fields_text['sku']:
            errors.append(_('Ingresa el SKU del producto.'))
        if not fields_text['serial_number']:
            errors.append(_('Ingresa el número de serie del producto.'))
        if not fields_text['description']:
            errors.append(_('Describe el presunto defecto.'))

        files = request.httprequest.files
        defect_photos, serial_photos = [], []
        for key, target in (('defect_photos', defect_photos), ('serial_photo', serial_photos)):
            for upload in files.getlist(key):
                result = self._read_photo(upload)
                if isinstance(result, tuple):
                    target.append(result)
                elif result:
                    errors.append(result)
        if not defect_photos:
            errors.append(_('Adjunta al menos una fotografía del presunto defecto.'))
        elif len(defect_photos) > MAX_DEFECT_PHOTOS:
            errors.append(_('Puedes adjuntar hasta %s fotografías del defecto.', MAX_DEFECT_PHOTOS))
        if not serial_photos:
            errors.append(_('Adjunta la fotografía del número de serie.'))

        if errors:
            return self._render_warranty_form(error=errors, posted=fields_text)

        partner = request.env.user.partner_id
        photos = [(0, 0, {'kind': 'defect', 'sequence': i, 'name': name, 'image': data})
                  for i, (name, data) in enumerate(defect_photos)]
        photos += [(0, 0, {'kind': 'serial', 'sequence': i, 'name': name, 'image': data})
                   for i, (name, data) in enumerate(serial_photos[:1])]
        try:
            with request.env.cr.savepoint():
                claim = self._warranty_create(partner, brand, fields_text, photos)
        except UserError as exc:
            return self._render_warranty_form(
                error=[_('No pudimos leer una de las fotografías (%s). Prueba con una foto JPG o PNG.',
                         exc.args[0] if exc.args else '')],
                posted=fields_text)
        claim.message_post(
            body=_('Solicitud ingresada desde el portal por %s.', partner.name),
            author_id=partner.id, subtype_xmlid='mail.mt_note')
        return request.redirect(f'/my/warranty?created={claim.name}')

    def _warranty_create(self, partner, brand, fields_text, photos):
        return request.env['outside.warranty.claim'].sudo().with_context(
            mail_create_nosubscribe=True).create({
                'partner_id': partner.id,
                'company_id': request.website.company_id.id,
                'brand_id': brand.id,
                'sku': fields_text['sku'],
                'product_name': fields_text['product_name'] or False,
                'serial_number': fields_text['serial_number'],
                'customer_ref': fields_text['customer_ref'] or False,
                'description': fields_text['description'],
                'photo_ids': photos,
            })

    @http.route(['/my/warranty/<int:claim_id>'], type='http', auth='user', website=True)
    def portal_warranty_detail(self, claim_id, **kw):
        if not self._warranty_enabled():
            return request.redirect('/my')
        claim = self._warranty_get(claim_id)
        if not claim:
            return request.redirect('/my/warranty')
        values = self._prepare_portal_layout_values()
        values.update({'page_name': 'warranty_detail', 'claim': claim})
        return request.render('outside_warranty.portal_warranty_detail', values)

    @http.route(['/my/warranty/photo/<int:photo_id>'], type='http', auth='user', website=True)
    def portal_warranty_photo(self, photo_id, size=None, **kw):
        photo = request.env['outside.warranty.photo'].sudo().browse(photo_id).exists()
        if not photo or not self._warranty_get(photo.claim_id.id):
            raise request.not_found()
        field = 'image_256' if size == 'small' else 'image'
        return request.env['ir.binary']._get_image_stream_from(
            photo, field_name=field).get_response()


class WarrantyPhotos(http.Controller):
    """Página pública con las fotografías de un caso, para el fabricante."""

    @staticmethod
    def _claim_from_token(claim_id, token):
        claim = request.env['outside.warranty.claim'].sudo().browse(claim_id).exists()
        if not claim or not token or not hmac.compare_digest(claim.photo_token, token):
            raise request.not_found()
        return claim

    # Sin website=True: así el login obligatorio del sitio B2B no redirige al fabricante.
    @http.route(['/garantias/fotos/<int:claim_id>/<string:token>'], type='http',
                auth='public', sitemap=False)
    def warranty_photos(self, claim_id, token, **kw):
        claim = self._claim_from_token(claim_id, token)
        return request.render('outside_warranty.warranty_photos_page', {
            'claim': claim,
            'token': token,
        })

    @http.route(['/garantias/fotos/<int:claim_id>/<string:token>/<int:photo_id>'],
                type='http', auth='public', sitemap=False)
    def warranty_photo(self, claim_id, token, photo_id, size=None, **kw):
        claim = self._claim_from_token(claim_id, token)
        photo = claim.photo_ids.filtered(lambda p: p.id == photo_id)
        if not photo:
            raise request.not_found()
        field = 'image_256' if size == 'small' else 'image'
        index = (claim.photo_ids.filtered(lambda p: p.kind == photo.kind).ids.index(photo.id) + 1)
        return request.env['ir.binary']._get_image_stream_from(
            photo, field_name=field, filename=photo._download_name(index),
        ).get_response(as_attachment=bool(kw.get('download')))

    @http.route(['/garantias/fotos/<int:claim_id>/<string:token>/zip'],
                type='http', auth='public', sitemap=False)
    def warranty_photos_zip(self, claim_id, token, **kw):
        claim = self._claim_from_token(claim_id, token)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for kind in ('defect', 'serial'):
                for index, photo in enumerate(claim.photo_ids.filtered(lambda p: p.kind == kind), 1):
                    archive.writestr(photo._download_name(index), base64.b64decode(photo.image))
        content = buffer.getvalue()
        return request.make_response(content, headers=[
            ('Content-Type', 'application/zip'),
            ('Content-Length', len(content)),
            ('Content-Disposition', content_disposition(f'garantia_{claim.name}.zip')),
        ])
