"""Core client for API Connector Kit.

A small, dependency-free foundation for building safe API connectors:
config-driven auth, dry-run writes, token redaction, bounded retries,
and hard stops on authentication / permission / rate-limit errors.

Secrets are never stored in config files. Config names the environment
variable that holds a secret; the value is read at request time, used
for that single request, and redacted from every output.
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional

__all__ = [
    "ApiError",
    "Client",
    "Config",
    "BudgetError",
    "ConfigError",
    "Response",
    "UrllibTransport",
    "load_config",
    "redact",
    "validate_config_dict",
]

AUTH_TYPES = ("bearer", "api_key", "basic", "none")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "authorization",
    "api_key",
    "apikey",
    "client_secret",
    "access_key",
    "private_key",
)
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")
MAX_RETRY_AFTER_SECONDS = 60.0


class ConfigError(ValueError):
    """Raised when a connector config is invalid."""


class BudgetError(RuntimeError):
    """Raised before a request that would exceed the configured budget."""


class ApiError(RuntimeError):
    """Raised when an API request fails in a way the caller must see."""

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        retry_after: Optional[float] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.body = body


@dataclass
class Response:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def header(self, name: str) -> Optional[str]:
        wanted = name.lower()
        for key, value in self.headers.items():
            if key.lower() == wanted:
                return value
        return None

    def json_or_text(self) -> Any:
        if not self.body:
            return None
        text = self.body.decode("utf-8", errors="replace")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text


# A transport takes (method, url, headers, body, timeout) and returns a
# Response. Tests inject a fake transport; production uses urllib.
Transport = Callable[[str, str, Dict[str, str], Optional[bytes], float], Response]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so credentials never follow a surprise hop."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


class UrllibTransport:
    """Default transport built on urllib (standard library only)."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirectHandler)

    def __call__(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        body: Optional[bytes],
        timeout: float,
    ) -> Response:
        request = urllib.request.Request(
            url, data=body, headers=headers, method=method
        )
        try:
            with self._opener.open(request, timeout=timeout) as resp:
                return Response(
                    status=resp.status,
                    headers=dict(resp.headers.items()),
                    body=resp.read(),
                )
        except urllib.error.HTTPError as exc:
            return Response(
                status=exc.code,
                headers=dict(exc.headers.items()) if exc.headers else {},
                body=exc.read() if hasattr(exc, "read") else b"",
            )


@dataclass
class Config:
    name: str
    base_url: str
    auth_type: str = "bearer"
    token_env: Optional[str] = None
    api_key_header: str = "X-API-Key"
    username_env: Optional[str] = None
    password_env: Optional[str] = None
    health_path: str = "/"
    timeout_seconds: float = 30.0
    max_retries: int = 2
    default_headers: Dict[str, str] = field(default_factory=dict)
    max_requests_per_run: Optional[int] = None
    max_requests_per_day: Optional[int] = None
    budget_file: str = ".api-connector-budget.json"

    def secret_env_names(self) -> List[str]:
        names = []
        for value in (self.token_env, self.username_env, self.password_env):
            if value:
                names.append(value)
        return names

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "name": self.name,
            "base_url": self.base_url,
            "auth_type": self.auth_type,
            "health_path": self.health_path,
            "timeout_seconds": (
                int(self.timeout_seconds)
                if float(self.timeout_seconds).is_integer()
                else self.timeout_seconds
            ),
            "max_retries": self.max_retries,
        }
        if self.token_env:
            data["token_env"] = self.token_env
        if self.auth_type == "api_key":
            data["api_key_header"] = self.api_key_header
        if self.username_env:
            data["username_env"] = self.username_env
        if self.password_env:
            data["password_env"] = self.password_env
        if self.default_headers:
            data["default_headers"] = dict(self.default_headers)
        if self.max_requests_per_run is not None:
            data["max_requests_per_run"] = self.max_requests_per_run
        if self.max_requests_per_day is not None:
            data["max_requests_per_day"] = self.max_requests_per_day
            data["budget_file"] = self.budget_file
        return data


def _is_localhost(hostname: Optional[str]) -> bool:
    return hostname in {"localhost", "127.0.0.1", "::1"}


def validate_base_url(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        raise ConfigError("base_url is required")
    parsed = urllib.parse.urlparse(base_url.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ConfigError("base_url must be a full https:// URL")
    if parsed.scheme == "http" and not _is_localhost(parsed.hostname):
        raise ConfigError(
            "base_url must use https (plain http is allowed only for localhost)"
        )
    if parsed.username or parsed.password:
        raise ConfigError("base_url must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ConfigError("base_url must not contain a query string or fragment")
    return base_url.strip().rstrip("/")


def _validate_env_name(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _ENV_NAME_RE.match(value):
        raise ConfigError(
            f"{field_name} must be an environment variable NAME "
            f"(letters, digits, underscores), never the secret value itself"
        )
    return value


def validate_config_dict(data: Any) -> Config:
    """Validate a parsed config mapping and return a Config object."""
    if not isinstance(data, dict):
        raise ConfigError("config must be a JSON object")

    unknown = set(data) - {
        "name",
        "base_url",
        "auth_type",
        "token_env",
        "api_key_header",
        "username_env",
        "password_env",
        "health_path",
        "timeout_seconds",
        "max_retries",
        "default_headers",
        "max_requests_per_run",
        "max_requests_per_day",
        "budget_file",
    }
    if unknown:
        raise ConfigError(f"unknown config keys: {', '.join(sorted(unknown))}")

    # A secret value pasted into config is the classic leak; refuse it.
    for key in data:
        lowered = key.lower()
        if lowered in {"token", "secret", "password", "api_key", "access_token"}:
            raise ConfigError(
                f"config key '{key}' looks like a secret value. Store secrets "
                "in an environment variable and name it with token_env instead."
            )

    name = data.get("name", "my-api")
    if not isinstance(name, str) or not _SLUG_RE.match(name):
        raise ConfigError("name must be a slug: lowercase letters, digits, - or _")

    auth_type = data.get("auth_type", "bearer")
    if auth_type not in AUTH_TYPES:
        raise ConfigError(f"auth_type must be one of: {', '.join(AUTH_TYPES)}")

    token_env = data.get("token_env")
    username_env = data.get("username_env")
    password_env = data.get("password_env")
    if auth_type in {"bearer", "api_key"}:
        if not token_env:
            raise ConfigError(f"token_env is required for auth_type '{auth_type}'")
        token_env = _validate_env_name(token_env, "token_env")
    if auth_type == "basic":
        if not username_env or not password_env:
            raise ConfigError(
                "username_env and password_env are required for auth_type 'basic'"
            )
        username_env = _validate_env_name(username_env, "username_env")
        password_env = _validate_env_name(password_env, "password_env")

    api_key_header = data.get("api_key_header", "X-API-Key")
    if not isinstance(api_key_header, str) or not _HEADER_NAME_RE.match(api_key_header):
        raise ConfigError("api_key_header must be a valid HTTP header name")

    health_path = data.get("health_path", "/")
    validate_path(health_path)

    timeout = data.get("timeout_seconds", 30.0)
    if not isinstance(timeout, (int, float)) or not (1 <= timeout <= 300):
        raise ConfigError("timeout_seconds must be between 1 and 300")

    max_retries = data.get("max_retries", 2)
    if not isinstance(max_retries, int) or not (0 <= max_retries <= 5):
        raise ConfigError("max_retries must be an integer between 0 and 5")

    default_headers = data.get("default_headers", {})
    if not isinstance(default_headers, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in default_headers.items()
    ):
        raise ConfigError("default_headers must be an object of string values")
    for header in default_headers:
        if not _HEADER_NAME_RE.match(header):
            raise ConfigError(f"invalid header name in default_headers: {header}")
        if any(part in header.lower() for part in SENSITIVE_KEY_PARTS):
            raise ConfigError(
                f"default_headers must not carry credentials ({header}); "
                "use auth_type + token_env instead"
            )

    budgets: Dict[str, Optional[int]] = {}
    for key in ("max_requests_per_run", "max_requests_per_day"):
        value = data.get(key)
        if value is not None and (
            not isinstance(value, int) or isinstance(value, bool)
            or not (1 <= value <= 1_000_000)
        ):
            raise ConfigError(f"{key} must be a positive integer (or omitted)")
        budgets[key] = value
    budget_file = data.get("budget_file", ".api-connector-budget.json")
    if not isinstance(budget_file, str) or not budget_file.strip():
        raise ConfigError("budget_file must be a file path string")

    return Config(
        name=name,
        base_url=validate_base_url(data.get("base_url", "")),
        auth_type=auth_type,
        token_env=token_env,
        api_key_header=api_key_header,
        username_env=username_env,
        password_env=password_env,
        health_path=health_path,
        timeout_seconds=float(timeout),
        max_retries=max_retries,
        default_headers=dict(default_headers),
        max_requests_per_run=budgets["max_requests_per_run"],
        max_requests_per_day=budgets["max_requests_per_day"],
        budget_file=budget_file,
    )


def load_config(path: str) -> Config:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise ConfigError(
            f"config file not found: {path} "
            "(run the setup wizard first, or copy config.example.json)"
        ) from None
    except json.JSONDecodeError as exc:
        raise ConfigError(f"config file is not valid JSON: {exc}") from None
    return validate_config_dict(data)


def validate_path(path: str) -> str:
    """A request path must stay on the configured host.

    Absolute URLs, protocol-relative URLs, backslashes, control
    characters and dot-dot segments are rejected so a crafted path can
    never redirect a credentialed request somewhere else.
    """
    if not isinstance(path, str) or not path:
        raise ConfigError("path is required, for example /v1/items")
    if any(ord(ch) < 32 for ch in path) or "\\" in path:
        raise ConfigError("path contains illegal characters")
    if "://" in path or path.startswith("//"):
        raise ConfigError("path must be a path on the configured base_url, not a URL")
    if "#" in path:
        raise ConfigError("path must not contain a fragment")
    clean = path if path.startswith("/") else "/" + path
    segments = clean.split("?", 1)[0].split("/")
    if any(segment == ".." for segment in segments):
        raise ConfigError("path must not contain '..' segments")
    return clean


def redact(obj: Any, secret_values: Iterable[str] = ()) -> Any:
    """Return a copy of obj with credential values removed.

    Redacts by key name (token/secret/password/...) and also scrubs any
    exact secret values the caller knows about from strings.
    """
    secrets = [s for s in secret_values if s]
    if isinstance(obj, dict):
        result = {}
        for key, value in obj.items():
            if any(part in str(key).lower() for part in SENSITIVE_KEY_PARTS):
                result[key] = "<redacted>"
            else:
                result[key] = redact(value, secrets)
        return result
    if isinstance(obj, (list, tuple)):
        return [redact(item, secrets) for item in obj]
    if isinstance(obj, str):
        text = obj
        for secret in secrets:
            text = text.replace(secret, "<redacted>")
        return text
    return obj


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date form: caller falls back to backoff


class Client:
    """A safety-first API client driven by a Config."""

    def __init__(
        self,
        config: Config,
        transport: Optional[Transport] = None,
        environ: Optional[Mapping[str, str]] = None,
        sleep: Callable[[float], None] = time.sleep,
        today: Optional[Callable[[], str]] = None,
    ) -> None:
        self.config = config
        self.transport = transport or UrllibTransport()
        self.environ = os.environ if environ is None else environ
        self.sleep = sleep
        self._today = today or (lambda: datetime.date.today().isoformat())
        self._run_requests = 0

    # -- request budget guard -------------------------------------------
    def _check_and_count_budget(self) -> None:
        """Count one HTTP attempt; hard-stop BEFORE exceeding a budget.

        Protects against runaway loops and bill shock: the request that
        would cross max_requests_per_run / max_requests_per_day is never
        sent. Dry-runs never reach here and never count.
        """
        cfg = self.config
        if cfg.max_requests_per_run is not None and \
                self._run_requests >= cfg.max_requests_per_run:
            raise BudgetError(
                f"request budget reached: max_requests_per_run="
                f"{cfg.max_requests_per_run} already used in this run. "
                "Stopping before sending another request; raise the limit "
                "in config only if this volume is intended."
            )
        if cfg.max_requests_per_day is not None:
            today = self._today()
            counts = self._read_budget_counts(today)
            used = counts.get(cfg.name, 0)
            if used >= cfg.max_requests_per_day:
                raise BudgetError(
                    f"daily request budget reached: max_requests_per_day="
                    f"{cfg.max_requests_per_day} already used today "
                    f"({today}) for '{cfg.name}'. Stopping before sending "
                    "another request."
                )
            counts[cfg.name] = used + 1
            self._write_budget_counts(today, counts)
        self._run_requests += 1

    def _read_budget_counts(self, today: str) -> Dict[str, int]:
        try:
            with open(self.config.budget_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise BudgetError(
                f"budget counter file {self.config.budget_file} is unreadable "
                f"({exc}); refusing to send requests without a working "
                "budget guard. Fix or delete the file."
            ) from None
        if not isinstance(data, dict) or data.get("date") != today:
            return {}
        counts = data.get("counts", {})
        return counts if isinstance(counts, dict) else {}

    def _write_budget_counts(self, today: str, counts: Dict[str, int]) -> None:
        path = self.config.budget_file
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"date": today, "counts": counts}, handle)
            handle.write("\n")
        os.replace(tmp, path)

    # -- secrets ---------------------------------------------------------
    def _secret(self, env_name: Optional[str]) -> str:
        value = self.environ.get(env_name or "", "")
        if not value:
            raise ApiError(
                f"environment variable {env_name} is not set. "
                f"Set it before running (the value is never stored in config)."
            )
        return value

    def _secret_values(self) -> List[str]:
        values = []
        for name in self.config.secret_env_names():
            value = self.environ.get(name, "")
            if value:
                values.append(value)
        return values

    def missing_secret_envs(self) -> List[str]:
        return [
            name
            for name in self.config.secret_env_names()
            if not self.environ.get(name)
        ]

    def _auth_headers(self) -> Dict[str, str]:
        cfg = self.config
        if cfg.auth_type == "bearer":
            return {"Authorization": f"Bearer {self._secret(cfg.token_env)}"}
        if cfg.auth_type == "api_key":
            return {cfg.api_key_header: self._secret(cfg.token_env)}
        if cfg.auth_type == "basic":
            raw = f"{self._secret(cfg.username_env)}:{self._secret(cfg.password_env)}"
            encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
            return {"Authorization": f"Basic {encoded}"}
        return {}

    # -- requests --------------------------------------------------------
    def build_url(self, path: str, params: Optional[Mapping[str, Any]] = None) -> str:
        clean = validate_path(path)
        url = self.config.base_url + clean
        if params:
            query = urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None}, doseq=True
            )
            if query:
                url += ("&" if "?" in url else "?") + query
        return url

    def plan(
        self,
        method: str,
        path: str,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
    ) -> Dict[str, Any]:
        """Describe a request without sending it (dry-run output)."""
        method = method.upper()
        return {
            "dry_run": True,
            "method": method,
            "url": self.build_url(path, params),
            "auth": self.config.auth_type,
            "body": redact(json_body, self._secret_values()),
            "note": "nothing was sent; re-run with --execute to perform this request",
        }

    def request(
        self,
        method: str,
        path: str,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        dry_run: bool = False,
    ) -> Any:
        """Send a request, or return the plan when dry_run is True.

        Hard stops (never retried): 401, 403, 429 — the caller must fix
        credentials, permissions, or wait out the rate limit.
        Bounded retries with backoff: 5xx and network errors only.
        """
        method = method.upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}:
            raise ApiError(f"unsupported method: {method}")
        if dry_run:
            return self.plan(method, path, params, json_body)

        url = self.build_url(path, params)
        headers = {
            "Accept": "application/json",
            "User-Agent": f"api-connector-kit/{self.config.name}",
            **self.config.default_headers,
            **self._auth_headers(),
        }
        body: Optional[bytes] = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        attempts = self.config.max_retries + 1
        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            self._check_and_count_budget()
            try:
                response = self.transport(
                    method, url, headers, body, self.config.timeout_seconds
                )
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                if attempt < attempts - 1:
                    self.sleep(min(2**attempt, 8))
                    continue
                raise ApiError(
                    f"network error after {attempts} attempt(s): {exc}"
                ) from None

            status = response.status
            retry_after = _parse_retry_after(response.header("Retry-After"))
            payload = response.json_or_text()

            if 200 <= status < 300:
                return redact(payload, self._secret_values())

            safe_body = redact(payload, self._secret_values())
            if status == 401:
                raise ApiError(
                    "401 Unauthorized: the credential was rejected. Check that "
                    "the environment variable holds a current token for this API.",
                    status=status,
                    body=safe_body,
                )
            if status == 403:
                raise ApiError(
                    "403 Forbidden: the credential is valid but lacks permission "
                    "for this resource. Stopping instead of retrying.",
                    status=status,
                    body=safe_body,
                )
            if status == 429:
                wait = (
                    f" Retry after {retry_after:g} seconds."
                    if retry_after is not None
                    else " No Retry-After header was provided."
                )
                raise ApiError(
                    "429 Too Many Requests: rate limit hit." + wait
                    + " Stopping instead of retrying around the limit.",
                    status=status,
                    retry_after=retry_after,
                    body=safe_body,
                )
            if 500 <= status < 600 and attempt < attempts - 1:
                delay = (
                    min(retry_after, MAX_RETRY_AFTER_SECONDS)
                    if retry_after is not None
                    else min(2**attempt, 8)
                )
                self.sleep(delay)
                continue
            raise ApiError(
                f"request failed with HTTP {status}",
                status=status,
                retry_after=retry_after,
                body=safe_body,
            )
        raise ApiError(f"request failed: {last_error}")  # pragma: no cover

    def get(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Any:
        return self.request("GET", path, params=params)

    def iter_pages(
        self,
        path: str,
        params: Optional[Mapping[str, Any]] = None,
        *,
        items_key: str = "items",
        cursor_param: str = "cursor",
        next_cursor_key: str = "next_cursor",
        max_pages: int = 100,
    ) -> Iterator[Any]:
        """Yield items across cursor-paginated responses.

        Expects each response to be an object like
        {"items": [...], "next_cursor": "..."} where a null/absent
        next_cursor ends pagination.
        """
        query = dict(params or {})
        for _ in range(max_pages):
            payload = self.get(path, params=query)
            if isinstance(payload, list):
                yield from payload
                return
            if not isinstance(payload, dict):
                raise ApiError("pagination expected a JSON object or list response")
            items = payload.get(items_key, [])
            if not isinstance(items, list):
                raise ApiError(f"pagination field '{items_key}' is not a list")
            yield from items
            cursor = payload.get(next_cursor_key)
            if not cursor:
                return
            query[cursor_param] = cursor
        raise ApiError(f"pagination stopped after {max_pages} pages (safety limit)")
