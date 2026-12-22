"""Tests for the connector core. Run: python3 -m unittest discover -s tests"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api_connector_kit.core import (
    ApiError,
    Client,
    ConfigError,
    Response,
    redact,
    validate_config_dict,
    validate_path,
)

FAKE_TOKEN = "test-token-value-not-real"


def make_config(**overrides):
    data = {
        "name": "demo-api",
        "base_url": "https://api.example.com",
        "auth_type": "bearer",
        "token_env": "DEMO_API_TOKEN",
        "health_path": "/v1/me",
    }
    data.update(overrides)
    return validate_config_dict(data)


class FakeTransport:
    """Records calls and replays queued responses/exceptions."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "body": body}
        )
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def json_response(status, payload, headers=None):
    return Response(
        status=status,
        headers=headers or {},
        body=json.dumps(payload).encode("utf-8"),
    )


def make_client(transport, config=None, sleeps=None):
    return Client(
        config or make_config(),
        transport=transport,
        environ={"DEMO_API_TOKEN": FAKE_TOKEN},
        sleep=(sleeps.append if sleeps is not None else lambda s: None),
    )


class RedactionTests(unittest.TestCase):
    def test_redacts_sensitive_keys_recursively(self):
        payload = {
            "id": 1,
            "access_token": "abc",
            "nested": {"api_key": "xyz", "name": "keep"},
            "list": [{"password": "p"}],
        }
        result = redact(payload)
        self.assertEqual(result["access_token"], "<redacted>")
        self.assertEqual(result["nested"]["api_key"], "<redacted>")
        self.assertEqual(result["nested"]["name"], "keep")
        self.assertEqual(result["list"][0]["password"], "<redacted>")

    def test_scrubs_exact_secret_values_from_strings(self):
        result = redact({"message": f"token was {FAKE_TOKEN} ok"}, [FAKE_TOKEN])
        self.assertNotIn(FAKE_TOKEN, result["message"])


class ConfigValidationTests(unittest.TestCase):
    def test_valid_config(self):
        config = make_config()
        self.assertEqual(config.base_url, "https://api.example.com")

    def test_http_non_localhost_rejected(self):
        with self.assertRaises(ConfigError):
            make_config(base_url="http://api.example.com")

    def test_http_localhost_allowed(self):
        config = make_config(base_url="http://localhost:8080")
        self.assertEqual(config.base_url, "http://localhost:8080")

    def test_embedded_credentials_rejected(self):
        with self.assertRaises(ConfigError):
            make_config(base_url="https://user:pass@api.example.com")

    def test_secret_value_in_config_rejected(self):
        with self.assertRaises(ConfigError):
            validate_config_dict(
                {
                    "name": "x",
                    "base_url": "https://api.example.com",
                    "auth_type": "bearer",
                    "token": "pasted-secret",
                }
            )

    def test_token_env_must_be_a_name_not_a_value(self):
        with self.assertRaises(ConfigError):
            make_config(token_env="sk-live-12345!")

    def test_unknown_auth_type_rejected(self):
        with self.assertRaises(ConfigError):
            make_config(auth_type="oauth-magic")

    def test_credential_header_in_default_headers_rejected(self):
        with self.assertRaises(ConfigError):
            make_config(default_headers={"Authorization": "Bearer abc"})

    def test_path_traversal_and_absolute_urls_rejected(self):
        for bad in ("https://evil.example/x", "//evil.example/x", "/../secret", "/a\\b"):
            with self.assertRaises(ConfigError, msg=bad):
                validate_path(bad)


class RequestTests(unittest.TestCase):
    def test_get_sends_bearer_and_redacts_response(self):
        transport = FakeTransport(
            [json_response(200, {"id": 7, "access_token": "leak-me-not"})]
        )
        client = make_client(transport)
        result = client.get("/v1/me")
        self.assertEqual(result["id"], 7)
        self.assertEqual(result["access_token"], "<redacted>")
        sent = transport.calls[0]
        self.assertEqual(sent["headers"]["Authorization"], f"Bearer {FAKE_TOKEN}")
        self.assertEqual(sent["url"], "https://api.example.com/v1/me")

    def test_dry_run_write_sends_nothing(self):
        transport = FakeTransport([])
        client = make_client(transport)
        plan = client.request(
            "POST", "/v1/items", json_body={"name": "x"}, dry_run=True
        )
        self.assertEqual(transport.calls, [])
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["method"], "POST")
        self.assertNotIn(FAKE_TOKEN, json.dumps(plan))

    def test_missing_token_env_is_clear_error(self):
        client = Client(
            make_config(),
            transport=FakeTransport([]),
            environ={},
            sleep=lambda s: None,
        )
        with self.assertRaises(ApiError) as ctx:
            client.get("/v1/me")
        self.assertIn("DEMO_API_TOKEN", str(ctx.exception))

    def test_401_is_hard_stop_no_retry(self):
        transport = FakeTransport([json_response(401, {"error": "bad token"})])
        client = make_client(transport)
        with self.assertRaises(ApiError) as ctx:
            client.get("/v1/me")
        self.assertEqual(ctx.exception.status, 401)
        self.assertEqual(len(transport.calls), 1)

    def test_403_is_hard_stop_no_retry(self):
        transport = FakeTransport([json_response(403, {"error": "nope"})])
        client = make_client(transport)
        with self.assertRaises(ApiError) as ctx:
            client.get("/v1/me")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(len(transport.calls), 1)

    def test_429_hard_stop_and_reports_retry_after(self):
        transport = FakeTransport(
            [json_response(429, {"error": "slow down"}, {"Retry-After": "42"})]
        )
        client = make_client(transport)
        with self.assertRaises(ApiError) as ctx:
            client.get("/v1/me")
        self.assertEqual(ctx.exception.status, 429)
        self.assertEqual(ctx.exception.retry_after, 42.0)
        self.assertIn("42", str(ctx.exception))
        self.assertEqual(len(transport.calls), 1)

    def test_5xx_retries_with_backoff_then_succeeds(self):
        sleeps = []
        transport = FakeTransport(
            [
                json_response(503, {"error": "busy"}, {"Retry-After": "3"}),
                json_response(200, {"ok": True}),
            ]
        )
        client = make_client(transport, sleeps=sleeps)
        result = client.get("/v1/me")
        self.assertTrue(result["ok"])
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(sleeps, [3.0])  # Retry-After respected

    def test_network_error_retries_then_raises(self):
        transport = FakeTransport(
            [ConnectionError("down"), ConnectionError("down"), ConnectionError("down")]
        )
        client = make_client(transport)
        with self.assertRaises(ApiError):
            client.get("/v1/me")
        self.assertEqual(len(transport.calls), 3)  # 1 try + 2 retries

    def test_api_key_auth_header(self):
        config = make_config(auth_type="api_key", api_key_header="X-Custom-Key")
        transport = FakeTransport([json_response(200, {"ok": True})])
        client = make_client(transport, config=config)
        client.get("/v1/me")
        self.assertEqual(transport.calls[0]["headers"]["X-Custom-Key"], FAKE_TOKEN)
        self.assertNotIn("Authorization", transport.calls[0]["headers"])

    def test_cursor_pagination(self):
        transport = FakeTransport(
            [
                json_response(200, {"items": [1, 2], "next_cursor": "abc"}),
                json_response(200, {"items": [3], "next_cursor": None}),
            ]
        )
        client = make_client(transport)
        self.assertEqual(list(client.iter_pages("/v1/items")), [1, 2, 3])
        self.assertIn("cursor=abc", transport.calls[1]["url"])


if __name__ == "__main__":
    unittest.main()
