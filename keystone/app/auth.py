import hmac
import logging
import uuid

from fastapi import Depends, HTTPException, Request

from app.db import get_connection
from app.config import settings

logger = logging.getLogger("knowledge_finder")

USER_HEADER = "X-Keystone-User"


def require_service(request: Request) -> None:
    """FastAPI dependency: the caller must send the shared service key as a Bearer token.

    Only TeamPulse knows the key; browsers never call this service directly. An empty configured key refuses
    every call, so a missing setting can never open the service.

    Parameters
    ----------
    request : Request
        Incoming request.

    Raises
    ------
    HTTPException
        401 if the key is missing, wrong or not configured.
    """
    authorization = request.headers.get("Authorization", "")
    scheme, _, sent_key = authorization.partition(" ")
    if not settings.service_key:
        logger.error("KEYSTONE_SERVICE_KEY is not set; refusing the call to %s.", request.url.path)
        raise HTTPException(status_code=401, detail="Service authentication failed")
    if scheme != "Bearer" or not hmac.compare_digest(sent_key.encode(), settings.service_key.encode()):
        logger.warning("Rejected a call to %s with a missing or wrong service key.", request.url.path)
        raise HTTPException(status_code=401, detail="Service authentication failed")


def load_user(user_id: str) -> dict | None:
    """Load an active account from the shared identity schema.

    Parameters
    ----------
    user_id : str
        The account's UUID.

    Returns
    -------
    dict or None
        {"id", "display_name", "role", "team_id"}, or None if the account does not exist or is inactive.
    """
    with get_connection() as connection:
        return connection.execute(
            "SELECT user_id::text AS id, display_name, role, team_id FROM identity.users "
            "WHERE user_id = %s AND is_active",
            (user_id,),
        ).fetchone()


def get_current_user(request: Request, _: None = Depends(require_service)) -> dict:
    """FastAPI dependency: the account TeamPulse is calling for, read from the database on every request.

    TeamPulse takes the user id from its own server session; the role is never taken from the caller.

    Parameters
    ----------
    request : Request
        Incoming request, carrying the X-Keystone-User header.
    _ : None
        Result of `require_service`, which runs first.

    Returns
    -------
    dict
        The active account.

    Raises
    ------
    HTTPException
        401 if the header is missing, not a UUID, or names no active account.
    """
    user_header = request.headers.get(USER_HEADER, "")
    try:
        user_id = str(uuid.UUID(user_header))
    except ValueError as error:
        raise HTTPException(status_code=401, detail="Unknown user") from error
    user = load_user(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Unknown user")
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    """FastAPI dependency: the account, which must be a Knowledge admin.

    Parameters
    ----------
    user : dict
        The account TeamPulse is calling for.

    Returns
    -------
    dict
        The Knowledge admin.

    Raises
    ------
    HTTPException
        403 if the account is not a Knowledge admin.
    """
    if user["role"] != "knowledge_admin":
        raise HTTPException(status_code=403, detail="Knowledge admins only")
    return user
