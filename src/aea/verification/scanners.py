"""Secret detection shared by the security checks."""

from __future__ import annotations

import re

_PLACEHOLDER_RE = re.compile(
    r"^(?:changeme|placeholder|example|dummy|sample|replace[_-]?me|your[_-]?.*|"
    r"todo|tbd|none|null|redacted|[*xX0]+)$",
    re.IGNORECASE,
)

SECRET_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "secrets.private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
        "Private key material detected.",
    ),
    (
        "secrets.aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "Potential AWS Access Key ID detected.",
    ),
    (
        "secrets.github_token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b"),
        "Potential GitHub personal/app token detected.",
    ),
    (
        "secrets.google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
        "Potential Google API key detected.",
    ),
    (
        "secrets.stripe_key",
        re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}\b"),
        "Potential Stripe API key detected.",
    ),
    (
        "secrets.slack_token",
        re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
        "Potential Slack token detected.",
    ),
    (
        "secrets.bearer_jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "Potential JWT/Bearer token detected.",
    ),
    (
        "secrets.buildconfig_key",
        re.compile(
            r"""buildConfigField\s*\(?\s*["']String["']\s*,\s*["'][A-Z0-9_]*"""
            r"""(?:KEY|SECRET|TOKEN|PASSWORD|AUTH)[A-Z0-9_]*["']\s*,\s*["']\\?"?"""
            r"""([^"'\n]+?)\\?"?["']""",
            re.IGNORECASE,
        ),
        "Potential hardcoded BuildConfig secret or API key.",
    ),
    (
        "secrets.hardcoded_credential",
        re.compile(
            r"""(?:api[_-]?key|secret(?:_?key)?|password|passwd|pwd|token|bearer|"""
            r"""auth[_-]?token|client[_-]?secret|private[_-]?key)"""
            r"""\s*(?::\s*[A-Za-z0-9_<>\.?]+)?\s*=\s*["']([^"'\n]{8,})["']""",
            re.IGNORECASE,
        ),
        "Potential hardcoded secret or credential.",
    ),
]


def _is_benign_placeholder(value: str) -> bool:
    v = value.strip()
    if not v or len(v) < 8:
        return True
    if v.startswith(("${", "$")) or (v.startswith("<") and v.endswith(">")):
        return True
    return bool(_PLACEHOLDER_RE.match(v))


def scan_line_for_secrets(line: str) -> list[tuple[str, str]]:
    """Return list of (rule_id, message) for secrets detected in line without logging values."""
    hits: list[tuple[str, str]] = []
    for rule_id, pat, msg in SECRET_RULES:
        m = pat.search(line)
        if not m:
            continue
        if m.lastindex and m.lastindex >= 1 and _is_benign_placeholder(m.group(1)):
            continue
        hits.append((rule_id, msg))
    return hits
