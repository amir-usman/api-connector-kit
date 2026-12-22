# API Connector Kit

A plug-and-play, safety-first foundation for building API connectors in Python — **enter your own details once, and it works**. Standard library only, no dependencies.

Every API integration repeats the same glue: a different auth scheme, rate limits, error formats, retries, pagination, and the constant risk of leaking a token into a log or a commit. Developers report spending most of their integration time on exactly this glue instead of their actual logic. API Connector Kit packages that glue once, with safe defaults, so a new connector is a config file — not a new project.

## Features

- **Config-driven auth** — bearer token, API-key header, HTTP basic, or none. Config stores only the *name* of the environment variable holding your secret, never the secret itself.
- **Setup wizard** — answers a few questions, writes a validated, secret-free `config.json`, and tells you the exact next command.
- **Doctor command** — verifies your config, checks the secret environment variable is present (without showing it), and makes a test GET.
- **Dry-run writes** — `POST`/`PUT`/`PATCH`/`DELETE` print the planned request and send nothing until you add `--execute`.
- **Token redaction** — credential fields and exact secret values are scrubbed from every output and error.
- **Rate-limit respect** — `401`, `403`, and `429` are hard stops with clear messages (including `Retry-After`); only `5xx` and network errors retry, with bounded backoff.
- **Pagination helper** — cursor-based paging with a safety page limit.
- **Built-in secret-leak guard** — `scan` finds secret-shaped values (API keys, tokens, private keys, password assignments) with redacted previews and a non-zero exit code; `doctor` runs it automatically as a pre-flight. Zero install, integrated where you already work.
- **Muse connector generator** — `generate-connector` turns your config into a ready `connector.yaml` + `CONNECTOR.md` with operating rules, so an AI agent can use the API immediately. No OpenAPI spec required.
- **Request budget guard** — optional per-run / per-day request caps that hard-stop *before* a runaway loop burns your quota or bill.
- **Path safety** — request paths cannot escape the configured host; `https` is required except for `localhost`; redirects are refused so credentials never follow a surprise hop.

## Quick Start

Requires Python 3.10+.

```bash
# 1. Clone and enter the folder
git clone https://github.com/amir-usman/api-connector-kit.git
cd api-connector-kit

# 2. Run the setup wizard and enter YOUR API details
python3 bin/api_connector.py setup

# 3. Set your token in the environment (the wizard prints the exact line)
export MY_API_TOKEN=<your-token>

# 4. Verify everything works
python3 bin/api_connector.py doctor
```

That is it. Now make requests:

```bash
# Read (sends immediately)
python3 bin/api_connector.py request GET /v1/me

# Write (dry-run by default — prints the plan, sends nothing)
python3 bin/api_connector.py request POST /v1/items --json '{"name": "example"}'

# Write for real, after reviewing the plan
python3 bin/api_connector.py request POST /v1/items --json '{"name": "example"}' --execute

# Query parameters
python3 bin/api_connector.py request GET /v1/items --param limit=10 --param status=open
```

Guard rails and agent packaging:

```bash
# Scan a folder for leaked secrets before sharing or publishing
python3 bin/api_connector.py scan .

# Generate a ready Muse custom connector from your config
python3 bin/api_connector.py generate-connector

# Version
python3 bin/api_connector.py --version
```

Worked example configs live in [`examples/`](examples/README.md). Prefer editing a file over the wizard? Copy `config.example.json` to `config.json` and fill in your details. `config.json` is git-ignored, so your details stay out of commits.

## Config reference

| Key | Required | Meaning |
| --- | --- | --- |
| `name` | yes | Connector slug, e.g. `my-api` |
| `base_url` | yes | API base URL, `https://...` (`http` only for `localhost`) |
| `auth_type` | yes | `bearer`, `api_key`, `basic`, or `none` |
| `token_env` | for `bearer`/`api_key` | **Name** of the environment variable holding the token |
| `api_key_header` | no | Header name for `api_key` auth (default `X-API-Key`) |
| `username_env` / `password_env` | for `basic` | Environment variable names for the credentials |
| `health_path` | no | GET path the doctor command tests (default `/`) |
| `timeout_seconds` | no | Per-request timeout, 1–300 (default 30) |
| `max_retries` | no | Retries for `5xx`/network errors, 0–5 (default 2) |
| `default_headers` | no | Extra non-credential headers sent with every request |
| `max_requests_per_run` | no | Budget guard: hard-stop after this many requests in one run |
| `max_requests_per_day` | no | Budget guard: hard-stop after this many requests per day (counter file) |
| `budget_file` | no | Daily counter file path (default `.api-connector-budget.json`, git-ignored) |

Pasting an actual secret into config is rejected on purpose: keys like `token` or `password`, credential headers in `default_headers`, and credentials embedded in `base_url` all fail validation with a clear message.

## Use it as a library

```python
from api_connector_kit import Client, load_config

client = Client(load_config("config.json"))

me = client.get("/v1/me")
for item in client.iter_pages("/v1/items", params={"limit": 50}):
    print(item)

# Writes: plan first, execute when ready
plan = client.request("POST", "/v1/items", json_body={"name": "x"}, dry_run=True)
result = client.request("POST", "/v1/items", json_body={"name": "x"})
```

## What makes this different

Honest comparison — this kit is not the first tool in any single
category, and it does not try to replace the mature ones. Its value
is the combination, free and self-hosted, aimed at one job: *your own
API, safely, usable by you and by an AI agent, in minutes.*

- **Vs paid automation platforms (Zapier, Make, Pipedream).** They
  win on catalogue breadth — thousands of prebuilt apps. They charge
  per task/credit, so a busy workflow climbs tiers fast, and your
  automation lives on their canvas: version restore exists, but there
  is no reviewable diff or automated test coverage, so past a handful
  of steps the canvas stops explaining itself. This kit is code in
  your repo: free, diffable, tested, no per-request billing, no
  lock-in. If you need 10,000 prebuilt apps, use them; if you need
  *your* API wired safely, use this. (Pricing/limits compared from
  vendor pages: [platform comparison](https://www.greta.sh/blog/best-api-integration-platforms),
  [how each tool counts work](https://uncompose.com/blog/2026-12-04-zapier-alternatives-automation).)
- **Vs raw HTTP libraries (requests, httpx, urllib).** They give you
  transport and nothing else: auth, retries, rate-limit manners,
  redaction, dry-run, pagination, and budget caps are glue you write
  — and re-write — per API, usually without the safety defaults.
  This kit is that glue, once, with the safe behaviour on by default.
- **Vs SDK generators (Speakeasy, Fern, Scalar, OpenAPI Generator).**
  They generate typed multi-language SDKs from an OpenAPI spec and do
  it well; the commercial ones are priced per SDK/language and the
  free tiers cap endpoints, and all of them need a spec to exist
  first. This kit needs no spec — a small config is enough — and
  targets the opposite end: one API, one agent/human, safe defaults,
  generated Muse connector docs instead of a typed SDK.
  ([SDK generator comparison](https://scalar.com/library/best-sdk-generators-2026).)
- **Vs dedicated secret scanners (gitleaks, TruffleHog,
  detect-secrets).** They are mature, free, and better at their job:
  git-history scanning and hundreds of provider formats (TruffleHog
  can even verify whether a leaked key is still live). The built-in
  `scan` here is deliberately smaller — it exists so the kit itself
  stops you publishing an obvious leak, with zero extra install, as
  part of `doctor`. For a full audit, run gitleaks/TruffleHog too;
  the generated connector doc says exactly that.
  ([Scanner comparison](https://safeguard.sh/resources/blog/best-secrets-scanning-tools-for-git-repos-and-pre-commit).)
- **Vs MCP/agent connector generators.** Most convert an OpenAPI spec
  into an MCP server, which again assumes a spec and a gateway/server
  deployment. This kit generates a Muse custom-connector package
  from plain config — dry-run writes, budget guard, and operating
  rules included — for APIs that may have no spec at all.
  ([MCP generator comparison](https://zuplo.com/blog/mcp-server-generators-compared).)

## Safety design

- **Secrets live in the environment**, are read at request time, used for that one request, and never printed, logged, or written to disk by this kit.
- **Dry-run first** for every write, in the CLI and available in the library.
- **Hard stops, never retry-arounds**: a rejected credential (`401`), a permission wall (`403`), or a rate limit (`429`) stops immediately and tells you what to fix or how long to wait.
- **Bounded retries** only where retrying is safe: server errors (`5xx`, honouring `Retry-After`) and network failures, with exponential backoff and a small cap.
- **Host lock**: paths are validated so a crafted path cannot send your credential to another host; redirects are refused.
- **Git hygiene**: `.gitignore` covers `config.json`, `.env` files, secret-shaped filenames, and the budget counter; the built-in `scan` guard and doctor pre-flight catch secret-shaped values before you share a folder.
- **Budget guard**: optional per-run/per-day caps stop a runaway loop before it becomes a bill; the request that would cross the cap is never sent, and dry-runs never count.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite (35 tests) covers redaction, dry-run writes sending nothing, `401`/`403`/`429` hard stops, retry/backoff behaviour with a fake transport, config validation (including secret-in-config rejection), pagination, the setup wizard, the doctor command, the secret-leak guard (planted secrets found, placeholders and env references ignored, previews redacted), the connector generator, and the budget guard. No network access is needed.

## Limits worth knowing

- This is a foundation, not a catalogue of prebuilt integrations: you still choose the paths and payloads for your API.
- OAuth consent flows (browser redirect, refresh tokens) are handled by your platform — for Muse, the secure custom-connector flow; see `CONNECTOR.md`. This kit consumes the resulting token via environment variable.
- Pagination support is cursor-based (`items` + `next_cursor`); other paging styles are a few lines on top of `client.get`.
- The built-in secret scan is a guard rail, not a full audit: it checks working files, not git history, and covers common secret shapes. Pair it with gitleaks or TruffleHog before publishing anything sensitive.
- Respect each API's terms and rate limits. The hard stops exist so you never hammer a provider by accident.

## Requirements

- Python 3.10+ (standard library only)
- An API token/key for the service you are connecting, kept in an environment variable

## License

MIT — see [LICENSE](LICENSE).
