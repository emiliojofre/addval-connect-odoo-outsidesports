import hmac
import json
import logging
from datetime import datetime
from hashlib import sha256

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

ENCODING = "utf-8"


class FintocWebhookController(http.Controller):
    _removed_movements_url = "/fintoc/movements/removed"
    fintoc_ip = "35.231.182.34"

    def _get_request_data(self):
        headers = request.httprequest.headers
        data = request.httprequest.get_data()
        return headers, data

    def _validate_fintoc_event(self, headers, data, secret):
        origin_ip = headers.get("X-Real-Ip", None)
        if origin_ip != self.fintoc_ip:
            _logger.error("Request from unknown IP: %s", origin_ip)
            return False
        fintoc_signature = headers.get("Fintoc-Signature", None)
        if not fintoc_signature:
            _logger.error("Request headers does not have fintoc signature")
            return False
        timestamp, event_signature = [
            x.split("=")[1] for x in fintoc_signature.split(",")
        ]
        message = f"{timestamp}.{data.decode(ENCODING)}"
        hmac_object = hmac.new(
            secret.encode(ENCODING), msg=message.encode(ENCODING), digestmod=sha256
        )
        if not hmac.compare_digest(hmac_object.hexdigest(), event_signature):
            _logger.error("Invalid signature")
            return False
        return True

    @http.route(
        _removed_movements_url,
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        cors="*",
    )
    def removed_movements(self, **kw):
        headers, data = self._get_request_data()
        movements_removed_secret = (
            request.env["ir.config_parameter"]
            .sudo()
            .get_param("addval_bank_sync.movements_removed_secret")
        )
        if not movements_removed_secret:
            return request.make_response("No webhook configuration", status=401)
        if not self._validate_fintoc_event(headers, data, movements_removed_secret):
            return request.make_response("Unauthorized", status=401)
        dict_data = json.loads(data.decode(ENCODING))
        ev_id = dict_data.get("id", "")
        created_at = dict_data.get("created_at", False)
        if created_at:
            try:
                created_at = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%S.%fZ")
            except ValueError as e:
                _logger.error(e)
                return request.make_response("Invalid date format", status=422)
        existing = request.env["fintoc.event"].sudo().search([("ev_id", "=", ev_id)])
        if existing:
            _logger.info("Event already exists: %s", existing)
            return request.make_response("OK")
        request.env["fintoc.event"].sudo().create(
            {
                "ev_id": ev_id,
                "ev_type": dict_data.get("type", ""),
                "ev_object": dict_data.get("object", ""),
                "created_at": created_at,
                "mode": dict_data.get("mode", "") or "live",
                "data": json.dumps(dict_data.get("data", {})),
            }
        )
        return request.make_response("OK")
