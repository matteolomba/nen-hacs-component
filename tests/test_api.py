"""Tests for the API client.

No network: the aiohttp session and pycognito are both replaced.
"""

import asyncio
import base64
import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import aiohttp

from custom_components.nen.api import (
    _REQUEST_TIMEOUT,
    _USER_AGENT,
    NenApiClient,
    NenApiError,
    NenAuthError,
    _expiry_from_token,
    _retry_delay,
)
from custom_components.nen.const import COGNITO_CLIENT_ID, COGNITO_USER_POOL_ID


class FakeResponse:
    def __init__(self, status: int = 200, payload=None) -> None:
        self.status = status
        self._payload = payload if payload is not None else {}

    @property
    def ok(self) -> bool:
        return self.status < 400

    async def json(self):
        return self._payload

    async def text(self) -> str:
        if isinstance(self._payload, str):
            return self._payload
        return json.dumps(self._payload)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False


class FakeSession:
    """Hands out queued responses and records how they were requested."""

    def __init__(self, *responses: FakeResponse) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append(
            {
                "url": url,
                "headers": dict(headers or {}),
                "params": params,
                "timeout": timeout,
            }
        )
        return self.responses.pop(0)


def make_client(session, token: str | None = "tok") -> NenApiClient:
    client = NenApiClient("user@example.com", "hunter2", session)
    if token is not None:
        client._id_token = token
        client._token_expiry = datetime.now(UTC) + timedelta(hours=1)
    return client


def make_jwt(claims: dict) -> str:
    def segment(value: dict) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{segment({'alg': 'none'})}.{segment(claims)}.signature"


class EnsureTokenTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        # The site config read is covered by CognitoConfigTest; these tests
        # are about the token lifecycle alone.
        patcher = patch.object(NenApiClient, "_resolve_cognito_config")
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_valid_token_is_reused_without_authenticating(self) -> None:
        client = make_client(FakeSession())

        with patch.object(client, "_authenticate_sync") as auth:
            self.assertEqual(await client._ensure_token(), "tok")

        auth.assert_not_called()

    async def test_expired_token_triggers_reauthentication(self) -> None:
        client = make_client(FakeSession())
        client._token_expiry = datetime.now(UTC) - timedelta(seconds=1)

        def reauthenticate() -> None:
            client._id_token = "fresh"

        with patch.object(client, "_authenticate_sync", side_effect=reauthenticate):
            self.assertEqual(await client._ensure_token(), "fresh")

    async def test_unreachable_cognito_is_a_transient_api_error(self) -> None:
        """Not an auth error: the credentials were never actually judged."""
        client = make_client(FakeSession(), token=None)

        with patch.object(client, "_authenticate_sync", side_effect=OSError("no dns")):
            with self.assertRaises(NenApiError) as caught:
                await client._ensure_token()

        self.assertNotIsInstance(caught.exception, NenAuthError)

    async def test_rejected_credentials_stay_an_auth_error(self) -> None:
        client = make_client(FakeSession(), token=None)

        with patch.object(
            client, "_authenticate_sync", side_effect=NenAuthError("rejected")
        ):
            with self.assertRaises(NenAuthError):
                await client._ensure_token()

    async def test_authentication_without_a_token_is_an_auth_error(self) -> None:
        client = make_client(FakeSession(), token=None)

        with patch.object(client, "_authenticate_sync"):
            with self.assertRaises(NenAuthError):
                await client._ensure_token()

    async def test_validate_credentials_reports_success_and_failure(self) -> None:
        client = make_client(FakeSession())

        with patch.object(client, "_ensure_token", return_value="tok"):
            self.assertTrue(await client.validate_credentials())

        with patch.object(client, "_ensure_token", side_effect=NenAuthError("bad")):
            self.assertFalse(await client.validate_credentials())

    async def test_concurrent_requests_authenticate_once(self) -> None:
        client = make_client(FakeSession(), token=None)
        calls: list[int] = []
        release = threading.Event()

        def reauthenticate() -> None:
            calls.append(1)
            release.wait(timeout=5)
            client._id_token = "fresh"
            client._token_expiry = datetime.now(UTC) + timedelta(hours=1)

        with patch.object(client, "_authenticate_sync", side_effect=reauthenticate):
            first = asyncio.create_task(client._ensure_token())
            await asyncio.sleep(0)
            second = asyncio.create_task(client._ensure_token())
            await asyncio.sleep(0)
            release.set()
            results = await asyncio.gather(first, second)

        self.assertEqual(results, ["fresh", "fresh"])
        self.assertEqual(len(calls), 1)

    async def test_get_event_loop_is_not_used(self) -> None:
        """get_event_loop is deprecated and removed in future Pythons."""
        client = make_client(FakeSession(), token=None)

        def reauthenticate() -> None:
            client._id_token = "fresh"

        with patch.object(client, "_authenticate_sync", side_effect=reauthenticate):
            with patch("asyncio.get_event_loop", side_effect=RuntimeError("no loop")):
                self.assertEqual(await client._ensure_token(), "fresh")


class CognitoConfigTest(unittest.IsolatedAsyncioTestCase):
    PAGE = '{"appUserPool":"eu-central-1_NEW","appUserPoolClient":"newclient"}'

    @staticmethod
    def _cognito_mock() -> MagicMock:
        cognito = MagicMock()
        cognito.id_token = "signed-jwt"
        return cognito

    async def test_ids_are_read_from_the_site(self) -> None:
        session = FakeSession(FakeResponse(payload=self.PAGE))
        client = make_client(session, token=None)

        with patch("pycognito.Cognito", return_value=self._cognito_mock()) as factory:
            await client._ensure_token()

        factory.assert_called_once_with(
            "eu-central-1_NEW", "newclient", username="user@example.com"
        )
        self.assertTrue(session.calls[0]["url"].endswith("/caricamento"))

    async def test_fallback_when_the_page_has_no_ids(self) -> None:
        session = FakeSession(FakeResponse(payload="<html>layout changed</html>"))
        client = make_client(session, token=None)

        with patch("pycognito.Cognito", return_value=self._cognito_mock()) as factory:
            await client._ensure_token()

        factory.assert_called_once_with(
            COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID, username="user@example.com"
        )

    async def test_fallback_when_the_site_errors(self) -> None:
        session = FakeSession(FakeResponse(status=500))
        client = make_client(session, token=None)

        with patch("pycognito.Cognito", return_value=self._cognito_mock()) as factory:
            await client._ensure_token()

        factory.assert_called_once_with(
            COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID, username="user@example.com"
        )

    async def test_fallback_when_the_site_is_unreachable(self) -> None:
        session = MagicMock()
        session.get.side_effect = aiohttp.ClientError("boom")
        client = make_client(session, token=None)

        with patch("pycognito.Cognito", return_value=self._cognito_mock()) as factory:
            await client._ensure_token()

        factory.assert_called_once_with(
            COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID, username="user@example.com"
        )

    async def test_config_is_read_once_per_client(self) -> None:
        session = FakeSession(
            FakeResponse(payload=self.PAGE), FakeResponse(payload={"ok": 1})
        )
        client = make_client(session, token=None)
        cognito = self._cognito_mock()

        with patch("pycognito.Cognito", return_value=cognito):
            await client._ensure_token()
            client._id_token = None
            await client._ensure_token()
            await client._request("/thing")

        # One site read for two logins, plus the one API call.
        self.assertEqual(len(session.calls), 2)
        self.assertTrue(session.calls[0]["url"].endswith("/caricamento"))


class AuthenticateSyncTest(unittest.TestCase):
    @staticmethod
    def _client_error(code: str):
        from botocore.exceptions import ClientError

        return ClientError({"Error": {"Code": code, "Message": code}}, "InitiateAuth")

    def test_rejected_credentials_raise_auth_error(self) -> None:
        """Only these codes may trigger a reauthentication prompt."""
        for code in (
            "NotAuthorizedException",
            "UserNotFoundException",
            "PasswordResetRequiredException",
            "UserNotConfirmedException",
        ):
            client = make_client(FakeSession(), token=None)
            cognito = MagicMock()
            cognito.authenticate.side_effect = self._client_error(code)

            with patch("pycognito.Cognito", return_value=cognito):
                with self.assertRaises(NenAuthError, msg=code):
                    client._authenticate_sync()

    def test_other_aws_errors_are_not_credential_failures(self) -> None:
        """A throttle or an outage must not ask the user for a new password."""
        client = make_client(FakeSession(), token=None)
        cognito = MagicMock()
        cognito.authenticate.side_effect = self._client_error(
            "TooManyRequestsException"
        )

        with patch("pycognito.Cognito", return_value=cognito):
            with self.assertRaises(Exception) as caught:
                client._authenticate_sync()

        self.assertNotIsInstance(caught.exception, NenAuthError)

    def test_token_and_expiry_are_stored(self) -> None:
        client = make_client(FakeSession(), token=None)
        cognito = MagicMock()
        cognito.id_token = "signed-jwt"

        with patch("pycognito.Cognito", return_value=cognito) as factory:
            client._authenticate_sync()

        factory.assert_called_once()
        cognito.authenticate.assert_called_once_with(password="hunter2")
        self.assertEqual(client._id_token, "signed-jwt")
        self.assertIsNotNone(client._token_expiry)
        self.assertGreater(client._token_expiry, datetime.now(UTC))

    def test_expiry_comes_from_the_token_exp_claim(self) -> None:
        client = make_client(FakeSession(), token=None)
        exp = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
        cognito = MagicMock()
        cognito.id_token = make_jwt({"exp": exp})

        with patch("pycognito.Cognito", return_value=cognito):
            client._authenticate_sync()

        self.assertEqual(
            client._token_expiry,
            datetime.fromtimestamp(exp, UTC) - timedelta(minutes=5),
        )

    def test_user_srp_disabled_falls_back_to_custom_auth(self) -> None:
        client = make_client(FakeSession(), token=None)
        cognito = MagicMock()
        cognito.authenticate.side_effect = self._client_error(
            "InvalidParameterException"
        )
        idp = MagicMock()
        idp.initiate_auth.return_value = {
            "Session": "sess",
            "ChallengeParameters": {"SALT": "s"},
        }
        idp.respond_to_auth_challenge.return_value = {
            "AuthenticationResult": {"IdToken": make_jwt({"exp": 1234567890})}
        }
        srp = MagicMock()
        srp.get_auth_params.return_value = {"USERNAME": "u", "SRP_A": "a"}
        srp.process_challenge.return_value = {"PASSWORD_CLAIM_SIGNATURE": "sig"}

        with (
            patch("pycognito.Cognito", return_value=cognito),
            patch("boto3.client", return_value=idp) as boto_client,
            patch("pycognito.aws_srp.AWSSRP", return_value=srp),
        ):
            client._authenticate_sync()

        self.assertEqual(boto_client.call_args.kwargs["region_name"], "eu-central-1")
        idp.initiate_auth.assert_called_once_with(
            ClientId=COGNITO_CLIENT_ID,
            AuthFlow="CUSTOM_AUTH",
            AuthParameters={"USERNAME": "u", "SRP_A": "a", "CHALLENGE_NAME": "SRP_A"},
        )
        idp.respond_to_auth_challenge.assert_called_once_with(
            ClientId=COGNITO_CLIENT_ID,
            ChallengeName="PASSWORD_VERIFIER",
            Session="sess",
            ChallengeResponses={"PASSWORD_CLAIM_SIGNATURE": "sig"},
        )
        self.assertIsNotNone(client._id_token)
        self.assertIsNotNone(client._token_expiry)


class ExpiryFromTokenTest(unittest.TestCase):
    def test_reads_exp_with_refresh_margin(self) -> None:
        exp = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())

        self.assertEqual(
            _expiry_from_token(make_jwt({"exp": exp})),
            datetime.fromtimestamp(exp, UTC) - timedelta(minutes=5),
        )

    def test_unreadable_tokens_fall_back_to_a_fixed_lifetime(self) -> None:
        lower_bound = datetime.now(UTC) + timedelta(seconds=3299)
        for token in ("signed-jwt", "a.b", "a.!!!.c", make_jwt({"sub": "no-exp"})):
            with self.subTest(token=token):
                self.assertGreater(_expiry_from_token(token), lower_bound)


class RequestTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        patcher = patch("custom_components.nen.api._RETRY_BASE_DELAY", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_bearer_prefix_is_used_by_default(self) -> None:
        session = FakeSession(FakeResponse(payload={"ok": True}))
        client = make_client(session)

        result = await client._request("/thing")

        self.assertEqual(result, {"ok": True})
        self.assertEqual(session.calls[0]["headers"]["Authorization"], "Bearer tok")
        self.assertTrue(session.calls[0]["url"].endswith("/thing"))

    async def test_raw_auth_sends_the_bare_token(self) -> None:
        session = FakeSession(FakeResponse(payload=[1, 2]))
        client = make_client(session)

        result = await client._request("/thing", raw_auth=True, params={"a": "b"})

        self.assertEqual(result, [1, 2])
        self.assertEqual(session.calls[0]["headers"]["Authorization"], "tok")
        self.assertEqual(session.calls[0]["params"], {"a": "b"})

    async def test_error_status_raises(self) -> None:
        client = make_client(FakeSession(FakeResponse(status=400)))

        with self.assertRaises(NenApiError):
            await client._request("/thing")

    async def test_timeout_is_passed_to_every_request(self) -> None:
        session = FakeSession(FakeResponse(payload={}))
        client = make_client(session)

        await client._request("/thing")

        self.assertIs(session.calls[0]["timeout"], _REQUEST_TIMEOUT)

    async def test_browser_user_agent_is_sent(self) -> None:
        session = FakeSession(FakeResponse(payload={}))

        await make_client(session)._request("/thing")

        self.assertEqual(session.calls[0]["headers"]["User-Agent"], _USER_AGENT)

    async def test_transient_status_is_retried(self) -> None:
        session = FakeSession(FakeResponse(status=503), FakeResponse(payload={"ok": 1}))
        client = make_client(session)

        self.assertEqual(await client._request("/thing"), {"ok": 1})
        self.assertEqual(len(session.calls), 2)

    async def test_rate_limit_is_retried(self) -> None:
        session = FakeSession(FakeResponse(status=429), FakeResponse(payload={"ok": 1}))

        self.assertEqual(await make_client(session)._request("/thing"), {"ok": 1})

    async def test_retries_are_bounded(self) -> None:
        session = FakeSession(*[FakeResponse(status=500)] * 3)
        client = make_client(session)

        with self.assertRaises(NenApiError):
            await client._request("/thing")

        self.assertEqual(len(session.calls), 3)

    async def test_401_reauthenticates_and_retries_once(self) -> None:
        session = FakeSession(
            FakeResponse(status=401), FakeResponse(payload={"retried": True})
        )
        client = make_client(session)

        async def refresh() -> str:
            client._id_token = "fresh"
            return "fresh"

        with patch.object(client, "_ensure_token", side_effect=refresh):
            result = await client._request("/thing")

        self.assertEqual(result, {"retried": True})
        self.assertEqual(session.calls[1]["headers"]["Authorization"], "Bearer fresh")

    async def test_401_then_failure_raises(self) -> None:
        session = FakeSession(FakeResponse(status=401), FakeResponse(status=403))
        client = make_client(session)

        with patch.object(client, "_ensure_token", return_value="fresh"):
            with self.assertRaises(NenApiError):
                await client._request("/thing")

    async def test_401_retry_keeps_raw_auth(self) -> None:
        session = FakeSession(FakeResponse(status=401), FakeResponse(payload={}))
        client = make_client(session)

        with patch.object(client, "_ensure_token", return_value="fresh"):
            await client._request("/thing", raw_auth=True)

        self.assertEqual(session.calls[1]["headers"]["Authorization"], "fresh")


class EndpointTest(unittest.IsolatedAsyncioTestCase):
    """Each endpoint's path, parameters and auth style."""

    async def _capture(self, call) -> dict:
        session = FakeSession(FakeResponse(payload={}))
        client = make_client(session)
        await call(client)
        return session.calls[0]

    async def test_home_contexts(self) -> None:
        call = await self._capture(lambda c: c.get_home_contexts())
        self.assertTrue(call["url"].endswith("/profile/home-contexts"))
        self.assertTrue(call["headers"]["Authorization"].startswith("Bearer "))

    async def test_contract_uses_raw_auth(self) -> None:
        call = await self._capture(lambda c: c.get_contract("sub-1"))
        self.assertTrue(call["url"].endswith("/subscriptions/contract/sub-1"))
        self.assertEqual(call["params"], {"origin": "Web"})
        self.assertEqual(call["headers"]["Authorization"], "tok")

    async def test_subscription_detail(self) -> None:
        call = await self._capture(lambda c: c.get_subscription_detail("CODE", "sub-1"))
        self.assertTrue(
            call["url"].endswith("/miaproxy-auth/users/subscription-detail")
        )
        self.assertEqual(call["params"], {"code": "CODE", "subscriptionId": "sub-1"})

    async def test_global_consumptions_uses_raw_auth(self) -> None:
        call = await self._capture(lambda c: c.get_global_consumptions("supply-1"))
        self.assertTrue(call["url"].endswith("/consumptions/b2c/global-consumptions"))
        self.assertEqual(call["params"], {"supplyId": "supply-1", "origin": "web"})
        self.assertEqual(call["headers"]["Authorization"], "tok")

    async def test_profile_details(self) -> None:
        call = await self._capture(lambda c: c.get_profile_details())
        self.assertTrue(call["url"].endswith("/profile/details"))

    async def test_bill_details_uses_raw_auth(self) -> None:
        call = await self._capture(lambda c: c.get_bill_details("home-1"))
        self.assertTrue(call["url"].endswith("/bills/details/home-1"))
        self.assertEqual(call["headers"]["Authorization"], "tok")


class ClientErrorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        patcher = patch("custom_components.nen.api._RETRY_BASE_DELAY", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_transport_errors_are_retried_then_wrapped(self) -> None:
        session = MagicMock()
        session.get.side_effect = aiohttp.ClientError("boom")
        client = make_client(session)

        with self.assertRaises(NenApiError) as caught:
            await client._request("/thing")

        self.assertIsInstance(caught.exception.__cause__, aiohttp.ClientError)
        self.assertEqual(session.get.call_count, 3)


class RetryDelayTest(unittest.TestCase):
    def test_backoff_grows_exponentially_and_caps(self) -> None:
        with patch(
            "custom_components.nen.api.random.uniform", side_effect=lambda a, b: b
        ):
            delays = [_retry_delay(attempt) for attempt in range(1, 7)]

        self.assertEqual(delays, [1.0, 2.0, 4.0, 8.0, 10.0, 10.0])


if __name__ == "__main__":
    unittest.main()
