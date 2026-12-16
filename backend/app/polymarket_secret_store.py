from __future__ import annotations

import os
from pathlib import Path
from typing import Final

# The owner signer is loaded only as an encrypted systemd credential.
# CLOB API credentials remain separately encrypted in polymarket-auth.enc.
# Session Keys, Builder Keys and Relayer API keys are not used by this integration.
CREDENTIAL_NAMES: Final[tuple[str, ...]] = ("polymarket-owner-private-key",)


def _credentials_directory() -> Path | None:
    raw = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if not raw:
        return None
    try:
        directory = Path(raw)
        if not directory.is_dir():
            return None
        return directory.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def read_credential(name: str) -> str | None:
    """Read the allow-listed systemd owner credential; never fall back to env or disk paths."""
    if name not in CREDENTIAL_NAMES:
        return None
    directory = _credentials_directory()
    if directory is None:
        return None
    try:
        candidate = directory / name
        if candidate.is_symlink() or candidate.parent.resolve(strict=True) != directory:
            return None
        if not candidate.is_file():
            return None
        value = candidate.read_text(encoding="utf-8").rstrip("\r\n")
        return value if value else None
    except (OSError, UnicodeError, RuntimeError):
        return None


def credential_status() -> dict:
    """Return presence-only metadata. Secret material is never returned."""
    present = {name: read_credential(name) is not None for name in CREDENTIAL_NAMES}
    return {
        "provider": "systemd_credentials",
        "available": bool(_credentials_directory()),
        "credentials": present,
        "configured_count": sum(present.values()),
        "required_count": len(CREDENTIAL_NAMES),
    }
