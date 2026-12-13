"""Account registry. Loads non-secret config from accounts.toml; resolves each
account's password from the environment at runtime (export it, use direnv, a
secrets manager like 1Password's `op run`, whatever fits your setup)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# accounts.toml at the project root of a clone (src/imap_mcp/accounts.py -> two
# parents up). Installed (uvx, pip), this points inside the install and never
# exists, so the user config below is used instead.
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "accounts.toml"


def user_config_path() -> Path:
    """$XDG_CONFIG_HOME/imap-mcp/accounts.toml, ~/.config by default (a
    relative XDG_CONFIG_HOME is ignored, as the XDG spec says)."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or "").expanduser()
    if not base.is_absolute():
        base = Path.home() / ".config"
    return base / "imap-mcp" / "accounts.toml"


def _default_paths() -> list[Path]:
    """Where the config is looked for without IMAP_MCP_ACCOUNTS, in order."""
    return [DEFAULT_CONFIG_PATH, user_config_path()]


def config_path() -> Path:
    """The config file: $IMAP_MCP_ACCOUNTS if set, else accounts.toml in the
    clone when running from one, else the user config path."""
    override = os.environ.get("IMAP_MCP_ACCOUNTS")
    if override:
        return Path(override).expanduser()
    paths = _default_paths()
    return next((p for p in paths if p.exists()), paths[-1])


@dataclass(frozen=True)
class Account:
    key: str
    label: str
    email: str
    host: str
    port: int
    password_env: str
    enabled: bool

    def password(self) -> str | None:
        """Password from the named env var, or None if unset/empty."""
        return os.environ.get(self.password_env) or None


@lru_cache(maxsize=1)
def _load() -> dict[str, Account]:
    path = config_path()
    if not path.exists():
        if os.environ.get("IMAP_MCP_ACCOUNTS"):
            where = f"IMAP_MCP_ACCOUNTS points at {path}, which does not exist"
        else:
            where = "no account config at " + " or ".join(str(p) for p in _default_paths())
        raise FileNotFoundError(
            f"{where}. Copy accounts.example.toml from the imap-mcp repository"
            f" to {path} and fill in your accounts, or set IMAP_MCP_ACCOUNTS to"
            " the absolute path of your accounts.toml"
        )
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    out: dict[str, Account] = {}
    for a in raw.get("account", []):
        acct = Account(
            key=a["key"],
            label=a.get("label", a["email"]),
            email=a["email"],
            host=a["host"],
            port=int(a.get("port", 993)),
            password_env=a["password_env"],
            enabled=bool(a.get("enabled", True)),
        )
        out[acct.key] = acct
    return out


def all_accounts() -> list[Account]:
    return list(_load().values())


def enabled_accounts() -> list[Account]:
    return [a for a in all_accounts() if a.enabled]


def get_account(key: str) -> Account:
    accts = _load()
    if key not in accts:
        raise KeyError(f"unknown account {key!r}; known: {', '.join(accts)}")
    return accts[key]
