"""Tests for the setup wizard and doctor command."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api_connector_kit.cli import run_doctor, run_setup_wizard
from api_connector_kit.core import Client, Response


def scripted_input(answers):
    remaining = list(answers)

    def _input(prompt=""):
        return remaining.pop(0) if remaining else ""

    return _input


class WizardTests(unittest.TestCase):
    def test_wizard_writes_secret_free_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            answers = [
                "demo-api",  # name
                "https://api.example.com",  # base URL
                "bearer",  # auth type
                "DEMO_API_TOKEN",  # token env NAME
                "/v1/me",  # health path
            ]
            printed = []
            result = run_setup_wizard(
                config_path=path,
                input_fn=scripted_input(answers),
                print_fn=printed.append,
                environ={},
            )
            self.assertEqual(result["name"], "demo-api")
            self.assertEqual(result["token_env"], "DEMO_API_TOKEN")
            with open(path, "r", encoding="utf-8") as handle:
                on_disk = json.load(handle)
            self.assertEqual(on_disk["base_url"], "https://api.example.com")
            self.assertNotIn("token", {k for k in on_disk if k != "token_env"})
            # Wizard tells the user how to set the secret, without asking for it.
            self.assertTrue(any("export DEMO_API_TOKEN" in line for line in printed))

    def test_wizard_refuses_overwrite_without_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"original": true}')
            answers = [
                "demo-api",
                "https://api.example.com",
                "none",
                "/",
                "no",  # do not overwrite
            ]
            run_setup_wizard(
                config_path=path,
                input_fn=scripted_input(answers),
                print_fn=lambda line: None,
                environ={},
            )
            with open(path, "r", encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"original": True})


class DoctorTests(unittest.TestCase):
    def _write_config(self, tmp):
        path = os.path.join(tmp, "config.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "name": "demo-api",
                    "base_url": "https://api.example.com",
                    "auth_type": "bearer",
                    "token_env": "DEMO_API_TOKEN",
                    "health_path": "/v1/me",
                },
                handle,
            )
        return path

    def test_doctor_reports_missing_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_config(tmp)
            printed = []

            def factory(config):
                return Client(config, transport=lambda *a: None, environ={})

            code = run_doctor(path, client_factory=factory, print_fn=printed.append)
            self.assertEqual(code, 1)
            self.assertTrue(any("DEMO_API_TOKEN" in line for line in printed))

    def test_doctor_success_with_fake_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_config(tmp)
            printed = []

            def transport(method, url, headers, body, timeout):
                return Response(
                    status=200, headers={}, body=b'{"id": 1, "name": "Demo"}'
                )

            def factory(config):
                return Client(
                    config,
                    transport=transport,
                    environ={"DEMO_API_TOKEN": "test-token-value-not-real"},
                )

            code = run_doctor(path, client_factory=factory, print_fn=printed.append)
            self.assertEqual(code, 0)
            self.assertTrue(any("succeeded" in line for line in printed))
            self.assertFalse(
                any("test-token-value-not-real" in line for line in printed)
            )


if __name__ == "__main__":
    unittest.main()
