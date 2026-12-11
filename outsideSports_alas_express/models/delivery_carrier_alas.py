# -*- coding: utf-8 -*-
import json
import logging
import requests
import base64

from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

ALAS_API_BASE_URL = 'https://ws.alasxpress.com/api'

# Mapeo de estados Alas Express → estado legible
ALAS_STATUS_MAP = {
    'Planificación': 'draft',
    'Recepción Física': 'in_transit',
    'Entrega Agendada': 'in_transit',
    'Entrega Reagendada': 'in_transit',
    'Rechazado Agendamiento': 'canceled',
    'Entrega Ruteada': 'in_transit',
    'En Ruta': 'in_transit',
    'Entregado': 'delivered',
    'Rechazado Terreno': 'canceled',
    'No Entregable': 'canceled',
}


class ProviderAlasExpress(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(
        selection_add=[('alas_express', 'Alas Express')],
        ondelete={'alas_express': 'set default'},
    )

    # ── Configuración de la API ─────────────────────────────────────────────
    alas_api_key = fields.Char(
        string='API Key (x-alas-ce0-api-key)',
        help='API Key proporcionada por Alas Express para autenticación.',
    )
    alas_partner = fields.Char(
        string='Partner',
        help='Nombre del Partner configurado en Alas Express para este cliente B2B.',
    )
    alas_sender_code = fields.Char(
        string='RUT Empresa (Sender Code)',
        help='RUT del cliente B2B que envía las órdenes de entrega (ej: 12345678-5).',
    )
    alas_sender_location = fields.Char(
        string='Bodega (Sender Location)',
        help='Código de bodega del cliente B2B (opcional, ej: 0cf67dbf).',
    )
    alas_dispatch_labels = fields.Boolean(
        string='Enviar etiquetas por correo',
        default=True,
        help='Si está activo, Alas enviará las etiquetas por correo al cliente B2B.',
    )
    alas_labels_sync = fields.Boolean(
        string='Recibir etiquetas en creación (Base64)',
        default=True,
        help='Si está activo, las etiquetas se retornan en Base64 al crear la orden.',
    )
    alas_ampm_service = fields.Boolean(
        string='Servicio AM/PM',
        default=False,
        help='Activa el servicio de entrega con franja horaria AM/PM.',
    )
    alas_big_ticket = fields.Boolean(
        string='Big Ticket',
        default=False,
        help='Activa cuando el envío es de tamaño superior al normado.',
    )
    alas_add_insurance = fields.Boolean(
        string='Agregar seguro adicional',
        default=False,
    )
    alas_lob_type = fields.Integer(
        string='Tipo de Negocio (LOB)',
        default=1,
        help='Tipo de línea de negocio para Alas Express.',
    )

    # ── Tarifas por región (la API de Alas no entrega cotización) ────────────
    alas_region_rate_ids = fields.One2many(
        'alas.express.region.rate',
        'carrier_id',
        string='Tarifas por Región',
        help='Precio de envío a cobrar según la región de destino del cliente. '
             'La API de Alas Express no permite cotizar; estas tarifas se definen en Odoo.',
    )
    alas_default_price = fields.Float(
        string='Precio por defecto',
        default=0.0,
        digits='Product Price',
        help='Precio usado cuando el destinatario no tiene región o no hay '
             'tarifa configurada para su región.',
    )
    alas_require_region_rate = fields.Boolean(
        string='Exigir tarifa por región',
        default=True,
        help='Si está activo, el checkout falla cuando no hay tarifa para la '
             'región de destino (en lugar de usar el precio por defecto).',
    )

    # ── Helpers internos ────────────────────────────────────────────────────

    def _alas_get_headers(self):
        """Retorna los headers de autenticación para la API."""
        self.ensure_one()
        if not self.alas_api_key:
            raise UserError(_(
                'No se ha configurado la API Key de Alas Express en el método de envío "%s".'
            ) % self.name)
        return {
            'Content-Type': 'application/json',
            'x-alas-ce0-api-key': self.alas_api_key,
        }

    def _alas_call(self, method, endpoint, payload=None):
        """
        Realiza una llamada a la API de Alas Express.
        Retorna el dict de respuesta o lanza UserError ante error HTTP.
        """
        url = f'{ALAS_API_BASE_URL}{endpoint}'
        headers = self._alas_get_headers()
        try:
            resp = requests.request(
                method,
                url,
                headers=headers,
                json=payload,
                timeout=30,
            )
            _logger.debug('Alas Express [%s %s] → %s: %s', method, endpoint, resp.status_code, resp.text)
        except requests.exceptions.Timeout:
            raise UserError(_('Tiempo de espera agotado al conectar con Alas Express.'))
        except requests.exceptions.ConnectionError as e:
            raise UserError(_('Error de conexión con Alas Express: %s') % str(e))

        if resp.status_code in (200, 201):
            try:
                return resp.json()
            except ValueError:
                return {}

        # Manejo de errores conocidos de la API. El body de error NO siempre
        # es un dict: Alas a veces responde texto plano, HTML o un string/lista
        # JSON sueltos (ej. en /delivery-orders/reject) — no asumir la forma
        # de la respuesta, o un .get() sobre un str revienta con AttributeError
        # y el usuario ve un traceback críptico en vez de un error claro.
        try:
            error_body = resp.json()
        except ValueError:
            error_body = None

        if isinstance(error_body, dict):
            msg = error_body.get('message') or error_body.get('errors') or resp.text or _('(sin mensaje)')
        else:
            msg = resp.text or (str(error_body) if error_body is not None else _('(sin mensaje)'))

        # Log del body crudo COMPLETO (más allá de "msg") para poder ver el
        # error real de Alas la próxima vez que ocurra, sin importar la forma
        # que tenga la respuesta.
        _logger.error(
            'Alas Express ERROR %s %s → HTTP %s. Body crudo: %s',
            method, endpoint, resp.status_code, resp.text,
        )
        _logger.error('Alas Express ERROR payload enviado: %s', json.dumps(payload, ensure_ascii=False) if payload else 'N/A')

        raise UserError(_(
            'Error %s de Alas Express en %s:\n%s\n\nPayload enviado:\n%s'
        ) % (resp.status_code, endpoint, msg, json.dumps(payload, indent=2, ensure_ascii=False) if payload else 'N/A'))
    # ── Construcción del payload ─────────────────────────────────────────────

    def _alas_build_delivery_order_payload(self, picking):
        """
        Construye el payload para crear una Delivery Order en Alas Express
        a partir de un stock.picking de Odoo.
        """
        self.ensure_one()
        partner = picking.partner_id
        if not partner:
            raise UserError(_('El albarán "%s" no tiene un destinatario configurado.') % picking.name)

        # Validaciones mínimas
        if not partner.street:
            raise UserError(_('El destinatario "%s" no tiene calle configurada.') % partner.name)
        if not partner.city:
            raise UserError(_('El destinatario "%s" no tiene ciudad/comuna configurada.') % partner.name)

        # Teléfono móvil: limpiar y validar 9 dígitos
        mobile = (getattr(partner, 'mobile', False) or partner.phone or '').replace(' ', '').replace('+56', '').replace('-', '')
        if not mobile:
            raise UserError(_('El destinatario "%s" no tiene teléfono configurado.') % partner.name)
        # Tomar solo los últimos 9 dígitos
        mobile = mobile[-9:]
        if len(mobile) != 9:
            raise UserError(_(
                'El teléfono del destinatario "%s" debe tener 9 dígitos (sin código de país): %s'
            ) % (partner.name, mobile))

        # Separar nombre y apellido
        name_parts = (partner.name or '').strip().split(' ', 1)
        first_name = name_parts[0][:50]
        last_name = (name_parts[1] if len(name_parts) > 1 else first_name)[:50]

        # Separar calle y número
        street_parts = (partner.street or '').strip().rsplit(' ', 1)
        if len(street_parts) == 2 and street_parts[1].isdigit():
            street = street_parts[0][:150]
            number = street_parts[1][:50]
        else:
            street = (partner.street or '')[:150]
            number = (partner.street2 or 'S/N')[:50]

        # Códigos de paquetes: uno por unidad de movimiento o por nombre de picking
        products_codes = self._alas_get_package_codes(picking)

        # El identificador externo debe ser el número de la orden de venta
        # (picking.origin, ej. "SO39305"), NO el correlativo interno de la
        # operación de bodega (picking.name, ej. "WH/OUT/18154") — este último
        # generaba un tracking paralelo/desincronizado con lo que ve el
        # cliente. Fallback a picking.name solo para el caso borde de un
        # picking sin orden de venta asociada (ej. transferencia interna
        # convertida a entrega manual), donde origin viene vacío.
        delivery_order_code = picking.origin or picking.name

        payload = {
            'partner': self.alas_partner or '',
            'deliveryOrderCode': delivery_order_code,
            'senderCode': self.alas_sender_code or '',
            'receiverFirstName': first_name,
            'receiverLastName': last_name,
            'receiverMobilePhone': mobile,
            'destinationCity': partner.city or '',
            'destinationStreet': street,
            'destinationNumber': number,
            'productsCodes': products_codes,
            'dispatchLabels': self.alas_dispatch_labels,
            'deliveryLabelsSync': self.alas_labels_sync,
            'lobType': self.alas_lob_type or 1,
            'bigTicket': self.alas_big_ticket,
            'addInsurance': self.alas_add_insurance,
            'destinationReference': (partner.street2 or '')[:1000],
        }

        # Opcionales
        if self.alas_sender_location:
            payload['senderLocation'] = self.alas_sender_location
        if partner.email:
            payload['receiverEmail'] = partner.email
        if partner.vat:
            payload['receiverCode'] = partner.vat
        if self.alas_ampm_service:
            payload['ampmService'] = True

        return payload

    def _alas_get_package_codes(self, picking):
        """
        Retorna los nombres de los paquetes asignados al picking.
        Lanza error si no hay paquetes o si hay más de 3.
        """
        # Port 19: el albarán ya no tiene package_ids (stock.quant.package pasó a
        # stock.package); los paquetes salen de las líneas de movimiento.
        packages = picking._get_packages_for_print()
        if not packages:
            raise UserError(_(
                'El albarán "%s" no tiene paquetes asignados.\n'
                'Debe asignar los paquetes en la pestaña "Operaciones detalladas" '
                'antes de enviar a Alas Express.'
            ) % picking.name)
        if len(packages) > 3:
            raise UserError(_(
                'El albarán "%s" tiene %d paquetes asignados. '
                'Alas Express acepta un máximo de 3 paquetes por orden.\n'
                'Divida el envío en múltiples albaranes.'
            ) % (picking.name, len(packages)))
        return [pkg.name for pkg in packages]

    # ── Métodos públicos de la API ───────────────────────────────────────────

    def alas_create_delivery_order(self, picking):
        """
        Crea la Delivery Order en Alas Express para el picking dado.
        Guarda el ID retornado y la etiqueta en el picking.
        """
        self.ensure_one()
        payload = self._alas_build_delivery_order_payload(picking)
        _logger.info('Alas Express - Creando orden para picking %s: %s', picking.name, payload)

        result = self._alas_call('POST', '/delivery-orders', payload)

        _logger.info('Alas Express - Respuesta creación orden: %s', result)

        alas_id = result.get('deliveryOrderId') or ''
        labels_url = result.get('labelsUrl') or ''
        label_b64 = result.get('deliveryLabelsBase64') or ''
        package_codes = str(result.get('deliveryOrderPackageCodes') or '')

        picking.write({
            'alas_delivery_order_id': alas_id,
            'alas_labels_url': labels_url,
            'alas_package_codes': package_codes,
            'alas_status': 'Planificación',
        })
        picking.env.cr.commit()

        # Guardar etiqueta si viene en la respuesta
        if label_b64:
            self._alas_save_label_attachment(picking, label_b64)

        # Enviar correo de despacho al cliente
        if picking.partner_id and picking.partner_id.email:
            self._alas_send_dispatch_email(picking)

        return result

    def _alas_send_dispatch_email(self, picking):
        """Envía correo de notificación de despacho al cliente."""
        partner = picking.partner_id
        origin = picking.origin or picking.name
        body = (
            f'Estimado/a {partner.name},<br/><br/>'
            f'Su orden <strong>{origin}</strong> ha sido despachada. '
            f'Puede consultar su estado de entrega en el siguiente link con el número de tu orden:<br/><br/>'
            f'<a href="https://www.alasxpress.com/">https://www.alasxpress.com/</a><br/><br/>'
            f'Atentamente,<br/>'
            f'<strong>Despacho Outside Sports</strong>'
        )
        mail_values = {
            'subject': f'Tu pedido {origin} ha sido despachado - Outside Sports',
            'body_html': body,
            'email_to': partner.email,
            'email_from': self.env.company.email or 'despacho@outsidesports.cl',
            'auto_delete': True,
        }
        mail = self.env['mail.mail'].create(mail_values)
        mail.send()
        _logger.info('Alas Express: correo de despacho enviado a %s para picking %s', partner.email, picking.name)

    def alas_get_status(self, picking):
        """
        Consulta el estado de la Delivery Order en Alas Express.
        Actualiza el campo alas_status del picking.
        """
        self.ensure_one()
        if not picking.alas_delivery_order_id:
            raise UserError(_('El albarán "%s" no tiene un ID de Alas Express asignado.') % picking.name)

        # Consulta por GET usando el ID de Alas
        result = self._alas_call('GET', f'/delivery-orders/{picking.alas_delivery_order_id}')

        status = result.get('status', '')
        delivery_expected_raw = result.get('deliveryExpected', '')

        # Convertir fecha ISO 8601 (2026-06-11T13:00:00) al formato Odoo (2026-06-11 13:00:00)
        delivery_expected = False
        if delivery_expected_raw:
            try:
                delivery_expected = delivery_expected_raw.replace('T', ' ')[:19]
            except Exception:
                delivery_expected = False

        picking.write({
            'alas_status': status,
            'alas_delivery_expected': delivery_expected or False,
        })

        return result

    def alas_get_label(self, picking):
        """
        Obtiene/regenera la etiqueta de Alas Express para el picking.
        Devuelve el PDF en Base64.
        """
        self.ensure_one()
        if not picking.alas_delivery_order_id:
            raise UserError(_('El albarán "%s" no tiene un ID de Alas Express asignado.') % picking.name)

        payload = {
            'partner': self.alas_partner or '',
            'senderCode': self.alas_sender_code or '',
            # Mismo identificador usado al crear la orden (ver nota en
            # _alas_build_delivery_order_payload) — debe coincidir con lo
            # que Alas tiene registrado para esta orden.
            'deliveryOrderCode': picking.origin or picking.name,
        }
        result = self._alas_call('POST', '/delivery-orders/label', payload)
        label_b64 = result.get('deliveryLabelsBase64', '')
        if label_b64:
            self._alas_save_label_attachment(picking, label_b64)
        return result

    def alas_get_label_zpl(self, picking):
        """Obtiene etiqueta en formato ZPL."""
        self.ensure_one()
        if not picking.alas_delivery_order_id:
            raise UserError(_('El albarán "%s" no tiene un ID de Alas Express asignado.') % picking.name)

        payload = {
            'partner': self.alas_partner or '',
            'senderCode': self.alas_sender_code or '',
            # Mismo identificador usado al crear la orden (ver nota en
            # _alas_build_delivery_order_payload).
            'deliveryOrderCode': picking.origin or picking.name,
        }
        result = self._alas_call('POST', '/delivery-orders/label-zpl', payload)
        label_b64 = result.get('deliveryLabelsBase64', '')
        if label_b64:
            self._alas_save_label_attachment(picking, label_b64, suffix='_zpl')
        return result

    def alas_reject_order(self, picking):
        """
        Rechaza una Delivery Order en Alas Express.
        Solo válido antes de ciertos estados.
        """
        self.ensure_one()
        if not picking.alas_delivery_order_id:
            raise UserError(_('El albarán "%s" no tiene un ID de Alas Express asignado.') % picking.name)

        payload = {
            'partner': self.alas_partner or '',
            'senderCode': self.alas_sender_code or '',
            # Mismo identificador usado al crear la orden (ver nota en
            # _alas_build_delivery_order_payload).
            'deliveryOrderCode': picking.origin or picking.name,
        }
        result = self._alas_call('POST', '/delivery-orders/reject', payload)
        picking.write({'alas_status': result.get('status', 'Rechazada B2B')})
        return result

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _alas_save_label_attachment(self, picking, label_b64, suffix=''):
        """Guarda el PDF de etiqueta como adjunto del picking."""
        try:
            pdf_data = base64.b64decode(label_b64)
        except Exception:
            _logger.warning('Alas Express: no se pudo decodificar el Base64 de la etiqueta.')
            return

        filename = f'alas_label_{picking.name}{suffix}.pdf'
        # Eliminar adjunto anterior con mismo nombre
        existing = self.env['ir.attachment'].search([
            ('res_model', '=', 'stock.picking'),
            ('res_id', '=', picking.id),
            ('name', '=', filename),
        ])
        existing.unlink()

        self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': label_b64,
            'res_model': 'stock.picking',
            'res_id': picking.id,
            'mimetype': 'application/pdf',
        })
        _logger.info('Alas Express: etiqueta guardada como adjunto "%s" en picking %s.', filename, picking.name)

    # ── Tarifas por región ───────────────────────────────────────────────────

    def action_alas_load_chile_regions(self):
        """
        Carga todas las regiones de Chile en la tabla de tarifas del carrier,
        sin sobrescribir precios ya configurados.
        """
        self.ensure_one()
        chile = self.env.ref('base.cl', raise_if_not_found=False)
        if not chile:
            raise UserError(_('No se encontró el país Chile (base.cl) en el sistema.'))

        states = self.env['res.country.state'].search([('country_id', '=', chile.id)], order='code, name')
        if not states:
            raise UserError(_('No hay regiones/estados cargados para Chile.'))

        existing_state_ids = set(self.alas_region_rate_ids.mapped('state_id').ids)
        to_create = []
        for state in states:
            if state.id in existing_state_ids:
                continue
            to_create.append({
                'carrier_id': self.id,
                'state_id': state.id,
                'price': self.alas_default_price or 0.0,
            })
        if to_create:
            self.env['alas.express.region.rate'].create(to_create)

        if to_create:
            message = _(
                'Se agregaron %s regiones. Complete el precio de envío de cada una.'
            ) % len(to_create)
            notif_type = 'success'
        else:
            message = _('Todas las regiones de Chile ya estaban cargadas.')
            notif_type = 'info'

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Tarifas Alas Express'),
                'message': message,
                'type': notif_type,
                'sticky': False,
            },
        }

    def _alas_get_shipping_partner(self, order=None, partner=None):
        """Obtiene el partner de destino para cotizar el envío."""
        if partner:
            return partner
        if order:
            return order.partner_shipping_id or order.partner_id
        return self.env['res.partner']

    def _alas_get_price_for_partner(self, partner):
        """
        Resuelve el precio de envío según la región del destinatario.

        Retorna:
            float: precio encontrado
            False: no hay tarifa y se exige configuración por región
        """
        self.ensure_one()
        state = partner.state_id if partner else False
        if state:
            rate = self.alas_region_rate_ids.filtered(lambda r: r.state_id == state)[:1]
            if rate:
                return rate.price

        if self.alas_require_region_rate:
            return False
        return self.alas_default_price or 0.0

    # ── Métodos heredados delivery.carrier ───────────────────────────────────

    def alas_express_rate_shipment(self, order):
        """
        Cotiza el envío según la tarifa configurada por región en el método
        de envío. La API de Alas Express no entrega precios de cotización.
        """
        self.ensure_one()
        partner = self._alas_get_shipping_partner(order=order)
        if not partner:
            return {
                'success': False,
                'price': 0.0,
                'error_message': _('No hay destinatario para cotizar el envío Alas Express.'),
                'warning_message': False,
            }

        if not partner.state_id and self.alas_require_region_rate:
            return {
                'success': False,
                'price': 0.0,
                'error_message': _(
                    'El destinatario "%s" no tiene región configurada. '
                    'Indique la región para calcular el costo de envío Alas Express.'
                ) % partner.display_name,
                'warning_message': False,
            }

        price = self._alas_get_price_for_partner(partner)
        if price is False:
            region_name = partner.state_id.display_name if partner.state_id else _('sin región')
            return {
                'success': False,
                'price': 0.0,
                'error_message': _(
                    'No hay tarifa Alas Express configurada para la región "%s". '
                    'Configure el precio en el método de envío (pestaña Alas Express).'
                ) % region_name,
                'warning_message': False,
            }

        return {
            'success': True,
            'price': float(price),
            'error_message': False,
            'warning_message': False,
        }

    def alas_express_send_shipping(self, pickings):
        """
        Método estándar de Odoo para enviar un envío.
        Crea la Delivery Order en Alas Express y retorna el tracking.
        """
        result = []
        for picking in pickings:
            try:
                # Si el albarán ya tiene orden en Alas (se envió antes con el
                # botón "Enviar a Alas Express", o una validación anterior
                # alcanzó a crearla y hacer commit), NO crear otra: Alas la
                # rechaza con "Duplicate DeliveryOrderRequest ... external-id"
                # porque el código externo es el número de venta, y la
                # validación del albarán queda bloqueada.
                if picking.alas_delivery_order_id:
                    _logger.info(
                        'Alas Express - %s ya tiene orden %s: se valida sin crear otra.',
                        picking.name, picking.alas_delivery_order_id,
                    )
                    tracking_number = picking.alas_delivery_order_id
                else:
                    response = self.alas_create_delivery_order(picking)
                    tracking_number = response.get('deliveryOrderId', '')
                partner = picking.partner_id
                price = self._alas_get_price_for_partner(partner)
                if price is False:
                    price = self.alas_default_price or 0.0
                result.append({
                    'exact_price': float(price or 0.0),
                    'tracking_number': tracking_number,
                })
            except UserError as e:
                raise
            except Exception as e:
                _logger.exception('Alas Express: error inesperado al crear orden para %s', picking.name)
                raise UserError(_('Error inesperado al enviar a Alas Express: %s') % str(e))
        return result

    def alas_express_get_tracking_link(self, picking):
        """URL de tracking para el cliente final."""
        if picking.carrier_tracking_ref:
            return f'https://www.alasxpress.com/?tracking={picking.carrier_tracking_ref}'
        return False

    def alas_express_cancel_shipment(self, pickings):
        """Cancela/rechaza la orden en Alas Express."""
        for picking in pickings:
            try:
                self.alas_reject_order(picking)
            except UserError as e:
                _logger.warning('Alas Express - No se pudo rechazar %s: %s', picking.name, e)

    def alas_express_get_default_custom_package_code(self):
        return False
