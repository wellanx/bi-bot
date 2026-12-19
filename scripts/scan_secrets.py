#!/usr/bin/env python3
"""Static secret scanner for CI and local pre-commit checks (T-08.2, NFR-006, TR-05).

Scans tracked repository text files for leaked Telegram bot tokens, private keys,
hardcoded database credentials, and high-risk secret assignments.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("telegram_bot_token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "hardcoded_secret_assignment",
        re.compile(
            r"""(?i)\b(?:jwt_secret|app_aead_key_b64|telegram_bot_token|webhook_secret)\s*=\s*["'][A-Za-z0-9+/=_-]{24,}["']"""
        ),
    ),
)

SKIP_PATHS = {".env.example", "scripts/scan_secrets.py"}
SKIP_PREFIXES = ("tests/",)


def list_tracked_files() -> list[Path]:
    res = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [ROOT / line.strip() for line in res.stdout.splitlines() if line.strip()]


def scan_repository(files: list[Path] | None = None) -> list[str]:
    findings: list[str] = []
    targets = files if files is not None else list_tracked_files()
    for path in targets:
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if rel in SKIP_PATHS or any(rel.startswith(p) for p in SKIP_PREFIXES):
            continue
        if rel.endswith(".env") or rel.startswith("secrets/"):
            findings.append(f"{rel}: forbidden secret file tracked in git")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for name, regex in PATTERNS:
                if regex.search(line):
                    findings.append(f"{rel}:{lineno}: potential {name}")
    return findings


def main() -> int:
    findings = scan_repository()
    if findings:
        print("Secret scan FAILED:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("Secret scan OK: 0 leaks detected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
