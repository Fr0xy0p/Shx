"""Secret and credential leak detection and masking engine."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass
class DetectedSecret:
    """Represents a sensitive credential or high-entropy secret found in a command."""

    raw_secret: str
    secret_type: str
    placeholder: str = ""
    masked_display: str = ""
    start: int = 0
    end: int = 0


# Well-known API token and credential signatures
SECRET_PATTERNS = [
    ("Anthropic API Key", re.compile(r"\b(sk-ant-[a-zA-Z0-9_\-]{20,})\b")),
    ("OpenAI API Key", re.compile(r"\b(sk-(?:proj-)?[a-zA-Z0-9_\-]{20,})\b")),
    ("Google Gemini / API Key", re.compile(r"\b(AIza[0-9A-Za-z\-_]{35})\b")),
    ("AWS Access Key ID", re.compile(r"\b((?:A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16})\b")),
    (
        "AWS Secret Access Key",
        re.compile(r"(?i)aws_secret_access_key\s*[:=]\s*['\"]?([a-zA-Z0-9/+=]{40})['\"]?"),
    ),
    (
        "GitHub Token",
        re.compile(r"\b((?:ghp|gho|ghu|ghs|ghr)_[a-zA-Z0-9]{36}|github_pat_[a-zA-Z0-9_]{82})\b"),
    ),
    ("GitLab Token", re.compile(r"\b(glpat-[a-zA-Z0-9\-_]{20,})\b")),
    ("Stripe API Key", re.compile(r"\b((?:sk|rk)_(?:live|test)_[0-9a-zA-Z]{24,})\b")),
    ("Slack Token", re.compile(r"\b(xox[baprs]-[0-9a-zA-Z]{10,48})\b")),
    (
        "Discord Bot Token",
        re.compile(r"\b([MNO][a-zA-Z\d_-]{23,25}\.[a-zA-Z\d_-]{6}\.[a-zA-Z\d_-]{27})\b"),
    ),
    (
        "Private Key",
        re.compile(r"(-----BEGIN (?:[A-Z0-9_-]+ )?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z0-9_-]+ )?PRIVATE KEY-----)"),
    ),
    (
        "Bearer / Auth Token",
        re.compile(r"(?i)\b(?:bearer|token)\s+([a-zA-Z0-9_\-\.]{25,})\b"),
    ),
    (
        "Generic API Secret Assignment",
        re.compile(r"(?i)(?:api_?key|secret|password|access_?token)\s*[:=]\s*['\"]?([a-zA-Z0-9_\-\.]{20,})['\"]?"),
    ),
]


def calculate_shannon_entropy(s: str) -> float:
    """Calculate the Shannon entropy of a string."""
    if not s:
        return 0.0
    counts = Counter(s)
    total = len(s)
    return -sum((cnt / total) * math.log2(cnt / total) for cnt in counts.values())


def obscure_secret(secret: str) -> str:
    """Return a masked representation for display (e.g. sk-ant-***9481)."""
    clean = secret.strip()
    if len(clean) <= 8:
        return "***"
    prefix_len = min(6, len(clean) // 3)
    suffix_len = min(4, len(clean) // 4)
    return f"{clean[:prefix_len]}...***...{clean[-suffix_len:]}"


def detect_secrets(command: str) -> List[DetectedSecret]:
    """Scan a command string for known credential patterns and high-entropy secrets."""
    if not command or not command.strip():
        return []

    detected: List[DetectedSecret] = []
    seen_spans: List[Tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in seen_spans)

    # 1. Signature-based scanning
    for secret_type, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(command):
            # Capture group 1 if present, else full match
            raw = match.group(1) if match.groups() else match.group(0)
            start, end = match.span(1) if match.groups() else match.span(0)

            if _overlaps(start, end):
                continue

            seen_spans.append((start, end))
            detected.append(
                DetectedSecret(
                    raw_secret=raw,
                    secret_type=secret_type,
                    masked_display=obscure_secret(raw),
                    start=start,
                    end=end,
                )
            )

    # 2. High-entropy token scanning for uncaught tokens
    # Find word-like tokens >= 24 chars with mixed case / numbers
    entropy_pattern = re.compile(r"\b([a-zA-Z0-9_\-]{24,})\b")
    for match in entropy_pattern.finditer(command):
        start, end = match.span(1)
        if _overlaps(start, end):
            continue

        raw = match.group(1)
        # Avoid common safe flags, hashes, or URLs
        if "/" in raw or raw.startswith("http") or raw.startswith("--"):
            continue

        entropy = calculate_shannon_entropy(raw)
        has_upper = any(c.isupper() for c in raw)
        has_lower = any(c.islower() for c in raw)
        has_digit = any(c.isdigit() for c in raw)

        # If high entropy and mixed character types
        if entropy >= 3.8 and ((has_upper and has_lower) or (has_digit and (has_upper or has_lower))):
            seen_spans.append((start, end))
            detected.append(
                DetectedSecret(
                    raw_secret=raw,
                    secret_type="High-Entropy Credential",
                    masked_display=obscure_secret(raw),
                    start=start,
                    end=end,
                )
            )

    # Assign placeholder variable names (e.g. SHX_SECRET_1, SHX_SECRET_2)
    for idx, s in enumerate(detected, 1):
        s.placeholder = f"SHX_SECRET_{idx}"

    return detected


def mask_secrets(
    command: str,
    secrets: Optional[List[DetectedSecret]] = None,
) -> Tuple[str, Dict[str, str]]:
    """
    Replace raw secrets in the command with environment variable placeholders.

    Returns:
        (masked_command, env_var_mapping)
        e.g. ('curl -H "Authorization: Bearer $SHX_SECRET_1"', {"SHX_SECRET_1": "sk-ant-..."})
    """
    secret_list = secrets if secrets is not None else detect_secrets(command)
    if not secret_list:
        return command, {}

    env_mapping: Dict[str, str] = {}
    # Sort reverse by start position so replacements don't invalidate subsequent offsets
    sorted_secrets = sorted(secret_list, key=lambda s: s.start, reverse=True)

    result_cmd = command

    for s in sorted_secrets:
        var_name = s.placeholder
        env_mapping[var_name] = s.raw_secret

        start = s.start
        end = s.end

        # Check if the secret is enclosed within single quotes in the command
        prefix = result_cmd[:start]
        single_quotes_before = prefix.count("'") - prefix.count(r"\'")

        # In shell, if inside single quotes ('...'), we must break out: '...'"$VAR"'...'
        if single_quotes_before % 2 == 1:
            replacement = f"'\"${var_name}\"'"
        else:
            replacement = f"${var_name}"

        result_cmd = result_cmd[:start] + replacement + result_cmd[end:]

    return result_cmd, env_mapping
