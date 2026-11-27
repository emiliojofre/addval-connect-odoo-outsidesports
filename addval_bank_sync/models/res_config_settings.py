from odoo import api, fields, models

from .fintoc_utils import fintoc_status_from_key


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    fintoc_key = fields.Char(
        string="Fintoc Key",
        help="Ingresar la llave de Fintoc",
        config_parameter="addval_bank_sync.fintoc_key",
    )
    movements_removed_secret = fields.Char(
        string="Movements Removed Webhook Secret",
        help="Ingresar el secreto de la webhook de Fintoc para Movimientos Eliminados",
        config_parameter="addval_bank_sync.movements_removed_secret",
    )
    fintoc_connection_state = fields.Selection(
        selection=[
            ("offline", "Offline"),
            ("connected", "Connected"),
            ("authentication_error", "Authentication Error"),
            ("invalid_request_error", "Invalid Request Error"),
            ("unknown_error", "Unknown Error"),
        ],
        readonly=True,
        compute="_compute_fintoc_status",
    )

    @api.depends("fintoc_key")
    def _compute_fintoc_status(self):
        for record in self:
            record.fintoc_connection_state = fintoc_status_from_key(record.fintoc_key)
