"""Finds things that look like credentials, before text is committed, remembered or logged."""

from __future__ import annotations

import re

_PATTERNS = {
    "Anthropic key": r"sk-ant-[A-Za-z0-9_\-]{20,}",
    "NVIDIA key": r"\bnvapi-[A-Za-z0-9_\-]{20,}",
    "OpenRouter key": r"sk-or-[A-Za-z0-9_\-]{20,}",
    "OpenAI key": r"sk-(?:proj-)?[A-Za-z0-9_\-]{32,}",
    "GitHub token": r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})",
    "AWS access key": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "Google key": r"\b(?:AIza[A-Za-z0-9_\-]{35}|AQ\.[A-Za-z0-9_\-]{30,})",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",
    "Stripe key": r"\b[rs]k_live_[A-Za-z0-9]{20,}",
    "private key": r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----",
    "JSON web token": r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",
}
_COMPILED = {name: re.compile(pattern) for name, pattern in _PATTERNS.items()}


def find_secrets(text: str) -> list[tuple[str, int]]:
    """(kind, line number) for each hit. The value itself is never returned."""
    return [
        (name, text.count("\n", 0, match.start()) + 1)
        for name, pattern in _COMPILED.items()
        for match in pattern.finditer(text)
    ]


def redact(text: str) -> str:
    for name, pattern in _COMPILED.items():
        text = pattern.sub(f"[{name} removed]", text)
    return text
