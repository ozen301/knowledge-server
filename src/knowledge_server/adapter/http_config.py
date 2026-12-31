"""Validated HTTP settings and the explicit HTTP launch configuration."""

import os
import re
import tomllib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from knowledge_server.config import ConfigurationError, load_config

_DOMAIN = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\Z"
)
_TEAM = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com\Z")
# Git matches the credential helper's scope after normalizing the URL, so an
# HTTPS vault remote may use only characters and paths that it keeps.
_HTTPS_REMOTE = re.compile(
    r"https://(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]*)?"
    r"(?:/[A-Za-z0-9._~-]+)+/?"
)


def _text(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and len(value) <= 1024
        and all(ord(char) >= 33 and ord(char) != 127 for char in value)
    )


def _origin(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme in {"http", "https"}
            and parsed.netloc != ""
            and parsed.hostname is not None
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and parsed.port != 0
            and _text(value)
            and "*" not in value
        )
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class HTTPConfig:
    """Settings for the HTTP gate and the owner assertion check.

    Creating an instance validates every field.

    Attributes:
        team_domain: The Cloudflare Zero Trust team domain, such as
            `myteam.cloudflareaccess.com`, without a scheme. It determines the
            trusted issuer and the signing-key URL.
        audience: The Access application's AUD tag, which identifies the
            application an assertion was issued for; the assertion's `aud`
            claim must contain it.
        owner_subject: The vault owner's Cloudflare user ID, verified
            privately; the assertion's signed `sub` claim must equal it.
        public_host: The public MCP hostname, such as `mcp.example.com`,
            without a scheme or port.
        port: The port of the listener on `127.0.0.1`.
        allowed_origins: Exact `Origin` header values to accept, such as
            `https://example.com`. A request without `Origin` passes this
            check; with no values, any request that sends `Origin` fails it.
    """

    team_domain: str
    audience: str
    owner_subject: str
    public_host: str
    port: int = 8000
    allowed_origins: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Reject unusable or unsafe values before an application can start.

        Raises:
            ConfigurationError: If any configuration field is invalid.
        """
        if (
            not all(
                _text(value)
                for value in (
                    self.team_domain,
                    self.audience,
                    self.owner_subject,
                    self.public_host,
                )
            )
            or not _TEAM.fullmatch(self.team_domain)
            or not _DOMAIN.fullmatch(self.public_host)
            or len(self.public_host) > 253
            or "." not in self.public_host
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
            or not isinstance(self.allowed_origins, tuple)
            or not all(
                isinstance(value, str) and _origin(value)
                for value in self.allowed_origins
            )
        ):
            raise ConfigurationError("HTTP configuration is invalid.")

    @property
    def issuer(self) -> str:
        """Return the exact trusted assertion issuer.

        Returns:
            `https://` followed by `team_domain`, with no trailing slash. The
            assertion's `iss` claim must equal it.
        """
        return f"https://{self.team_domain}"

    @property
    def jwks_url(self) -> str:
        """Return the only URL from which signing keys are fetched.

        Returns:
            `<issuer>/cdn-cgi/access/certs`, where Cloudflare publishes the
            team's public signing keys.
        """
        return f"{self.issuer}/cdn-cgi/access/certs"

    @property
    def allowed_hosts(self) -> tuple[str, ...]:
        """Return the exact public and loopback Host values.

        Returns:
            The public hostname, with or without port 443, and `127.0.0.1`
            and `localhost`, with or without the listener port.
        """
        return (
            self.public_host,
            f"{self.public_host}:443",
            "127.0.0.1",
            "localhost",
            f"127.0.0.1:{self.port}",
            f"localhost:{self.port}",
        )


type LaunchMode = Literal["synthetic", "vault"]
_MODES: tuple[LaunchMode, ...] = ("synthetic", "vault")


def _vault_remote(value: object) -> bool:
    if not isinstance(value, str) or any(
        char.isspace() or unicodedata.category(char) == "Cc" for char in value
    ):
        return False
    if value.startswith("/"):
        return True
    # SSH needs a user name. HTTPS takes it from the credential file instead:
    # with a user name in the URL, Git cannot use the credential helper.
    if not (
        re.fullmatch(
            r"ssh://[^:/@?#]+@(?:\[[^\[\]]+\]|[^:/@?#]+)(?::[0-9]*)?/[^?#]+", value
        )
        or _HTTPS_REMOTE.fullmatch(value)
    ):
        return False
    try:
        parsed = urlsplit(value)
        return (
            (
                parsed.scheme == "https"
                or (bool(parsed.username) and ":" not in parsed.username)
            )
            and parsed.password is None
            and bool(parsed.hostname)
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class LaunchConfig:
    """An explicitly selected launch mode, root, and HTTP settings.

    Attributes:
        mode: `synthetic` for the invented sample notes, or `vault` for a real
            local vault checkout or one subtree of it. The launcher applies
            the mode's startup check to `root`.
        root: Resolved absolute path to the directory that the tools expose.
        model_dir: Optional local Granite directory.
        cache_dir: Optional private cache directory for this root.
        http: The validated transport and authorization settings.
        vault_remote: SSH or HTTPS URL or absolute path of the vault remote;
            enables proposal tools and is valid only in vault mode.
    """

    mode: LaunchMode
    root: Path
    http: HTTPConfig
    vault_remote: str | None = None
    model_dir: Path | None = None
    cache_dir: Path | None = None


def load_launch_config(path: Path) -> LaunchConfig:
    """Load the HTTP launch settings from one explicit TOML file.

    The file must set `mode` to `"synthetic"` or `"vault"`, `root`, and the
    required `HTTPConfig` fields; unknown fields are rejected, and no mode is
    assumed. The optional `vault_remote`, an SSH URL with a user name, an
    HTTPS URL without one, or an absolute path, enables proposal tools and is
    valid only in `vault` mode.
    `KNOWLEDGE_ROOT` and `.env` files are not read, but `root`
    passes the same validation as `KNOWLEDGE_ROOT`.

    Args:
        path: Absolute path to a private configuration file of at most 16 KiB.

    Returns:
        Validated settings; the caller must also apply the mode's root check.

    Raises:
        ConfigurationError: If the file or any setting is invalid.
    """
    try:
        if not path.is_absolute():
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(16385)
        if len(raw) > 16384:
            raise ValueError
        values = tomllib.loads(raw.decode("utf-8"))
        mode = values.pop("mode", None)
        if mode not in _MODES:
            raise ValueError
        root_value = values.pop("root")
        if not isinstance(root_value, str):
            raise TypeError
        settings = {"KNOWLEDGE_ROOT": root_value}
        for key in ("model_dir", "cache_dir"):
            if key in values:
                value = values.pop(key)
                if not isinstance(value, str):
                    raise TypeError
                settings[f"KNOWLEDGE_{key.upper()}"] = value
        if state := os.environ.get("STATE_DIRECTORY"):
            settings["STATE_DIRECTORY"] = state
        config = load_config(settings)
        origins = values.pop("allowed_origins", [])
        if not isinstance(origins, list):
            raise TypeError
        vault_remote = values.pop("vault_remote", None)
        if vault_remote is not None and (
            mode != "vault" or not _vault_remote(vault_remote)
        ):
            raise ValueError
        http = HTTPConfig(**values, allowed_origins=tuple(origins))
        return LaunchConfig(
            mode, config.root, http, vault_remote, config.model_dir, config.cache_dir
        )
    except OSError, ValueError, TypeError, KeyError, ConfigurationError:
        raise ConfigurationError("HTTP configuration is invalid.") from None
