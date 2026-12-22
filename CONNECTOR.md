# API Connector Kit — Muse connector guide

Use this kit as the helper behind a Muse custom connector for an API you own or are authorised to use. The pattern is the same one used by dedicated single-service connectors — dry-run writes, readback-friendly outputs, token redaction, hard stops on `401`/`403`/`429` — generalised so a new API needs config, not new glue code.

## How it fits together

- `connector.yaml` describes the connector to Muse. Copy it into your custom connector folder and adjust the `id`, `title`, and `aliases` for your API.
- `config.json` (created by the setup wizard, git-ignored) holds your non-secret details: base URL, auth type, and the **name** of the environment variable or registered credential that carries the token.
- `bin/api_connector.py` is the helper Muse runs: `setup`, `doctor`, `request`, `scan`, and `generate-connector` commands.
- `api_connector_kit/` is the importable core if you want to add service-specific commands on top.

## Setup for a new API

1. Fastest path: run the wizard (step 3), then `python3 bin/api_connector.py generate-connector` — it writes a ready `connector.yaml` + `CONNECTOR.md` (id, title, aliases, operating rules) from your config, with no secrets inside. Or copy this folder into your Muse custom-connectors area and rename the connector `id` in `connector.yaml` yourself (for example `custom.my-api`).
2. Register the credential through Muse's secure connection flow (OAuth2 or API key, depending on the provider). Secrets go only into the secure page — never into chat, config files, or this document.
3. Run the wizard and enter the API's details:

   ```bash
   python3 bin/api_connector.py setup
   ```

4. Verify with the doctor command, which runs a secret-leak pre-flight scan of the config folder, checks config and credential presence, and makes a live test GET:

   ```bash
   python3 bin/api_connector.py doctor
   ```

5. Make reads and dry-run writes:

   ```bash
   python3 bin/api_connector.py request GET /v1/me
   python3 bin/api_connector.py request POST /v1/items --json '{"name": "example"}'
   # add --execute only after reviewing the dry-run plan
   ```

## Operating rules

- Writes are dry-run by default. Execute only the exact values the user approved, then read the resource back and report success from the readback, not from the write response alone.
- `401`/`403`/`429` are hard stops. Report the exact error and what the user must fix or wait for; never retry around a rate limit or permission wall.
- Tokens are never printed or stored. Every output is redacted by key name and by exact secret value.
- Request paths stay on the configured host; `https` is required except for `localhost`; redirects are refused.
- Optional budget guard: `max_requests_per_run` / `max_requests_per_day` in config hard-stop before a runaway loop burns quota or money; surface a budget stop plainly instead of raising the limit silently.
- Run `python3 bin/api_connector.py scan .` before publishing or sharing a connector folder; for a full git-history audit also run a dedicated scanner such as gitleaks or TruffleHog — the built-in guard is a pre-flight, not a replacement.
- Only connect APIs and accounts the user owns or is authorised to manage, within the provider's terms.

## Adding service-specific commands

Import the core and wrap the calls your service needs:

```python
from api_connector_kit import Client, load_config

client = Client(load_config("config.json"))
items = list(client.iter_pages("/v1/items", params={"limit": 50}))
```

Keep the same discipline: dry-run first for writes, readback after, redacted output, hard stops surfaced plainly.
