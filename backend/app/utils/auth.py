from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from jose.exceptions import ExpiredSignatureError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.database import DbSession, SessionLocal
from app.models import ApiKey, Developer
from app.repositories.api_key_repository import ApiKeyRepository
from app.repositories.developer_repository import DeveloperRepository
from app.schemas.auth import SDKAuthContext
from app.utils.auth_diagnostics import AuthOutcome, AuthReason, SDKAuthenticationError, log_auth_decision
from app.utils.connect_token import decode_connect_token
from app.utils.security import hash_api_key

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)
developer_repository = DeveloperRepository(Developer)
api_key_repository = ApiKeyRepository(ApiKey)


def validate_api_key(db: DbSession, key: str | None) -> ApiKey:
    """Validate the raw API key against stored hashes. Raises 401 if invalid."""
    if not key or not (api_key := api_key_repository.get_by_hash(db, hash_api_key(key))):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    return api_key


def _find_developer(developer_id: UUID) -> Developer | None:
    with SessionLocal() as db:
        return developer_repository.get(db, developer_id)


async def get_current_developer(
    token: Annotated[str | None, Depends(oauth2_scheme)],
) -> Developer:
    """Get current authenticated developer from JWT token.

    SDK-scoped tokens are rejected - they can only access /sdk/ endpoints.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if not token:
        raise credentials_exception

    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])

        # Reject SDK-scoped tokens - they can ONLY access /sdk/ endpoints
        if payload.get("scope") == "sdk":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="SDK tokens cannot access this endpoint",
                headers={"WWW-Authenticate": "Bearer"},
            )

        developer_id: str = payload.get("sub")
        if developer_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    developer = await run_in_threadpool(_find_developer, UUID(developer_id))
    if not developer:
        raise credentials_exception

    return developer


async def get_current_developer_optional(
    token: Annotated[str | None, Depends(oauth2_scheme)] = None,
) -> Developer | None:
    return await run_in_threadpool(_find_optional_developer, token)


def _find_optional_developer(token: str | None) -> Developer | None:
    with SessionLocal() as db:
        return find_current_developer_optional(db, token)


def find_current_developer_optional(db: Session, token: str | None) -> Developer | None:
    """Get current authenticated developer from JWT token, or None if not authenticated.

    SDK-scoped tokens return None - they are not developer tokens.
    """
    if not token:
        return None

    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])

        # SDK tokens are not developer tokens - return None to allow fallback to API key
        if payload.get("scope") == "sdk":
            return None

        developer_id: str = payload.get("sub")
        if developer_id is None:
            return None

        # Validate that developer_id is a valid UUID
        try:
            developer_uuid = UUID(developer_id)
        except ValueError:
            return None

    except JWTError:
        return None

    return developer_repository.get(db, developer_uuid)


DeveloperDep = Annotated[Developer, Depends(get_current_developer)]
DeveloperOptionalDep = Annotated[Developer | None, Depends(get_current_developer_optional)]


def _find_api_key_id(key: str) -> str:
    with SessionLocal() as db:
        return str(validate_api_key(db, key).id)


async def get_sdk_auth(
    token: Annotated[str | None, Depends(oauth2_scheme)] = None,
    x_open_wearables_api_key: str | None = Header(None, alias="X-Open-Wearables-API-Key"),
) -> SDKAuthContext:
    """Authenticate SDK requests using either SDK user token or API key.

    Accepts:
    - SDK token (Bearer token with scope="sdk")
    - API key (X-Open-Wearables-API-Key header)

    Returns SDKAuthContext with auth_type and relevant identifiers. An SDK token needs no
    database; the API key is validated in a worker thread on a session opened and closed
    there, so neither blocks the event loop nor keeps a pooled connection for the request.
    """
    reason = AuthReason.CREDENTIALS_MISSING
    # Try SDK user token first
    if token:
        try:
            payload = jwt.decode(
                token,
                settings.secret_key,
                algorithms=[settings.algorithm],
            )
            if payload.get("scope") == "sdk":
                sub = payload.get("sub")
                return SDKAuthContext(
                    auth_type="sdk_token",
                    user_id=UUID(sub) if sub else None,
                    app_id=payload.get("app_id"),
                )
            reason = AuthReason.SDK_TOKEN_WRONG_SCOPE
        except ExpiredSignatureError:
            reason = AuthReason.SDK_TOKEN_EXPIRED
        except JWTError:
            reason = AuthReason.SDK_TOKEN_INVALID

    # Fall back to API key (backwards compatibility)
    if x_open_wearables_api_key:
        try:
            api_key_id = await run_in_threadpool(_find_api_key_id, x_open_wearables_api_key)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_401_UNAUTHORIZED:
                log_auth_decision(AuthReason.API_KEY_INVALID, AuthOutcome.REJECTED)
            raise
        if token:
            log_auth_decision(reason, AuthOutcome.RECOVERED)
        return SDKAuthContext(auth_type="api_key", api_key_id=api_key_id)

    log_auth_decision(reason, AuthOutcome.REJECTED)
    raise SDKAuthenticationError(reason)


SDKAuthDep = Annotated[SDKAuthContext, Depends(get_sdk_auth)]


async def get_sdk_user(user_id: UUID, auth: SDKAuthDep) -> UUID:
    """The path's user_id, when the caller may act for that user.

    An SDK token speaks only for its own user (``sub == user_id``); an API key for any
    user, as on the other user endpoints.
    """
    if auth.auth_type == "sdk_token" and auth.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token does not match user_id")
    return user_id


SdkUserDep = Annotated[UUID, Depends(get_sdk_user)]


async def get_combined_auth(
    token: Annotated[str | None, Depends(oauth2_scheme)] = None,
    x_open_wearables_api_key: str | None = Header(None, alias="X-Open-Wearables-API-Key"),
) -> SDKAuthContext:
    """Accept a developer JWT, an API key, or an SDK user token.

    For endpoints both the dashboard and the mobile SDK call.
    ``get_current_developer_optional`` returns None for SDK-scoped tokens, so they fall
    through to ``get_sdk_auth``. An ``sdk_token`` caller speaks only for its own user, so
    endpoints branching on ``auth_type`` have to scope it themselves.
    """
    if developer := await get_current_developer_optional(token):
        return SDKAuthContext(auth_type="developer", developer_id=str(developer.id))

    return await get_sdk_auth(token, x_open_wearables_api_key)


CombinedAuthDep = Annotated[SDKAuthContext, Depends(get_combined_auth)]


async def get_connect_auth(
    token: Annotated[str | None, Depends(oauth2_scheme)] = None,
    x_open_wearables_api_key: str | None = Header(None, alias="X-Open-Wearables-API-Key"),
    x_open_wearables_connect_token: str | None = Header(None, alias="X-Open-Wearables-Connect-Token"),
) -> SDKAuthContext:
    """``get_combined_auth`` plus the connect token a shareable pairing link carries.

    ``sdk_token`` and ``connect_token`` callers speak only for their own user.
    """
    if x_open_wearables_connect_token:
        if not (user_id := decode_connect_token(x_open_wearables_connect_token)):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired connect token")
        return SDKAuthContext(auth_type="connect_token", user_id=user_id)

    return await get_combined_auth(token, x_open_wearables_api_key)


ConnectAuthDep = Annotated[SDKAuthContext, Depends(get_connect_auth)]
