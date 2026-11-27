import functools
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Iterable, Literal, Optional, Union

from fintoc import Fintoc
from fintoc.errors import AuthenticationError, InvalidRequestError
from fintoc.resources import Link, Movement

_logger = logging.getLogger(__name__)


def cache(seconds: int, maxsize: int = 128, typed: bool = False):
    """Caché con expiración (copiado de addval_utils.models.decorators de 16)."""
    def wrapper_cache(func):
        func = functools.lru_cache(maxsize=maxsize, typed=typed)(func)
        func.delta = timedelta(seconds=seconds)
        func.expiration = datetime.now() + func.delta

        @functools.wraps(func)
        def wrapped_func(*args, **kwargs):
            if datetime.now() >= func.expiration:
                func.cache_clear()
                func.expiration = datetime.now() + func.delta
            return func(*args, **kwargs)

        return wrapped_func

    return wrapper_cache


@dataclass
class BankMovements:
    balance: float
    refresh_date: Optional[date]
    movements: Iterable[Movement]


@dataclass
class LinkData:
    active: bool
    status: Literal["login_required", "active", "inactive"]
    last_refresh: Optional[date]


@lru_cache()
def transform_currency_amount(amount: int, decimals: int) -> float:
    return round(amount / (10**decimals), decimals)


@cache(seconds=30)
def fintoc_status_from_key(fintoc_key):
    if not fintoc_key:
        return "offline"
    try:
        fintoc_client = Fintoc(fintoc_key)
        # Port 19: solo la primera página (en 16 era lazy=False, que recorre
        # todas las páginas; con httpx >= 0.28 la paginación de fintoc 2.4.0
        # no termina y el tablero de Contabilidad se quedaba cargando).
        next(iter(fintoc_client.links.all()), None)
    except AuthenticationError:
        _logger.error("Fintoc Authentication Error")
        return "authentication_error"
    except InvalidRequestError as err:
        _logger.error("Fintoc Invalid Request Error: %s", err)
        return "invalid_request_error"
    except Exception as err:
        _logger.error("Fintoc Unknown Error: %s", err)
        return "unknown_error"
    return "connected"


@cache(seconds=30)
def fintoc_link_from_key_and_id(
    fintoc_key: Union[str, None], fintoc_link_id: str
) -> Union[Link, Literal[False]]:
    if not fintoc_key:
        return False
    try:
        fintoc_client = Fintoc(fintoc_key)
        return fintoc_client.links.get(fintoc_link_id)
    except AuthenticationError as err:
        _logger.error("Fintoc Authentication Error: %s", err)
        return False
    except InvalidRequestError as err:
        _logger.error("Fintoc Invalid Request Error: %s", err)
        if "LINK_ID_token_LINK_ACCESS_TOKEN" in str(err):
            _logger.error("Error de formato de Link Token.")
        elif "Invalid access token for link" in str(err):
            _logger.error("Link Token inválido para Llave de Fintoc configurada.")
        else:
            _logger.error("Error desconocido de Fintoc. %s", err)
        return False
    except Exception as err:
        _logger.error("Fintoc Unknown Error: %s", err)
        return False


@cache(seconds=30)
def fintoc_account_from_link_and_acc_num(
    fintoc_link: Union[Link, Literal[False]], account_number: str
) -> Union[str, Literal[False]]:
    if not fintoc_link:
        return False
    try:
        accounts = fintoc_link.accounts.all()
    except Exception as err:
        _logger.error("Fintoc error: %s", err)
        return False
    for account in accounts:
        if account.number == account_number:
            return account.id
    _logger.error("Cuenta - %s - no encontrada en el Link.", account_number)
    return False


@cache(seconds=30)
def fintoc_account_from_key__id__acc_num(
    fintoc_key: Optional[str], fintoc_link_id: str, account_number: str
) -> Union[str, Literal[False]]:
    fintoc_link = fintoc_link_from_key_and_id(fintoc_key, fintoc_link_id)
    return fintoc_account_from_link_and_acc_num(fintoc_link, account_number)
