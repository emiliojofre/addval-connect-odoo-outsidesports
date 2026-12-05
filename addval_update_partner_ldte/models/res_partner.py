# -*- coding: utf-8 -*-
# Port 19 (Outside Sports): reescrito. Botón "Actualizar Datos SII" en el
# contacto: consulta la ficha del contribuyente en la API de LibreDTE
# (GET /api/dte/contribuyentes/info/{rut}) y actualiza razón social, giro,
# dirección, comuna, correo y teléfono.
import logging

import requests

from odoo import _, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

LIBREDTE_URL = 'https://libredte.cl/api/dte/contribuyentes/info/%s'
PARAM_KEY = 'api_key_web_libredte'


def _pick(data, *keys):
    """Primer valor no vacío entre varias claves posibles de la respuesta."""
    for key in keys:
        value = data.get(key)
        if isinstance(value, str):
            value = value.strip()
        if value not in (None, '', False, 0):
            return value
    return False


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _ldte_rut(self):
        self.ensure_one()
        vat = (self.vat or '').upper().replace('.', '').replace(' ', '')
        if vat.startswith('CL'):
            vat = vat[2:]
        if '-' not in vat and len(vat) > 1:
            vat = '%s-%s' % (vat[:-1], vat[-1])
        return vat

    def _ldte_fetch(self, rut):
        api_key = self.env['ir.config_parameter'].sudo().get_param(PARAM_KEY)
        if not api_key:
            raise UserError(_("Falta la llave de LibreDTE (parámetro del sistema '%s').", PARAM_KEY))
        try:
            response = requests.get(
                LIBREDTE_URL % rut,
                headers={'Authorization': 'Basic %s' % api_key.strip(), 'Accept': 'application/json'},
                timeout=20,
            )
        except requests.RequestException as e:
            raise UserError(_("No se pudo conectar con LibreDTE: %s", e))
        if response.status_code == 404:
            raise UserError(_("LibreDTE no tiene datos del RUT %s.", rut))
        if response.status_code in (401, 403):
            raise UserError(_("LibreDTE rechazó la llave de acceso (error %s).", response.status_code))
        if response.status_code == 429:
            raise UserError(_("Se superó el límite de consultas de LibreDTE; intente en unos minutos."))
        if response.status_code != 200:
            raise UserError(_("LibreDTE respondió con error %(code)s: %(text)s",
                              code=response.status_code, text=response.text[:300]))
        try:
            data = response.json()
        except ValueError:
            raise UserError(_("LibreDTE devolvió una respuesta no válida."))
        if isinstance(data, dict) and isinstance(data.get('contribuyente'), dict):
            data = data['contribuyente']
        if not isinstance(data, dict):
            raise UserError(_("LibreDTE devolvió una respuesta no válida."))
        _logger.info("LibreDTE %s: claves recibidas %s", rut, sorted(data))
        return data

    def _ldte_city(self, data):
        City = self.env['res.city']
        cl = self.env.ref('base.cl')
        code = _pick(data, 'comuna', 'comuna_codigo', 'codigo_comuna')
        if code and str(code).isdigit():
            city = City.search([('code', '=', 'CL%s' % code), ('country_id', '=', cl.id)], limit=1)
            if city:
                return city
        name = _pick(data, 'comuna_glosa', 'comuna_nombre', 'nombre_comuna')
        if not name and code and not str(code).isdigit():
            name = code
        if name:
            return City.search([('name', '=ilike', name), ('country_id', '=', cl.id)], limit=1)
        return City

    def action_update_from_sii(self):
        for partner in self:
            rut = partner._ldte_rut()
            if not rut:
                raise UserError(_("El contacto no tiene RUT."))
            data = partner._ldte_fetch(rut)
            vals = {}
            name = _pick(data, 'razon_social', 'razonSocial', 'nombre')
            if name and partner.is_company:
                vals['name'] = name
            giro = _pick(data, 'giro', 'actividad_economica_glosa')
            if giro:
                vals['l10n_cl_activity_description'] = giro[:80]
            street = _pick(data, 'direccion', 'domicilio')
            if street:
                vals['street'] = street
            city = partner._ldte_city(data)
            if city:
                vals.update({
                    'country_id': city.country_id.id,
                    'city_id': city.id,
                    'city': city.name,
                    'state_id': city.state_id.id,
                    'zip': city.zipcode or partner.zip,
                })
            email = _pick(data, 'email', 'correo', 'email_intercambio')
            if email and not partner.email:
                vals['email'] = email
            phone = _pick(data, 'telefono', 'fono')
            if phone and not partner.phone:
                vals['phone'] = str(phone)
            if not vals:
                raise UserError(_("LibreDTE no devolvió datos para actualizar el RUT %s.", rut))
            changes = [
                k for k, v in vals.items()
                if (partner[k].id if isinstance(partner[k], models.BaseModel) else partner[k]) != v
            ]
            partner.write(vals)
            fields_desc = partner.fields_get(changes)
            partner.message_post(body=_(
                "Datos actualizados desde el SII (LibreDTE): %s",
                ', '.join(fields_desc[f]['string'] for f in changes) or _("sin cambios"),
            ))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': _("Datos del SII actualizados."),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
