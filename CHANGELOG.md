# Changelog

All notable changes to API Connector Kit are documented here.
The format follows Keep a Changelog; versions follow Semantic Versioning.

## [0.1.0] - 2026-12-22

### Added
- Config-driven API client: bearer, API-key header, HTTP basic, or no
  auth; secrets referenced by environment variable name only.
- Setup wizard that writes a validated, secret-free config.
- Doctor command: config check, secret presence, secret-leak
  pre-flight scan, and a live test GET.
- Dry-run writes by default (`--execute` to send), token redaction in
  every output, hard stops on 401/403/429, bounded retries for
  5xx/network errors, cursor pagination helper, host-locked paths.
- Built-in secret-leak guard (`scan` command): finds secret-shaped
  values with redacted previews, respects .gitignore basics, non-zero
  exit on findings.
- Muse connector generator (`generate-connector`): turns config into
  a ready `connector.yaml` + `CONNECTOR.md` with operating rules, no
  OpenAPI spec required.
- Request budget guard: optional `max_requests_per_run` /
  `max_requests_per_day` hard stops against runaway loops and bill
  shock.
- Worked examples in `examples/`, console script `api-connector`,
  `--version` flag. Standard library only, zero dependencies.
