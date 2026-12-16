"""Secrets live in Windows Credential Manager (via keyring), never in files."""

import getpass
import os

import keyring
from keyring.errors import NoKeyringError, PasswordDeleteError

SERVICE = "windowseat"
MAX_LEN = 1200  # Credential Manager holds about this many characters per entry


def save(account: str, field: str, value: str) -> None:
    value = value.strip()
    if not value:
        raise ValueError("Empty value, nothing saved.")
    if len(value) > MAX_LEN:
        raise ValueError(
            f"{field} is {len(value):,} characters; Credential Manager holds about "
            f"{MAX_LEN:,}. Use the platform's own login instead.")
    keyring.set_password(SERVICE, f"{account}/{field}", value)


def add(account: str, field: str) -> None:
    """Ask for a secret without echoing it, then save it."""
    try:
        save(account, field, getpass.getpass(f"{account} {field}: "))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def remove(account: str, field: str) -> None:
    try:
        keyring.delete_password(SERVICE, f"{account}/{field}")
    except PasswordDeleteError:
        pass  # already gone


def get(account: str, field: str, env: str | None = None) -> str | None:
    """Credential Manager first, then the environment variable."""
    return _read(account, field) or (os.getenv(env) if env else None)


def saved(account: str, field: str) -> bool:
    """True if Credential Manager holds this field (ignores environment variables)."""
    return _read(account, field) is not None


def _read(account: str, field: str) -> str | None:
    """No key store (only possible off Windows): behave as empty, never fall back to a file."""
    try:
        return keyring.get_password(SERVICE, f"{account}/{field}")
    except NoKeyringError:
        return None
