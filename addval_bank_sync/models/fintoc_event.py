import datetime
import json
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

MOVEMENT_REMOVED_EVENT = "account.refresh_intent.movements_removed"


class DateTimeEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, datetime.datetime):
            return o.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        if isinstance(o, datetime.date):
            return o.strftime("%Y-%m-%d")
        return json.JSONEncoder.default(self, o)


class FintocEvent(models.Model):
    _name = "fintoc.event"
    _description = "Events from fintoc webhooks"

    ev_id = fields.Char(string="Event ID", required=True)
    ev_type = fields.Char(string="Type", required=True)
    ev_object = fields.Char(string="Object", required=True)
    created_at = fields.Datetime(string="Created At", required=True)
    # Port 19: el valor por defecto de 16 ('pending') no está en la selección.
    mode = fields.Selection(
        selection=[("test", "Test"), ("live", "Producción")],
        required=True,
        default="live",
    )
    data = fields.Char(string="Data", required=True)
    state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("processed", "Processed"),
            ("rejected", "Event Rejected"),
            ("not_found", "Movement Not Found"),
            ("unknown_error", "Unknown Error"),
        ],
        readonly=True,
        default="pending",
    )
    error_message = fields.Char(string="Message", readonly=True)

    def get_movements_removed(self):
        self.ensure_one()
        try:
            data = json.loads(self.data)
        except Exception as e:
            return {"state": "unknown_error", "error_message": f"{type(e)}-{e}"}
        if not isinstance(data, dict):
            return {"state": "unknown_error", "error_message": "FormatError - data is not a dict"}
        account = data.get("account_id")
        if not isinstance(account, str):
            return {"state": "unknown_error", "error_message": "FormatError - account_id not found or not a string"}
        movements = data.get("movements_removed")
        if not isinstance(movements, list) or not all(isinstance(m, str) for m in movements):
            return {"state": "unknown_error", "error_message": "FormatError - movements_removed is not a list of strings"}
        return (account, movements)

    def get_statement_line_data(self, statement_line):
        return {
            "journal_id": statement_line.journal_id.id,
            "date": statement_line.date,
            "amount": statement_line.amount,
            "transaction_type": statement_line.transaction_type,
            "online_transaction_identifier": statement_line.online_transaction_identifier,
            "statement_id": statement_line.statement_id.name,
            "partner_id": statement_line.partner_id.name,
            "partner_name": statement_line.partner_name,
            "account_number": statement_line.account_number,
            "ref": statement_line.ref,
            "payment_ref": statement_line.payment_ref,
            "narration": str(statement_line.narration or ""),
        }

    def remove_statements(self, statements_to_remove):
        try:
            data_to_remove = json.dumps(
                [self.get_statement_line_data(line) for line in statements_to_remove],
                cls=DateTimeEncoder,
            )
            for line in statements_to_remove.sorted(key=lambda x: x.date):
                statements = self.env["account.bank.statement"].search([
                    ("journal_id", "=", statements_to_remove[0].journal_id.id),
                    ("date", ">=", line.date),
                ]).sorted(key=lambda x: x.date)
                for statement in statements:
                    statement_update = {
                        "balance_end_real": statement.balance_end_real - line.amount,
                    }
                    if statement.date > line.statement_id.date:
                        statement_update["balance_start"] = statement.balance_start - line.amount
                    statement.write(statement_update)
                line.unlink()
            return {"state": "processed", "error_message": data_to_remove}
        except Exception as e:
            return {"state": "unknown_error", "error_message": f"{type(e)}-{e}"}

    def handle_movements_removed_event(self):
        connected_journals = self.env["account.journal"].sudo().search(
            [("bank_statements_source", "=", "fintoc_sync")]
        )
        accounts2journals = {
            journal.fintoc_account: journal
            for journal in connected_journals
            if journal.addval_conciliation == "connected"
        }
        events = self.env["fintoc.event"].sudo().search([
            ("state", "in", ("pending", "unknown_error")),
            ("ev_type", "=", MOVEMENT_REMOVED_EVENT),
        ])
        for event in events:
            _logger.info("Processing event %s", event.ev_id)
            data = event.get_movements_removed()
            if isinstance(data, dict):
                event.sudo().write(data)
                continue
            account, movements = data
            journal = accounts2journals.get(account)
            if journal is None:
                event.sudo().write({
                    "state": "rejected",
                    "error_message": "account_id not asociated with any Journal",
                })
                continue
            statements_to_remove = self.env["account.bank.statement.line"].sudo().search([
                ("journal_id", "=", journal.id),
                ("online_transaction_identifier", "in", movements),
            ])
            found = statements_to_remove.mapped("online_transaction_identifier")
            movements_not_found = [m for m in movements if m not in found]
            if movements_not_found:
                event.sudo().write({
                    "state": "not_found",
                    "error_message": f"at least 1 movement not found: {movements_not_found}",
                })
                continue
            try:
                for line in statements_to_remove.filtered("is_reconciled"):
                    _logger.info("Removing Reconciliation: %s", line.id)
                    line.action_undo_reconciliation()
            except Exception as e:
                _logger.error("Error: %s", e)
                event.sudo().write({"state": "unknown_error", "error_message": f"{type(e)} - {e}"})
                continue
            event.sudo().write(self.remove_statements(statements_to_remove))

    @api.model
    def get_event_handlers(self):
        return [self.handle_movements_removed_event]

    @api.model
    def process_bank_events(self):
        for handler in self.get_event_handlers():
            handler()
