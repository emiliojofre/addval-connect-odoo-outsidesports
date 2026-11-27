import logging
import time
import timeit
from datetime import date
from functools import lru_cache, reduce
from itertools import groupby

from odoo import SUPERUSER_ID, _, api, fields, models, tools

_logger = logging.getLogger(__name__)


def _not_lazy_groupby(items, key):
    for _key, _items in groupby(items, key):
        yield _key, list(_items)


class AccountJournal(models.Model):
    # El nombre de la clase debe ser AccountJournal: el método privado
    # __get_bank_statements_available_sources de account se sobrescribe por
    # name mangling (_AccountJournal__get_bank_statements_available_sources).
    _inherit = "account.journal"

    initial_balance = fields.Float(string="Saldo Inicial", default=0)
    link_token = fields.Char(string="Link Token")
    fintoc_connection = fields.Many2one(
        comodel_name="addval.bank.sync",
        readonly=True,
        compute="_get_fintoc_connection",
        store=True,
    )
    fintoc_connection_state = fields.Selection(
        related="fintoc_connection.fintoc_connection_state", readonly=True
    )
    fintoc_account = fields.Char(
        string="Fintoc Account",
        compute="_compute_fintoc_account",
        readonly=True,
        store=True,
    )
    last_sync_date = fields.Date(
        string="Fecha de última sincronización",
        compute="_compute_last_sync_date",
        readonly=False,
        store=True,
    )
    addval_conciliation = fields.Selection(
        string="Estado de configuración",
        selection=[
            ("offline", "Desconectado"),
            ("fintoc_connection_error", "Error de Conexion con Fintoc"),
            ("link_token_missing", "Ingresar Link Token"),
            ("fintoc_account_missing", "Revisar que Link Token y Número de cuenta sean correctos"),
            ("connected", "Listo para sincronizar"),
        ],
        readonly=True,
        compute="_compute_addval_conciliation",
    )

    @api.depends("bank_statements_source")
    def _get_fintoc_connection(self):
        addval_bank_sync = self.env["addval.bank.sync"].search([], limit=1)
        for record in self:
            if addval_bank_sync and record.bank_statements_source == "fintoc_sync":
                record.fintoc_connection = addval_bank_sync
            else:
                record.fintoc_connection = False

    @api.depends("fintoc_connection_state", "link_token", "fintoc_account", "bank_statements_source")
    def _compute_addval_conciliation(self):
        for record in self:
            if record.bank_statements_source != "fintoc_sync":
                record.addval_conciliation = "offline"
            elif not record.link_token:
                record.addval_conciliation = "link_token_missing"
            elif not record.fintoc_account:
                record.addval_conciliation = "fintoc_account_missing"
            elif record.fintoc_connection_state == "connected":
                record.addval_conciliation = "connected"
            else:
                record.addval_conciliation = "fintoc_connection_error"

    def __get_bank_statements_available_sources(self):
        rslt = super().__get_bank_statements_available_sources()
        rslt.append(("fintoc_sync", _("Sincronización automática de extractos bancarios")))
        return rslt

    @api.depends("link_token", "bank_acc_number", "fintoc_connection")
    def _compute_fintoc_account(self):
        for record in self:
            record.fintoc_account = record.fintoc_connection.get_fintoc_account(
                record.link_token, record.bank_acc_number
            ) if record.fintoc_connection else False

    @api.depends("fintoc_connection_state", "link_token", "fintoc_account")
    def _compute_last_sync_date(self):
        for record in self:
            if not record.last_sync_date:
                if (
                    record.fintoc_connection_state == "connected"
                    and record.link_token
                    and record.fintoc_account
                ):
                    record.last_sync_date = date.today()
                else:
                    record.last_sync_date = False

    def sync_bank_movements(self):
        self.ensure_one()
        start_time = time.time()
        total_lines_to_reconcile = self.env["account.bank.statement.line"]
        if not self.fintoc_connection:
            return None
        bank_movements = self.fintoc_connection.get_fintoc_transactions(
            self.link_token, self.fintoc_account, self.last_sync_date
        )
        if bank_movements is None:
            _logger.info("Movements: %s", None)
            return None
        current_balance = bank_movements.balance

        def _get_current_balance(group_movements):
            nonlocal current_balance
            final_balance = current_balance
            current_balance = reduce(
                lambda x, y: x - self.fintoc_connection.get_movement_amount(y),
                group_movements,
                final_balance,
            )
            return final_balance

        grouped_movements = [
            {
                "statement_name": key,
                "balance": _get_current_balance(group),
                "movements": group,
            }
            for (key, group) in _not_lazy_groupby(
                bank_movements.movements,
                key=lambda movement: self.get_bank_statement_name(
                    movement.post_date.month, movement.post_date.year
                ),
            )
        ]
        for group in reversed(grouped_movements):
            statement_name = group["statement_name"]
            balance = group["balance"]
            movements = group["movements"]
            statement = (
                self.env["account.bank.statement"].sudo().with_company(self.company_id.id).search(
                    [("journal_id", "=", self.id), ("name", "=", statement_name)], limit=1
                )
            )
            if not statement:
                statement = self.env["account.bank.statement"].create({
                    "reference": "Addval Bank Sync",
                    "journal_id": self.id,
                    "name": statement_name,
                    "balance_end_real": balance,
                })
            elif statement.balance_end_real != balance:
                statement.write({"balance_end_real": balance})
            online_transaction_identifiers = statement.line_ids.mapped("online_transaction_identifier")
            st_line_vals_list = [
                self.fintoc_connection.get_movement_values(
                    movement=movement,
                    company_id=self.company_id.id,
                    journal_id=self.id,
                    statement_id=statement.id,
                )
                for movement in reversed(movements)
                if movement.id not in online_transaction_identifiers
            ]
            _logger.info("st_line_vals_list count: %s", len(st_line_vals_list))
            lines_to_reconcile = self.env["account.bank.statement.line"]
            step = 50
            for i in range(0, len(st_line_vals_list), step):
                begin = timeit.default_timer()
                vals = st_line_vals_list[i: i + step]
                lines_to_reconcile = (
                    self.with_user(SUPERUSER_ID)
                    .env["account.bank.statement.line"]
                    .with_context(skip_statement_line_cron_trigger=True)
                    .create(vals)
                )
                statement.line_ids += lines_to_reconcile
                _logger.info(
                    "lines_to_reconcile progress: %s/%s - time: %s",
                    min(i + step, len(st_line_vals_list)),
                    len(st_line_vals_list),
                    timeit.default_timer() - begin,
                )
            total_lines_to_reconcile += lines_to_reconcile
        if bank_movements.refresh_date:
            self.sudo().write({"last_sync_date": bank_movements.refresh_date})
        # Si algo falla en la conciliación automática no se pierde lo importado.
        self.env.cr.commit()
        if total_lines_to_reconcile and hasattr(
            total_lines_to_reconcile, "_cron_try_auto_reconcile_statement_lines"
        ):
            cron_limit_time = tools.config["limit_time_real_cron"]  # -1 por defecto
            limit_time = (cron_limit_time if cron_limit_time > 0 else 180) - (time.time() - start_time)
            if limit_time > 0:
                total_lines_to_reconcile._cron_try_auto_reconcile_statement_lines(limit_time=limit_time)

    @lru_cache(maxsize=50)
    def get_bank_statement_name(self, month, year):
        self.ensure_one()
        return f"{self.code}/{year}/{month:0>2}"
