"""Tests for the secret-leak guard, connector generator, budget guard.

Fake secrets are assembled at runtime so this test file itself never
contains a secret-shaped string for the scanner to flag.
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api_connector_kit.core import (
    BudgetError,
    Client,
    Response,
    validate_config_dict,
)
from api_connector_kit.generate import generate_connector, render_connector_yaml
from api_connector_kit.scan import format_findings, scan_path, scan_text

FAKE_GITHUB = "ghp" + "_" + "A" * 36
FAKE_ASSIGNMENT_VALUE = "sk" + "-" + "live" + "-" + "9f8e7d6c5b4a3210"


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


class ScanTests(unittest.TestCase):
    def test_finds_planted_secret_and_redacts_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"deploy key: {FAKE_GITHUB}\n")
            findings = scan_path(tmp)
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0].kind, "github-token")
            self.assertEqual(findings[0].line, 1)
            rendered = format_findings(findings)
            self.assertNotIn(FAKE_GITHUB, rendered)
            self.assertIn("<redacted>", rendered)

    def test_finds_secret_assignment(self):
        line = 'api_key = "' + FAKE_ASSIGNMENT_VALUE + '"'
        findings = scan_text(line, "app.py")
        self.assertTrue(findings)
        self.assertNotIn(FAKE_ASSIGNMENT_VALUE, findings[0].preview)

    def test_ignores_placeholders_and_env_references(self):
        text = "\n".join([
            'export MY_API_TOKEN=<your-token>',
            'token = os.environ["MY_API_TOKEN"]',
            'api_key = "your-api-key-here"',
            'password = "${DB_PASSWORD}"',
            'secret = "changeme-please"',
            'Authorization: Bearer <your-token>',
        ])
        self.assertEqual(scan_text(text, "README.md"), [])

    def test_respects_gitignore_basics(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, ".gitignore"), "w") as handle:
                handle.write("ignored.txt\nbuild/\n")
            for rel in ("ignored.txt", os.path.join("build", "out.txt")):
                full = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w") as handle:
                    handle.write(FAKE_GITHUB)
            self.assertEqual(scan_path(tmp), [])
            self.assertEqual(len(scan_path(tmp, respect_gitignore=False)), 2)


class GenerateTests(unittest.TestCase):
    def test_yaml_from_config_has_no_secret(self):
        config = make_config(max_requests_per_run=50)
        yaml = render_connector_yaml(config)
        self.assertIn('id: "custom.demo-api"', yaml)
        self.assertIn("Demo API", yaml)
        self.assertNotIn("DEMO_API_TOKEN", yaml)

    def test_generate_writes_files_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "generated")
            config = make_config(max_requests_per_day=200)
            result = generate_connector(config, out)
            self.assertEqual(result["connector_id"], "custom.demo-api")
            with open(os.path.join(out, "CONNECTOR.md")) as handle:
                doc = handle.read()
            self.assertIn("DEMO_API_TOKEN", doc)  # env NAME only
            self.assertIn("dry-run", doc)
            self.assertIn("200 requests", doc)
            self.assertIn("hard stops", doc)
            with self.assertRaises(FileExistsError):
                generate_connector(config, out)
            generate_connector(config, out, force=True)  # no raise


class BudgetTests(unittest.TestCase):
    def _client(self, config, calls):
        def transport(method, url, headers, body, timeout):
            calls.append(url)
            return Response(status=200, headers={}, body=b'{"ok": true}')

        return Client(
            config, transport=transport,
            environ={"DEMO_API_TOKEN": "test-token-value-not-real"},
            sleep=lambda s: None,
        )

    def test_per_run_budget_hard_stops_before_sending(self):
        calls = []
        client = self._client(make_config(max_requests_per_run=2), calls)
        client.get("/v1/me")
        client.get("/v1/me")
        with self.assertRaises(BudgetError) as ctx:
            client.get("/v1/me")
        self.assertIn("max_requests_per_run=2", str(ctx.exception))
        self.assertEqual(len(calls), 2)  # third request never sent

    def test_dry_run_does_not_count_against_budget(self):
        calls = []
        client = self._client(make_config(max_requests_per_run=1), calls)
        client.request("POST", "/v1/items", json_body={}, dry_run=True)
        client.get("/v1/me")
        self.assertEqual(len(calls), 1)

    def test_per_day_budget_uses_counter_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            counter = os.path.join(tmp, "budget.json")
            config = make_config(
                max_requests_per_day=1, budget_file=counter
            )
            calls = []
            self._client(config, calls).get("/v1/me")
            # A fresh client (new run) still sees today's count.
            with self.assertRaises(BudgetError) as ctx:
                self._client(config, calls).get("/v1/me")
            self.assertIn("max_requests_per_day=1", str(ctx.exception))
            self.assertEqual(len(calls), 1)
            with open(counter) as handle:
                saved = json.load(handle)
            self.assertEqual(saved["counts"]["demo-api"], 1)

    def test_invalid_budget_rejected_in_config(self):
        with self.assertRaises(Exception):
            make_config(max_requests_per_run=0)
        with self.assertRaises(Exception):
            make_config(max_requests_per_day=-5)


if __name__ == "__main__":
    unittest.main()
