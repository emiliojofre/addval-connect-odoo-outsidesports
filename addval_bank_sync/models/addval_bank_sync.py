import logging
import re
from collections import defaultdict
from datetime import timedelta
from typing import Any, Iterable, Optional, Union

from fintoc import Fintoc
from fintoc.errors import AuthenticationError, InvalidRequestError
from fintoc.resources import Account, Link, Movement

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .fintoc_utils import (
    BankMovements,
    fintoc_account_from_key__id__acc_num,
    fintoc_status_from_key,
    transform_currency_amount,
)

_logger = logging.getLogger(__name__)

RUT_REGEX = re.compile(r"[1-9]?[0-9]{7}-[0-9,k,K]")

# Port 19: odoo.tools.defaultdict ya no existe.
FINTOC_CURRENCY_DECIMALS = defaultdict(lambda: 0)
FINTOC_CURRENCY_DECIMALS.update({"CLP": 0, "USD": 2, "EUR": 2, "MXN": 2})


class AddvalBankSync(models.Model):
    _name = "addval.bank.sync"
    _description = "Addval Bank Sync"

    unique_id = fields.Integer(required=True, readonly=True)
    fintoc_connection_state = fields.Selection(
        string="Estado de conexión",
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

    @api.constrains("unique_id")
    def check_only_one(self):
        for rec in self:
            if rec.unique_id != 1:
                raise ValidationError("Only 1 AddvalBankSync record allowed!")

    def _compute_fintoc_status(self):
        fintoc_key = self.get_fintoc_key()
        for record in self:
            record.fintoc_connection_state = fintoc_status_from_key(fintoc_key)

    @api.model
    def get_movement_amount(self, movement):
        currency = movement.currency
        if not currency:
            _logger.error("Currency not found in movement %s - %s", movement.id, movement.description)
        return transform_currency_amount(movement.amount, FINTOC_CURRENCY_DECIMALS[currency])

    @api.model
    def get_fintoc_key(self) -> Union[str, None]:
        return self.env["ir.config_parameter"].sudo().get_param("addval_bank_sync.fintoc_key")

    @api.model
    def get_fintoc_account(self, fintoc_link_id: str, account_number: str):
        fintoc_key = self.get_fintoc_key()
        if not fintoc_key:
            _logger.error("Fintoc Key not set")
            return False
        return fintoc_account_from_key__id__acc_num(fintoc_key, fintoc_link_id, account_number)

    def get_fintoc_transactions(self, fintoc_link_id, fintoc_account, since) -> Optional[BankMovements]:
        self.ensure_one()
        fintoc_key = self.get_fintoc_key()
        if not fintoc_key:
            _logger.error("Fintoc Key not set")
            return None
        if not since:
            _logger.error("Fintoc Since date not set")
            return None
        try:
            fintoc_client = Fintoc(fintoc_key)
            link: Link = fintoc_client.links.get(fintoc_link_id)
            account: Account = link.accounts.get(fintoc_account)
            currency = account.currency
            if not currency:
                _logger.error("Currency not found in account %s - %s", account.number, account.official_name)
            balance: float = transform_currency_amount(
                account.balance.current, FINTOC_CURRENCY_DECIMALS[currency]
            )
            # 1 día extra hacia atrás para evitar problemas de zona horaria.
            fintoc_movements: Iterable[Movement] = account.movements.all(
                since=(since - timedelta(days=1)).strftime("%Y-%m-%d"),
            )
            refresh_date = account.refreshed_at.date() if account.refreshed_at else None
        except AuthenticationError as err:
            _logger.error("Fintoc Authentication Error: %s", err)
        except InvalidRequestError as err:
            _logger.error("Fintoc Invalid Request Error: %s", err)
        except TypeError as err:
            _logger.error("Fintoc TypeError: %s", err)
        except Exception as err:
            _logger.error("Fintoc Unknown Error: %s", err)
        else:
            return BankMovements(balance=balance, refresh_date=refresh_date, movements=fintoc_movements)
        return None

    def get_movement_values(self, *, movement: Movement, company_id: int, journal_id: int, statement_id) -> dict[str, Any]:
        fintoc_partner = movement.sender_account or movement.recipient_account
        fintoc_partner_id = (
            fintoc_partner.holder_id[:-1] + "-" + fintoc_partner.holder_id[-1]
            if fintoc_partner and fintoc_partner.holder_id
            else None
        )
        if not fintoc_partner_id:
            posible_rut = re.search(RUT_REGEX, movement.description or "")
            fintoc_partner_id = posible_rut.group() if posible_rut else None
        partner = (
            self.env["res.partner"].sudo().with_company(company_id).search(
                [("vat", "ilike", fintoc_partner_id)], limit=1
            )
            if fintoc_partner_id
            else self.env["res.partner"]
        )
        currency = movement.currency
        if not currency:
            _logger.error("Currency not found in movement %s - %s", movement.id, movement.description)
        vals = {
            "date": movement.post_date,
            "journal_id": journal_id,
            "amount": transform_currency_amount(movement.amount, FINTOC_CURRENCY_DECIMALS[currency]),
            "transaction_type": movement.type,
            "online_transaction_identifier": movement.id,
            "statement_id": statement_id,
        }
        if partner:
            vals["partner_id"] = partner.id
        if fintoc_partner:
            if fintoc_partner_id and fintoc_partner.holder_name:
                vals["partner_name"] = fintoc_partner.holder_name + " - " + fintoc_partner_id
            elif fintoc_partner.holder_name:
                vals["partner_name"] = fintoc_partner.holder_name
            elif fintoc_partner_id:
                vals["partner_name"] = fintoc_partner_id
            if fintoc_partner.number:
                vals["account_number"] = fintoc_partner.number
        if movement.reference_id:
            vals["ref"] = movement.reference_id
        if movement.description and movement.comment:
            vals["payment_ref"] = movement.comment
            vals["narration"] = movement.description
        elif movement.description or movement.comment:
            vals["payment_ref"] = movement.description or movement.comment
        return vals

    def update_bank_statements(self):
        connected_journals = self.env["account.journal"].sudo().search(
            [("bank_statements_source", "=", "fintoc_sync")]
        )
        if not connected_journals:
            _logger.warning("No connected journals found.")
            return
        for journal in connected_journals:
            if journal.addval_conciliation != "connected":
                _logger.error(
                    "Skipping Journal Name: %s Configuration status: %s",
                    journal.name, journal.addval_conciliation,
                )
                continue
            _logger.info("Updating Journal: %s", journal.name)
            journal.sync_bank_movements()
