"""Built-in secret-leak guard.

A lightweight, dependency-free scanner for secret-shaped values in a
folder, run before sharing/publishing and as a doctor pre-flight.

Honest scope: mature dedicated scanners (gitleaks, TruffleHog,
detect-secrets) scan git history and hundreds of provider formats and
remain the right tool for a full audit. This guard exists so the kit
itself never lets you publish a folder with an obvious leaked key in
it — zero install, integrated with doctor, redacted previews.

Findings never include the secret value: previews show the line with
the matched value replaced by <redacted>.
"""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from typing import List, Sequence

__all__ = ["Finding", "scan_path", "format_findings"]

MAX_FILE_BYTES = 1_000_000
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".tox"}
BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip",
    ".gz", ".tar", ".whl", ".pyc", ".so", ".dll", ".exe", ".mp4", ".mp3",
}

_PLACEHOLDER_MARKERS = (
    "your-", "your_", "example", "placeholder", "changeme", "change-me",
    "xxx", "<", "${", "os.environ", "getenv", "process.env", "redacted",
    "not-real", "fake", "dummy", "sample", "test-", "insert-", "replace-",
    "000000", "1234567890abcdef",
)

# Each pattern captures the secret value in group "secret" (or group 1).
_PATTERNS = [
    ("private-key", re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\b(?P<secret>AKIA[0-9A-Z]{16})\b")),
    ("github-token", re.compile(
        r"\b(?P<secret>(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}"
        r"|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("slack-token", re.compile(r"\b(?P<secret>xox[baprs]-[A-Za-z0-9-]{10,})\b")),
    ("google-api-key", re.compile(r"\b(?P<secret>AIza[0-9A-Za-z_-]{35})\b")),
    ("stripe-secret-key", re.compile(
        r"\b(?P<secret>[sr]k_(?:live|test)_[A-Za-z0-9]{16,})\b")),
    ("bearer-token", re.compile(
        r"(?i)\bBearer\s+(?P<secret>[A-Za-z0-9._~+/=-]{20,})")),
    ("secret-assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|"
        r"secret|password|passwd|client[_-]?secret)\b\s*[:=]\s*"
        r"['\"](?P<secret>[^'\"]{8,})['\"]")),
]


@dataclass
class Finding:
    file: str
    line: int
    kind: str
    preview: str  # line text with the secret value redacted

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: [{self.kind}] {self.preview}"


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def _redact_line(line: str, secret: str) -> str:
    preview = line.replace(secret, "<redacted>").strip()
    return preview[:160]


def scan_text(text: str, filename: str = "<text>") -> List[Finding]:
    findings: List[Finding] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in _PATTERNS:
            for match in pattern.finditer(line):
                secret = match.groupdict().get("secret") or match.group(0)
                if _is_placeholder(secret):
                    continue
                # Env references are the correct pattern, not a leak.
                if "environ" in line or "getenv" in line or "process.env" in line:
                    continue
                findings.append(Finding(
                    file=filename, line=lineno, kind=kind,
                    preview=_redact_line(line, secret),
                ))
                break  # one finding per pattern per line is enough
    return findings


def _load_gitignore(root: str) -> List[str]:
    patterns = []
    path = os.path.join(root, ".gitignore")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                line = raw.strip()
                if line and not line.startswith("#") and not line.startswith("!"):
                    patterns.append(line)
    except OSError:
        pass
    return patterns


def _is_ignored(rel_path: str, patterns: Sequence[str]) -> bool:
    rel = rel_path.replace(os.sep, "/")
    parts = rel.split("/")
    for pattern in patterns:
        pat = pattern.strip("/")
        if not pat:
            continue
        if "/" in pat:
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat + "/*"):
                return True
        else:
            if any(fnmatch.fnmatch(part, pat) for part in parts):
                return True
    return False


def scan_path(path: str, respect_gitignore: bool = True) -> List[Finding]:
    """Scan a file or folder; returns findings with redacted previews."""
    findings: List[Finding] = []
    if os.path.isfile(path):
        return _scan_file(path, path)
    root = os.path.abspath(path)
    patterns = _load_gitignore(root) if respect_gitignore else []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for filename in sorted(filenames):
            full = os.path.join(dirpath, filename)
            rel = os.path.relpath(full, root)
            if os.path.islink(full):
                continue
            if respect_gitignore and _is_ignored(rel, patterns):
                continue
            findings.extend(_scan_file(full, rel))
    return findings


def _scan_file(full_path: str, display_name: str) -> List[Finding]:
    if os.path.splitext(full_path)[1].lower() in BINARY_SUFFIXES:
        return []
    try:
        if os.path.getsize(full_path) > MAX_FILE_BYTES:
            return []
        with open(full_path, "r", encoding="utf-8", errors="strict") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return []
    return scan_text(text, display_name)


def format_findings(findings: Sequence[Finding]) -> str:
    if not findings:
        return "Secret scan clean: no secret-shaped values found."
    lines = [f"Secret scan found {len(findings)} possible leak(s):"]
    lines.extend(f"  {finding}" for finding in findings)
    lines.append(
        "Move each value into an environment variable, rotate it if it was "
        "ever shared, and re-run the scan. Previews are redacted on purpose."
    )
    return "\n".join(lines)
