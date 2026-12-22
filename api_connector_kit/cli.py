"""Command-line interface: setup, doctor, request, scan, generate-connector."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Callable, Dict, List, Optional

from . import __version__
from .core import (
    AUTH_TYPES,
    WRITE_METHODS,
    ApiError,
    BudgetError,
    Client,
    ConfigError,
    load_config,
    validate_config_dict,
)
from .generate import generate_connector
from .scan import format_findings, scan_path

InputFn = Callable[[str], str]
PrintFn = Callable[[str], None]


def _ask(input_fn: InputFn, prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input_fn(f"{prompt}{suffix}: ").strip()
    return answer or default


def run_setup_wizard(
    config_path: str = "config.json",
    input_fn: InputFn = input,
    print_fn: PrintFn = print,
    environ: Optional[Dict[str, str]] = None,
    max_requests_per_run: Optional[int] = None,
    max_requests_per_day: Optional[int] = None,
) -> Dict[str, Any]:
    """Ask for the user's own details and write a secret-free config.

    The wizard never asks for a token value — only the NAME of the
    environment variable that will hold it.
    """
    environ = os.environ if environ is None else environ
    print_fn("API Connector Kit setup")
    print_fn("Enter your API details. Secrets are never typed here or stored;")
    print_fn("you only name the environment variable that holds your token.")
    print_fn("")

    name = _ask(input_fn, "Connector name (slug)", "my-api")
    base_url = _ask(input_fn, "API base URL (https://...)", "https://api.example.com")

    print_fn(f"Auth type: {', '.join(AUTH_TYPES)}")
    auth_type = _ask(input_fn, "Auth type", "bearer").lower()
    while auth_type not in AUTH_TYPES:
        print_fn(f"Please choose one of: {', '.join(AUTH_TYPES)}")
        auth_type = _ask(input_fn, "Auth type", "bearer").lower()

    data: Dict[str, Any] = {
        "name": name,
        "base_url": base_url,
        "auth_type": auth_type,
    }
    default_env = name.upper().replace("-", "_") + "_TOKEN"
    if auth_type in {"bearer", "api_key"}:
        data["token_env"] = _ask(
            input_fn, "Environment variable holding your token", default_env
        )
    if auth_type == "api_key":
        data["api_key_header"] = _ask(input_fn, "API key header name", "X-API-Key")
    if auth_type == "basic":
        prefix = name.upper().replace("-", "_")
        data["username_env"] = _ask(
            input_fn, "Environment variable holding your username", prefix + "_USERNAME"
        )
        data["password_env"] = _ask(
            input_fn, "Environment variable holding your password", prefix + "_PASSWORD"
        )

    if max_requests_per_run is not None:
        data["max_requests_per_run"] = max_requests_per_run
    if max_requests_per_day is not None:
        data["max_requests_per_day"] = max_requests_per_day
    data["health_path"] = _ask(
        input_fn, "Health-check GET path for the doctor command", "/"
    )

    # Validate before writing anything.
    config = validate_config_dict(data)

    if os.path.exists(config_path):
        answer = _ask(
            input_fn, f"{config_path} already exists. Overwrite? (yes/no)", "no"
        ).lower()
        if answer not in {"yes", "y"}:
            print_fn("Setup cancelled; existing config left untouched.")
            return config.to_dict()

    with open(config_path, "w", encoding="utf-8") as handle:
        json.dump(config.to_dict(), handle, indent=2)
        handle.write("\n")
    print_fn(f"Wrote {config_path} (no secrets inside).")

    missing = [n for n in config.secret_env_names() if not environ.get(n)]
    if missing:
        print_fn("")
        print_fn("Next step — set your secret in the environment, for example:")
        for env_name in missing:
            print_fn(f"  export {env_name}=<your-token>")
    print_fn("")
    print_fn("Then verify everything works:")
    print_fn(f"  python3 bin/api_connector.py doctor --config {config_path}")
    return config.to_dict()


def run_doctor(
    config_path: str,
    path: Optional[str] = None,
    client_factory: Optional[Callable[..., Client]] = None,
    print_fn: PrintFn = print,
    scan: bool = True,
) -> int:
    """Secret-leak pre-flight, then config, secret presence, test GET."""
    config = load_config(config_path)
    print_fn(f"Config OK: {config.name} -> {config.base_url} (auth: {config.auth_type})")

    if scan:
        folder = os.path.dirname(os.path.abspath(config_path))
        findings = scan_path(folder)
        # The config file itself is scanned even though it is git-ignored.
        seen = {(f.file, f.line, f.kind) for f in findings}
        for finding in scan_path(config_path):
            if (os.path.basename(config_path), finding.line, finding.kind) not in seen:
                finding.file = os.path.basename(config_path)
                findings.append(finding)
        print_fn(format_findings(findings))
        if findings:
            print_fn("Doctor stopped: fix the possible leak(s) above first.")
            return 1

    factory = client_factory or (lambda cfg: Client(cfg))
    client = factory(config)

    missing = client.missing_secret_envs()
    if missing:
        for env_name in missing:
            print_fn(f"MISSING: environment variable {env_name} is not set")
        print_fn("Set it (value stays out of files) and run doctor again.")
        return 1
    if config.secret_env_names():
        print_fn("Secret environment variable(s) present (values not shown).")

    test_path = path or config.health_path
    result = client.get(test_path)
    print_fn(f"Test GET {test_path} succeeded.")
    print_fn(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:2000])
    return 0


def _parse_params(pairs: Optional[List[str]]) -> Dict[str, str]:
    params: Dict[str, str] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ConfigError(f"--param must look like key=value, got: {pair}")
        key, value = pair.split("=", 1)
        params[key] = value
    return params


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="api-connector",
        description=(
            "Plug-and-play API connector: enter your own details once, "
            "then make safe requests (writes are dry-run by default)."
        ),
    )
    parser.add_argument(
        "--version", action="version",
        version=f"api-connector-kit {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("setup", help="interactive wizard: writes a secret-free config")
    p.add_argument("--config", default="config.json")
    p.add_argument("--max-requests-per-run", type=int,
                   help="budget guard: hard-stop after this many requests per run")
    p.add_argument("--max-requests-per-day", type=int,
                   help="budget guard: hard-stop after this many requests per day")

    p = sub.add_parser("doctor", help="verify config, secret env, and a test GET")
    p.add_argument("--config", default="config.json")
    p.add_argument("--path", help="test GET path (default: health_path from config)")
    p.add_argument("--no-scan", action="store_true",
                   help="skip the secret-leak pre-flight scan of the config folder")

    p = sub.add_parser(
        "request", help="send a request (writes are dry-run unless --execute)"
    )
    p.add_argument("--config", default="config.json")
    p.add_argument("method", help="GET, POST, PUT, PATCH or DELETE")
    p.add_argument("path", help="path on the configured base URL, e.g. /v1/items")
    p.add_argument("--param", action="append", help="query parameter key=value (repeatable)")
    p.add_argument("--json", dest="json_body", help="JSON request body as a string")
    p.add_argument("--data-file", help="read the JSON request body from a file")
    p.add_argument(
        "--execute",
        action="store_true",
        help="actually send a write request (default: dry-run, sends nothing)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="force dry-run even for GET",
    )
    p = sub.add_parser(
        "scan",
        help="scan a folder for leaked secrets (redacted previews, "
             "non-zero exit on findings)",
    )
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--no-gitignore", action="store_true",
                   help="scan even files listed in .gitignore")

    p = sub.add_parser(
        "generate-connector",
        help="generate connector.yaml + CONNECTOR.md for Muse from config",
    )
    p.add_argument("--config", default="config.json")
    p.add_argument("--out-dir", default="generated-connector")
    p.add_argument("--force", action="store_true",
                   help="overwrite existing generated files")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "setup":
            run_setup_wizard(
                config_path=args.config,
                max_requests_per_run=args.max_requests_per_run,
                max_requests_per_day=args.max_requests_per_day,
            )
            return 0
        if args.command == "doctor":
            return run_doctor(args.config, path=args.path, scan=not args.no_scan)
        if args.command == "scan":
            findings = scan_path(args.path, respect_gitignore=not args.no_gitignore)
            print(format_findings(findings))
            return 1 if findings else 0
        if args.command == "generate-connector":
            config = load_config(args.config)
            result = generate_connector(
                config, args.out_dir, config_path=args.config, force=args.force
            )
            print(f"Generated Muse connector '{result['connector_id']}':")
            for written in result["written"]:
                print(f"  {written}")
            print("No secrets were written; the credential stays in the "
                  "environment / secure connection flow.")
            return 0
        if args.command == "request":
            config = load_config(args.config)
            client = Client(config)
            method = args.method.upper()
            body = None
            if args.json_body is not None:
                body = json.loads(args.json_body)
            elif args.data_file:
                with open(args.data_file, "r", encoding="utf-8") as handle:
                    body = json.load(handle)
            dry_run = args.dry_run or (method in WRITE_METHODS and not args.execute)
            result = client.request(
                method,
                args.path,
                params=_parse_params(args.param),
                json_body=body,
                dry_run=dry_run,
            )
            print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
            return 0
    except (ConfigError, ApiError, BudgetError, FileExistsError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        body = getattr(exc, "body", None)
        if body is not None:
            print(
                json.dumps(body, indent=2, ensure_ascii=False, default=str),
                file=sys.stderr,
            )
        return 1
    except json.JSONDecodeError as exc:
        print(f"Error: request body is not valid JSON: {exc}", file=sys.stderr)
        return 1
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
