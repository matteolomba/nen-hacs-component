from __future__ import annotations

import asyncio
import base64
import html
import json
import random
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp

from .const import API_BASE_URL, COGNITO_CLIENT_ID, COGNITO_USER_POOL_ID

# Every request is bounded: a hung socket must not stall the coordinator.
_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30, connect=10)

# The site embeds its own Cognito ids in every page, so they can be read at
# runtime and survive a rotation; the const.py values stay as fallback.
_SITE_CONFIG_URL = "https://nen.it/caricamento"
_SITE_POOL_RE = re.compile(r'"appUserPool":"([^"]+)"')
_SITE_CLIENT_RE = re.compile(r'"appUserPoolClient":"([^"]+)"')

# Same browser family the NeN frontend targets. aiohttp's default agent is a
# fingerprint no other NeN client presents.
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Transient failures are retried with exponential backoff and full jitter.
# Only GETs are issued, so a retry is always safe.
_RETRY_ATTEMPTS = 3
_RETRY_BASE_DELAY = 1.0
_RETRY_MAX_DELAY = 10.0
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# The ID token is refreshed this long before its own exp claim.
_TOKEN_REFRESH_MARGIN = timedelta(minutes=5)
# Used only when the token's exp claim cannot be read.
_TOKEN_FALLBACK_SECONDS = 3300


class NenAuthError(Exception):
    """The credentials were rejected and will not work until the user acts."""


class NenApiError(Exception):
    """The request failed for a reason that may not repeat."""


# Cognito error codes that mean the stored credentials are no longer usable.
# Anything else, a network failure or an AWS outage, is transient and must not
# prompt the user to re-enter a password that is still correct.
_CREDENTIAL_ERRORS = frozenset(
    {
        "NotAuthorizedException",
        "UserNotFoundException",
        "PasswordResetRequiredException",
        "UserNotConfirmedException",
    }
)


class NenApiClient:
    def __init__(
        self, username: str, password: str, session: aiohttp.ClientSession
    ) -> None:
        self._username = username
        self._password = password
        self._session = session
        self._id_token: str | None = None
        self._token_expiry: datetime | None = None
        # One login at a time: concurrent requests share its result instead of
        # each starting a Cognito round trip.
        self._auth_lock = asyncio.Lock()
        # Cognito ids, refreshed once from the site on the first login.
        self._cognito: tuple[str, str] = (COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID)
        self._cognito_resolved = False

    def _valid_token(self) -> str | None:
        if (
            self._id_token
            and self._token_expiry
            and datetime.now(UTC) < self._token_expiry
        ):
            return self._id_token
        return None

    async def _resolve_cognito_config(self) -> None:
        """Refresh the Cognito ids from the site, once per client.

        A failed read keeps the known-good values from const.py: this must
        never block the login. Resolved once per process, not retried, so an
        outage at startup costs nothing after it is over.
        """
        if self._cognito_resolved:
            return
        self._cognito_resolved = True
        try:
            async with self._session.get(
                _SITE_CONFIG_URL,
                headers={"User-Agent": _USER_AGENT},
                timeout=_REQUEST_TIMEOUT,
            ) as resp:
                if not resp.ok:
                    return
                page = html.unescape(await resp.text())
        except (TimeoutError, aiohttp.ClientError):
            return
        pool = _SITE_POOL_RE.search(page)
        client = _SITE_CLIENT_RE.search(page)
        if pool and client:
            self._cognito = (pool.group(1), client.group(1))

    async def _ensure_token(self) -> str:
        """Return a valid ID token, authenticating first when needed."""
        token = self._valid_token()
        if token:
            return token
        async with self._auth_lock:
            # Another request may have refreshed the token while we waited.
            token = self._valid_token()
            if token:
                return token
            await self._resolve_cognito_config()
            try:
                await asyncio.get_running_loop().run_in_executor(
                    None, self._authenticate_sync
                )
            except NenAuthError:
                raise
            except Exception as err:
                # Reaching Cognito failed rather than being turned away by it.
                raise NenApiError(f"Authentication unavailable: {err}") from err
        if self._id_token is None:
            raise NenAuthError("Authentication succeeded but returned no token")
        return self._id_token

    def _authenticate_sync(self) -> None:
        from botocore.exceptions import ClientError
        from pycognito import Cognito

        u = Cognito(*self._cognito, username=self._username)
        try:
            u.authenticate(password=self._password)
        except ClientError as err:
            code = err.response.get("Error", {}).get("Code", "")
            if code in _CREDENTIAL_ERRORS:
                raise NenAuthError(f"Credentials rejected: {code}") from err
            if code != "InvalidParameterException":
                raise
            # USER_SRP_AUTH may be disabled for the client: retry the way the
            # site itself logs in, CUSTOM_AUTH starting with the SRP handshake.
            self._id_token = _custom_auth(self._cognito, self._username, self._password)
            self._token_expiry = _expiry_from_token(self._id_token)
            return
        self._id_token = u.id_token
        self._token_expiry = _expiry_from_token(u.id_token) if u.id_token else None

    async def _request(
        self, path: str, *, raw_auth: bool = False, params: dict | None = None
    ) -> Any:
        token = await self._ensure_token()
        url = f"{API_BASE_URL}{path}"
        reauthenticated = False
        last_error = f"no attempt completed on {path}"
        last_exception: Exception | None = None
        for attempt in range(_RETRY_ATTEMPTS):
            if attempt:
                await asyncio.sleep(_retry_delay(attempt))
            headers = {
                "Authorization": token if raw_auth else f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Origin": "https://nen.it",
                "Referer": "https://nen.it/",
                "User-Agent": _USER_AGENT,
            }
            try:
                async with self._session.get(
                    url, headers=headers, params=params, timeout=_REQUEST_TIMEOUT
                ) as resp:
                    if resp.status == 401 and not reauthenticated:
                        # Token may have expired: force re-auth once
                        reauthenticated = True
                        last_error = f"API error 401 on {path}"
                        self._id_token = None
                        token = await self._ensure_token()
                        continue
                    if resp.status in _RETRY_STATUSES:
                        last_error = f"API error {resp.status} on {path}"
                        continue
                    if not resp.ok:
                        raise NenApiError(f"API error {resp.status} on {path}")
                    return await resp.json()
            except (TimeoutError, aiohttp.ClientError) as err:
                last_error = f"{type(err).__name__} on {path}: {err}"
                last_exception = err
        raise NenApiError(last_error) from last_exception

    async def validate_credentials(self) -> bool:
        try:
            await self._ensure_token()
            return True
        except NenAuthError:
            return False

    async def get_home_contexts(self) -> list[dict]:
        return await self._request("/profile/home-contexts")

    async def get_contract(self, subscription_id: str) -> dict:
        return await self._request(
            f"/subscriptions/contract/{subscription_id}",
            raw_auth=True,
            params={"origin": "Web"},
        )

    async def get_subscription_detail(self, code: str, subscription_id: str) -> dict:
        return await self._request(
            "/miaproxy-auth/users/subscription-detail",
            params={"code": code, "subscriptionId": subscription_id},
        )

    async def get_global_consumptions(self, supply_id: str) -> dict:
        return await self._request(
            "/consumptions/b2c/global-consumptions",
            raw_auth=True,
            params={"supplyId": supply_id, "origin": "web"},
        )

    async def get_profile_details(self) -> dict:
        return await self._request("/profile/details")

    async def get_bill_details(self, home_context_id: str) -> dict:
        """Fetch billing history for a home context.

        This is what the current nen.it frontend actually calls for the
        "la tua rata" screen (`GET /bills/details/{homeContextId}`) — as
        observed live it returns richer per-invoice data (emissionDate,
        chargeDate, status, amount) than the older `/invoices`, which no
        longer appeared in a fresh capture of the site's network traffic
        and may be stale against the current backend.
        """
        return await self._request(
            f"/bills/details/{home_context_id}",
            raw_auth=True,
        )


def _retry_delay(attempt: int) -> float:
    """Exponential backoff with full jitter for the given retry attempt."""
    delay = min(_RETRY_BASE_DELAY * 2 ** (attempt - 1), _RETRY_MAX_DELAY)
    return random.uniform(0, delay)


def _expiry_from_token(id_token: str) -> datetime:
    """Return when the token should be refreshed, from its own exp claim.

    Only the claims are read: the token comes straight from Cognito, so its
    signature needs no verification here. An unreadable token falls back to a
    fixed conservative lifetime.
    """
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return datetime.fromtimestamp(float(claims["exp"]), UTC) - _TOKEN_REFRESH_MARGIN
    except (IndexError, KeyError, TypeError, ValueError, OverflowError):
        return datetime.now(UTC) + timedelta(seconds=_TOKEN_FALLBACK_SECONDS)


def _custom_auth(cognito: tuple[str, str], username: str, password: str) -> str:
    """Log in the way the site does: CUSTOM_AUTH starting with the SRP handshake."""
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from pycognito.aws_srp import AWSSRP

    pool_id, client_id = cognito
    idp = boto3.client(
        "cognito-idp",
        region_name=pool_id.split("_")[0],
        config=Config(signature_version=UNSIGNED),
    )
    srp = AWSSRP(
        username=username,
        password=password,
        pool_id=pool_id,
        client_id=client_id,
        client=idp,
    )
    params = srp.get_auth_params()
    challenge = idp.initiate_auth(
        ClientId=client_id,
        AuthFlow="CUSTOM_AUTH",
        AuthParameters={**params, "CHALLENGE_NAME": "SRP_A"},
    )
    result = idp.respond_to_auth_challenge(
        ClientId=client_id,
        ChallengeName="PASSWORD_VERIFIER",
        Session=challenge["Session"],
        ChallengeResponses=srp.process_challenge(
            challenge["ChallengeParameters"], params
        ),
    )
    return result["AuthenticationResult"]["IdToken"]
