import base64
import io
import logging
import random
import re

from markupsafe import Markup, escape
from PIL import Image, ImageChops

from odoo import http
from odoo.http import request
from odoo.addons.website.controllers.main import Website

_logger = logging.getLogger(__name__)

NEW_ARRIVALS_SHIPMENTS = 4      # últimos embarques (recepciones validadas)
NEW_ARRIVALS_PER_SHIPMENT = 3   # productos al azar de cada embarque
NEW_ARRIVALS_TOTAL = NEW_ARRIVALS_SHIPMENTS * NEW_ARRIVALS_PER_SHIPMENT  # 12: tres filas de 4
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB por archivo
ALLOWED_EXTENSIONS = ('.pdf',)

BUSINESS_TYPES = [
    ('tienda', 'Tienda física'),
    ('taller', 'Taller mecánico'),
    ('tienda_taller', 'Tienda y taller'),
    ('online', 'Tienda online'),
    ('fisica_online', 'Tienda física y online'),
]

# Regiones de norte a sur: (código de res.country.state, nombre visible)
REGIONS = [
    ('15', 'Arica y Parinacota'),
    ('01', 'Tarapacá'),
    ('02', 'Antofagasta'),
    ('CL-AT', 'Atacama'),
    ('04', 'Coquimbo'),
    ('05', 'Valparaíso'),
    ('13', 'Metropolitana de Santiago'),
    ('06', "Libertador Gral. Bernardo O'Higgins"),
    ('07', 'Maule'),
    ('16', 'Ñuble'),
    ('08', 'Biobío'),
    ('09', 'La Araucanía'),
    ('14', 'Los Ríos'),
    ('10', 'Los Lagos'),
    ('11', 'Aysén del Gral. Carlos Ibáñez del Campo'),
    ('12', 'Magallanes y de la Antártica Chilena'),
]

# (campo del formulario, etiqueta, obligatorio)
DOCUMENTS = [
    ('doc_erut', 'Copia del e-RUT', True),
]

TEXT_FIELDS = [
    # (campo, etiqueta, obligatorio)
    ('rut', 'RUT', True),
    ('razon_social', 'Razón social', True),
    ('giro', 'Giro', True),
    ('direccion', 'Dirección comercial', True),
    ('comuna', 'Comuna', True),
    ('contacto', 'Nombre de contacto', True),
    ('email', 'Correo electrónico', True),
    ('telefono', 'Teléfono', True),
    ('tipo_negocio', 'Tipo de negocio', True),
    ('sitio_web', 'Sitio web o redes sociales', False),
    ('mensaje', 'Mensaje', False),
]


# Logos de marca: se recorta el margen blanco o transparente que traen las
# imágenes (muchas son cuadradas con el logo en una franja angosta), para que
# todos ocupen su recuadro de la grilla de forma pareja.
LOGO_MAX_SIZE = (400, 200)
LOGO_PADDING = 0.04  # margen propio, como fracción del lado mayor del logo
_LOGO_CACHE = {}


def _trim_logo(raw):
    img = Image.open(io.BytesIO(raw))
    img = img.convert('RGBA')
    white = Image.new('RGBA', img.size, (255, 255, 255, 255))
    flat = Image.alpha_composite(white, img).convert('RGB')
    diff = ImageChops.difference(flat, Image.new('RGB', flat.size, (255, 255, 255)))
    bbox = diff.convert('L').point(lambda p: 255 if p > 20 else 0).getbbox()
    if bbox:
        img = img.crop(bbox)
    pad = int(round(max(img.size) * LOGO_PADDING))
    if pad:
        canvas = Image.new('RGBA', (img.width + 2 * pad, img.height + 2 * pad), (255, 255, 255, 0))
        canvas.paste(img, (pad, pad))
        img = canvas
    img.thumbnail(LOGO_MAX_SIZE, Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format='PNG', optimize=True)
    return out.getvalue()


def _clean_rut(value):
    return re.sub(r'[^0-9kK]', '', value or '').upper()


def _rut_is_valid(value):
    rut = _clean_rut(value)
    if len(rut) < 2 or not rut[:-1].isdigit():
        return False
    body, dv = rut[:-1], rut[-1]
    total, factor = 0, 2
    for digit in reversed(body):
        total += int(digit) * factor
        factor = 2 if factor == 7 else factor + 1
    expected = 11 - total % 11
    expected = {11: '0', 10: 'K'}.get(expected, str(expected))
    return dv == expected


def _format_rut(value):
    rut = _clean_rut(value)
    body, dv = rut[:-1], rut[-1]
    return '%s-%s' % ('{:,}'.format(int(body)).replace(',', '.'), dv)


class OutsideB2BLanding(Website):

    # ------------------------------------------------------------------
    # Portada
    # ------------------------------------------------------------------
    @http.route()
    def index(self, **kw):
        website = request.website
        if website.b2b_login_required and request.env.user._is_public():
            return request.render('outside_b2b_landing.landing', {
                'brands': self._b2b_landing_brands(),
                'new_arrivals': self._b2b_landing_new_arrivals(website),
            })
        response = super().index(**kw)
        # Con sesión en el B2B: la página de inicio normal, más "Nuestras marcas"
        # (con enlace al catálogo de cada marca) y "Recién llegados".
        if website.b2b_login_required and getattr(response, 'qcontext', None) is not None:
            response.qcontext.update({
                'b2b_home_sections': True,
                'brands': self._b2b_landing_brands(),
                'new_arrivals': self._b2b_landing_new_arrivals(website),
            })
        return response

    def _b2b_landing_brands(self):
        return request.env['wk.product.brand'].sudo().search(
            [('is_published', '=', True), ('image', '!=', False)],
            order='sequence, name',
        )

    def _b2b_landing_new_arrivals(self, website):
        """3 productos al azar de cada uno de los 4 últimos embarques (12 en total).

        Embarque = recepción validada de una orden de compra (así quedan fuera
        las devoluciones de clientes). Solo cuentan productos publicados en el
        sitio y con stock. Si un embarque aporta menos de 3, se completa con
        los embarques anteriores, para que la grilla quede siempre pareja.
        """
        env = request.env(su=True)
        Template = env['product.template']
        pickings = env['stock.picking'].search([
            ('state', '=', 'done'),
            ('picking_type_code', '=', 'incoming'),
            ('purchase_id', '!=', False),
        ], order='date_done desc, id desc', limit=40)
        shown = Template
        result = Template
        for picking in pickings:
            candidates = picking.move_ids.filtered(
                lambda m: m.state == 'done').product_id.product_tmpl_id.filtered(
                lambda t: t.is_published and t.sale_ok
                and t.website_id.id in (False, website.id)
                and t.qty_available > 0) - shown
            if not candidates:
                continue
            take = min(NEW_ARRIVALS_PER_SHIPMENT, len(candidates),
                       NEW_ARRIVALS_TOTAL - len(result))
            picked = Template.concat(*random.sample(list(candidates), take))
            shown |= picked
            result |= picked
            if len(result) >= NEW_ARRIVALS_TOTAL:
                break
        return result

    @http.route('/b2b-landing/marca/<int:brand_id>/logo', type='http', auth='public',
                website=True, sitemap=False)
    def b2b_landing_brand_logo(self, brand_id, **kw):
        brand = request.env['wk.product.brand'].sudo().browse(brand_id).exists()
        if not brand or not brand.is_published or not brand.image:
            raise request.not_found()
        key = (brand.id, str(brand.write_date))
        data = _LOGO_CACHE.get(key)
        if data is None:
            try:
                data = _trim_logo(base64.b64decode(brand.image))
            except Exception:
                _logger.warning('No se pudo recortar el logo de la marca %s', brand.id, exc_info=True)
                stream = request.env['ir.binary']._get_image_stream_from(
                    brand, 'image', width=400, height=200)
                return stream.get_response(max_age=86400)
            if len(_LOGO_CACHE) > 200:
                _LOGO_CACHE.clear()
            _LOGO_CACHE[key] = data
        return request.make_response(data, headers=[
            ('Content-Type', 'image/png'),
            ('Cache-Control', 'public, max-age=86400'),
        ])

    # ------------------------------------------------------------------
    # Solicitud de registro
    # ------------------------------------------------------------------
    def _b2b_regions(self):
        """Las 16 regiones de Chile, de norte a sur, como (estado, nombre visible).

        En la base, res.country.state de Chile mezcla regiones (códigos 01-16;
        Atacama es CL-AT) con provincias, y las regiones se llaman "I Región",
        "II Región"... Aquí se muestran solo las regiones, con su nombre.
        """
        chile = request.env.ref('base.cl')
        states = request.env['res.country.state'].sudo().search([
            ('country_id', '=', chile.id), ('code', 'in', [c for c, _n in REGIONS])])
        by_code = {s.code: s for s in states}
        return [(by_code[code], name) for code, name in REGIONS if code in by_code]

    def _b2b_registration_values(self, values=None, error=None):
        return {
            'values': values or {},
            'error': error,
            'regions': self._b2b_regions(),
            'business_types': BUSINESS_TYPES,
            'documents': DOCUMENTS,
        }

    @http.route('/registro-b2b', type='http', auth='public', website=True, sitemap=True)
    def b2b_registration(self, **kw):
        return request.render('outside_b2b_landing.registration',
                              self._b2b_registration_values())

    @http.route('/registro-b2b/gracias', type='http', auth='public', website=True, sitemap=False)
    def b2b_registration_thanks(self, **kw):
        return request.render('outside_b2b_landing.registration_thanks')

    @http.route('/registro-b2b/enviar', type='http', auth='public', website=True,
                methods=['POST'], sitemap=False)
    def b2b_registration_submit(self, **post):
        # Campo trampa: los bots lo llenan, las personas no lo ven.
        if post.get('empresa_web_confirm'):
            return request.redirect('/registro-b2b/gracias')

        values = {name: (post.get(name) or '').strip() for name, _label, _req in TEXT_FIELDS}
        values['state_id'] = post.get('state_id') or ''
        values['acepta'] = post.get('acepta') or ''

        missing = [label for name, label, required in TEXT_FIELDS
                   if required and not values[name]]
        if values['state_id'] not in {str(state.id) for state, _name in self._b2b_regions()}:
            values['state_id'] = ''
            missing.append('Región')
        if missing:
            return self._b2b_registration_error(
                values, 'Faltan datos obligatorios: %s.' % ', '.join(missing))
        if not _rut_is_valid(values['rut']):
            return self._b2b_registration_error(values, 'El RUT ingresado no es válido.')
        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', values['email']):
            return self._b2b_registration_error(values, 'El correo electrónico no es válido.')
        if not values['acepta']:
            return self._b2b_registration_error(
                values, 'Debes aceptar las condiciones de uso para enviar la solicitud.')

        files = []
        for name, label, required in DOCUMENTS:
            upload = request.httprequest.files.get(name)
            if not upload or not upload.filename:
                if required:
                    return self._b2b_registration_error(
                        values, 'Falta adjuntar: %s.' % label)
                continue
            filename = upload.filename
            if not filename.lower().endswith(ALLOWED_EXTENSIONS):
                return self._b2b_registration_error(
                    values, '%s: debe ser un archivo PDF.' % label)
            content = upload.read()
            if not content.startswith(b'%PDF'):
                return self._b2b_registration_error(
                    values, '%s: el archivo no es un PDF válido.' % label)
            if len(content) > MAX_FILE_SIZE:
                return self._b2b_registration_error(
                    values, '%s: el archivo supera los 10 MB.' % label)
            files.append((label, filename, content))

        lead = self._b2b_create_lead(values, files)
        _logger.info('Solicitud de registro B2B recibida: crm.lead %s', lead.id)
        return request.redirect('/registro-b2b/gracias')

    def _b2b_registration_error(self, values, message):
        return request.render('outside_b2b_landing.registration',
                              self._b2b_registration_values(values, message))

    def _b2b_create_lead(self, values, files):
        env = request.env(su=True)
        website = request.website
        chile = env.ref('base.cl')
        regions = {str(s.id): (s, name) for s, name in self._b2b_regions()}
        state, region_name = regions.get(values['state_id'], (env['res.country.state'], ''))
        business = dict(BUSINESS_TYPES).get(values['tipo_negocio'], values['tipo_negocio'])
        rut = _format_rut(values['rut'])

        rows = [
            ('RUT', rut),
            ('Razón social', values['razon_social']),
            ('Giro', values['giro']),
            ('Tipo de negocio', business),
            ('Dirección', values['direccion']),
            ('Comuna', values['comuna']),
            ('Región', region_name),
            ('Contacto', values['contacto']),
            ('Correo', values['email']),
            ('Teléfono', values['telefono']),
            ('Sitio web / redes', values['sitio_web']),
            ('Mensaje', values['mensaje']),
        ]
        description = Markup('<p><b>Solicitud de registro B2B</b> enviada desde %s</p><ul>%s</ul>') % (
            website.name,
            Markup('').join(
                Markup('<li><b>%s:</b> %s</li>') % (label, value) for label, value in rows if value),
        )

        use_leads = env.ref('crm.group_use_lead') in env.ref('base.group_user').all_implied_ids
        tag = env.ref('outside_b2b_landing.crm_tag_registro_b2b', raise_if_not_found=False)
        lead_vals = {
            'name': 'Registro B2B: %s (%s)' % (values['razon_social'], rut),
            'type': 'lead' if use_leads else 'opportunity',
            'partner_name': values['razon_social'],
            'contact_name': values['contacto'],
            'email_from': values['email'],
            'phone': values['telefono'],
            'website': values['sitio_web'] or False,
            'street': values['direccion'],
            'city': values['comuna'],
            'state_id': state.id or False,
            'country_id': chile.id,
            'description': description,
            'tag_ids': [(6, 0, tag.ids)] if tag else False,
        }
        # Equipo: el por defecto del sitio o, si no hay, el que tiene asignado
        # este sitio. Vendedor: el por defecto del sitio o ninguno (sin esto
        # quedaría el usuario público, que es quien envía el formulario).
        team = website.crm_default_team_id if 'crm_default_team_id' in website._fields else False
        if not team:
            team = env['crm.team'].search([('website_ids', 'in', website.id)], limit=1)
        user = website.crm_default_user_id if 'crm_default_user_id' in website._fields else False
        lead_vals['team_id'] = team.id if team else False
        lead_vals['user_id'] = user.id if user else False
        lead = env['crm.lead'].with_context(mail_create_nosubscribe=True).create(lead_vals)

        names = ['%s - %s' % (label, filename) for label, filename, _content in files]
        lead.message_post(
            body=(Markup('Documento adjunto a la solicitud de registro B2B:<br/>%s') % Markup('<br/>').join(
                escape(name) for name in names)) if names else 'Solicitud sin documento adjunto.',
            attachments=[(name, content) for name, (_l, _f, content) in zip(names, files)],
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )
        return lead
