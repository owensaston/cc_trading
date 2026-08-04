"""Provenance capture for reproducible experiment records."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from quant.version import __version__

_PACKAGE_ROOT = Path(__file__).resolve().parent


def git_sha() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=5,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def producer_code_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT.parent).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def environment_lock_sha256(*, engine_version: str, git_sha_value: str, code_hash: str) -> str:
    payload = {
        "engine_version": engine_version,
        "producer_git_sha": git_sha_value,
        "producer_code_hash": code_hash,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def capture() -> dict[str, str]:
    git = git_sha()
    code = producer_code_hash()
    return {
        "engine_version": __version__,
        "producer_git_sha": git,
        "producer_code_hash": code,
        "environment_lock_sha256": environment_lock_sha256(
            engine_version=__version__, git_sha_value=git, code_hash=code
        ),
    }
