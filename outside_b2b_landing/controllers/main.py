import base64
import io
import logging
import random
import re
import unicodedata

from markupsafe import Markup, escape
from PIL import Image, ImageChops

from odoo import http
from odoo.http import request
from odoo.tools.pdf import PdfReader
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


# Contacto que se crea con cada solicitud
PAYMENT_TERM_NAME = 'Crédito'
PRICELIST_NAME = 'Distribuidores (con oferta)'
CARRIER_TYPE = 'alas_express'  # método de envío Alas Express de la región
DEFAULT_DTE_EMAIL = 'facturacionmipyme@sii.cl'  # si el SII no informa mail DTE
NEW_LEAD_NOTIFY = 'contacto@outsidesports.cl'   # aviso de cada solicitud nueva


def _norm(text):
    """Mayúsculas, sin tildes ni espacios repetidos (para comparar comunas)."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', text).strip().upper()


def _erut_data(content):
    """Lee la cédula e-RUT (PDF del SII): RUT y dirección de la casa matriz.

    El texto trae "DIRECCIÓN PRINCIPAL (CASA MATRIZ) <dirección> <COMUNA> RUT
    <rut>". Devuelve {'rut': ..., 'direccion': ...} con lo que encuentre.
    """
    reader = PdfReader(io.BytesIO(content))
    page = reader.pages[0]
    text = page.extract_text() if hasattr(page, 'extract_text') else page.extractText()
    text = re.sub(r'\s+', ' ', text or '')
    data = {}
    match = re.search(r'DIRECCI.N PRINCIPAL \(CASA MATRIZ\)\s*(.+?)\s*RUT\s*\d', text, re.I)
    if match:
        data['direccion'] = re.sub(r'\s+', ' ', re.sub(r'\bNULL\b', ' ', match.group(1))).strip()
    match = re.search(r'\bRUT\s*(\d{1,2}\.?\d{3}\.?\d{3}-[\dkK])', text)
    if match:
        data['rut'] = match.group(1)
    return data


def _strip_comuna(street, comunas):
    """Quita la comuna del final de la dirección, si está (la primera que calce)."""
    words = street.split()
    norm_words = [_norm(w) for w in words]
    for comuna in sorted({_norm(c) for c in comunas if c}, key=len, reverse=True):
        parts = comuna.split()
        if len(parts) < len(words) and norm_words[-len(parts):] == parts:
            return ' '.join(words[:-len(parts)]).strip(' ,')
    return street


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
        # B2B con sesión y sitios abiertos (B2C): la página de inicio normal, más
        # "Nuestras marcas" (con enlace al catálogo de cada marca) y "Recién llegados".
        if getattr(response, 'qcontext', None) is not None:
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
        self._b2b_create_partner(lead, values, files)
        self._b2b_notify_new_lead(lead)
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

    # ------------------------------------------------------------------
    # Contacto del cliente
    # ------------------------------------------------------------------
    def _b2b_create_partner(self, lead, values, files):
        """Crea el contacto de la empresa y lo asigna a la oportunidad.

        Si algo falla, la solicitud igual queda registrada: el detalle va como
        nota en la oportunidad.
        """
        try:
            with request.env.cr.savepoint():
                partner, notes = self._b2b_partner_from_request(values, files)
                lead.partner_id = partner
        except Exception as e:
            _logger.exception('Registro B2B: no se pudo crear el contacto (crm.lead %s)', lead.id)
            notes = ['No se pudo crear el contacto automáticamente: %s' % e]
        lead.message_post(
            body=Markup('<b>Contacto del cliente</b><ul>%s</ul>') % Markup('').join(
                Markup('<li>%s</li>') % n for n in notes),
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )

    def _b2b_partner_from_request(self, values, files):
        env = request.env(su=True)
        website = request.website
        company = website.company_id
        env = env(context=dict(env.context, allowed_company_ids=company.ids,
                               lang='es_CL', mail_create_nosubscribe=True))
        Partner = env['res.partner'].with_company(company)
        chile = env.ref('base.cl')
        rut = _format_rut(values['rut']).replace('.', '')
        notes = []

        # ¿Ya existe? Se asigna el contacto existente, sin modificarlo.
        clean = _clean_rut(rut)
        existing = Partner.search([
            ('parent_id', '=', False),
            ('vat', 'in', [rut, clean, 'CL' + clean, _format_rut(values['rut'])]),
        ], limit=1)
        if existing:
            return existing, ['Ya existía un contacto con el RUT %s: %s (no se modificó).' % (rut, existing.display_name)]

        regions = {str(s.id): s for s, _name in self._b2b_regions()}
        state = regions.get(values['state_id'], env['res.country.state'])
        city = self._b2b_find_city(env, values['comuna'], state)

        payment_term = env['account.payment.term'].search([('name', '=', PAYMENT_TERM_NAME)], limit=1)
        pricelist = env['product.pricelist'].search([('name', '=', PRICELIST_NAME)], limit=1)
        carrier = env['delivery.carrier'].search([
            ('delivery_type', '=', CARRIER_TYPE), ('state_ids', 'in', state.ids)], limit=1) if state else False
        rut_type = env.ref('l10n_cl.it_RUT', raise_if_not_found=False)

        vals = {
            'name': values['razon_social'],
            'is_company': True,
            'company_type': 'company',
            'vat': rut,
            'country_id': chile.id,
            'state_id': state.id or False,
            'city': city.name if city else values['comuna'],
            'city_id': city.id if city else False,
            'zip': city.zipcode if city and city.zipcode else False,
            'street': values['direccion'],
            'email': values['email'],
            'phone': values['telefono'],
            'website': values['sitio_web'] or False,
            'l10n_cl_activity_description': values['giro'][:80],
            'l10n_cl_sii_taxpayer_type': '1',
            'website_id': website.id,
            'lang': 'es_CL',
        }
        if rut_type:
            vals['l10n_latam_identification_type_id'] = rut_type.id
        if payment_term:
            vals['property_payment_term_id'] = payment_term.id
        else:
            notes.append('No se encontró el plazo de pago "%s".' % PAYMENT_TERM_NAME)
        if pricelist:
            vals['property_product_pricelist'] = pricelist.id
        else:
            notes.append('No se encontró la tarifa "%s".' % PRICELIST_NAME)
        if carrier:
            vals['property_delivery_carrier_id'] = carrier.id
        else:
            notes.append('No se encontró un método de envío Alas Express para la región.')
        partner = Partner.create(vals)
        notes.insert(0, Markup('Contacto creado: <a href="/odoo/contacts/%s">%s</a>') % (partner.id, partner.name))

        # Datos del SII (botón "Actualizar Datos SII", vía LibreDTE)
        if hasattr(partner, 'action_update_from_sii'):
            try:
                with env.cr.savepoint():
                    partner.action_update_from_sii()
                notes.append('Datos del SII actualizados.')
            except Exception as e:
                notes.append('No se pudieron actualizar los datos del SII: %s' % e)

        # Mail DTE: si el SII no lo informa, el de facturación MiPyme del SII
        if 'l10n_cl_dte_email' in partner._fields and not partner.l10n_cl_dte_email:
            partner.l10n_cl_dte_email = DEFAULT_DTE_EMAIL
            notes.append('Sin mail DTE en el SII; se dejó %s.' % DEFAULT_DTE_EMAIL)

        # Dirección del e-RUT (sin la comuna) y comuna/región del formulario
        address_vals = {
            'country_id': chile.id,
            'state_id': state.id or False,
            'city_id': city.id if city else False,
            'city': city.name if city else values['comuna'],
            'zip': city.zipcode if city and city.zipcode else False,
        }
        erut = {}
        if files:
            try:
                erut = _erut_data(files[0][2])
            except Exception as e:
                _logger.warning('Registro B2B: no se pudo leer el e-RUT', exc_info=True)
                notes.append('No se pudo leer el e-RUT: %s' % e)
        if erut.get('direccion'):
            comunas = [values['comuna'], city.name if city else '']
            comunas += env['res.city'].search([('country_id', '=', chile.id)]).mapped('name')
            address_vals['street'] = _strip_comuna(erut['direccion'], comunas)
            notes.append('Dirección tomada del e-RUT: %s' % address_vals['street'])
        else:
            address_vals['street'] = values['direccion']
            notes.append('No se encontró la dirección en el e-RUT; se usó la del formulario.')
        if erut.get('rut') and _clean_rut(erut['rut']) != clean:
            notes.append('Ojo: el e-RUT adjunto es del RUT %s, distinto del ingresado (%s).' % (erut['rut'], rut))
        if not city:
            notes.append('La comuna "%s" no calza con ninguna de la región; quedó como texto.' % values['comuna'])
        partner.write(address_vals)

        # Persona de contacto
        Partner.create({
            'parent_id': partner.id,
            'type': 'contact',
            'name': values['contacto'],
            'phone': values['telefono'],
            'lang': 'es_CL',
        })

        # e-RUT adjunto al contacto
        if files:
            label, filename, content = files[0]
            partner.message_post(
                body='Documento adjunto a la solicitud de registro B2B.',
                attachments=[('%s - %s' % (label, filename), content)],
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
        return partner, notes

    def _b2b_notify_new_lead(self, lead):
        """Avisa por correo de la solicitud nueva. Si falla, no afecta al cliente."""
        try:
            with request.env.cr.savepoint():
                lead = lead.sudo()
                company = request.website.company_id
                url = '%s/odoo/crm.lead/%s' % (lead.get_base_url(), lead.id)
                partner_line = (Markup('<p>Contacto: %s</p>') % lead.partner_id.display_name
                                if lead.partner_id else Markup(''))
                body = Markup(
                    '<p>Llegó una nueva solicitud de registro B2B.</p>%s%s'
                    '<p><a href="%s">Ver la solicitud en el CRM</a></p>'
                ) % (lead.description or '', partner_line, url)
                request.env['mail.mail'].sudo().create({
                    'subject': lead.name,
                    'email_from': company.email_formatted or company.email or False,
                    'email_to': NEW_LEAD_NOTIFY,
                    'reply_to': lead.email_from,
                    'body_html': body,
                    'model': 'crm.lead',
                    'res_id': lead.id,
                    'auto_delete': False,
                })
        except Exception:
            _logger.exception('Registro B2B: no se pudo enviar el aviso (crm.lead %s)', lead.id)

    def _b2b_find_city(self, env, comuna, state):
        """Comuna (res.city) por nombre, sin tildes; primero dentro de la región."""
        target = _norm(comuna)
        if not target:
            return env['res.city']
        cities = env['res.city'].search([('country_id', '=', env.ref('base.cl').id)])
        matches = cities.filtered(lambda c: _norm(c.name) == target)
        in_region = matches.filtered(lambda c: c.state_id == state)
        return (in_region or matches)[:1]
