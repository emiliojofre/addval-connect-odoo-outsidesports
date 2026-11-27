# Upgrade 16 -> 19 (Outside Sports): el servicio de upgrade de Odoo no conoce
# el origen de extractos "fintoc_sync" (lo añade este módulo) y puede haberlo
# reemplazado. Se repone en los diarios bancarios que tienen link token de
# Fintoc (en producción: Libro Banco Chile CLP) y se recalculan los campos.
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    fixed = []
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'account_journal' AND column_name = 'link_token'
    """)
    if not cr.fetchone():
        _logger.warning("upgrade19 addval_bank_sync: sin columna link_token")
        return
    cr.execute("""
        UPDATE account_journal SET bank_statements_source = 'fintoc_sync'
         WHERE type = 'bank' AND link_token IS NOT NULL AND link_token != ''
           AND bank_statements_source IS DISTINCT FROM 'fintoc_sync'
     RETURNING id
    """)
    fixed = [r[0] for r in cr.fetchall()]
    env = api.Environment(cr, SUPERUSER_ID, {})
    journals = env["account.journal"].search([("bank_statements_source", "=", "fintoc_sync")])
    journals._get_fintoc_connection()
    _logger.info(
        "upgrade19 addval_bank_sync: origen fintoc_sync repuesto en %s; diarios Fintoc %s",
        fixed, journals.ids,
    )
