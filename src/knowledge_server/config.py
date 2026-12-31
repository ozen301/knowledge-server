"""Explicit configuration for the local knowledge-vault root."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class ConfigurationError(Exception):
    """A safe startup error for missing or unusable configuration."""


@dataclass(frozen=True, slots=True)
class Config:
    """Server configuration, fixed for the lifetime of the process.

    Attributes:
        root: The vault root, an absolute path with symlinks resolved.
        model_dir: Private directory for pinned Granite files, if configured.
        cache_dir: Private vector cache directory for this root, if configured.
    """

    root: Path
    model_dir: Path | None = None
    cache_dir: Path | None = None


def load_config(environment: Mapping[str, str] | None = None) -> Config:
    """Load the vault root and optional local embedding directories.

    Args:
        environment: Variables to read instead of the process environment.
            Tests pass a mapping so they never depend on the shell.

    Returns:
        The configuration with the resolved root.

    Raises:
        ConfigurationError: If `KNOWLEDGE_ROOT` is missing or empty, is not an
            absolute path, or does not name an existing directory that the
            process can read and enter, or the embedding paths are invalid.
    """
    source = os.environ if environment is None else environment
    raw_root = source.get("KNOWLEDGE_ROOT")
    if not raw_root:
        raise ConfigurationError(
            "KNOWLEDGE_ROOT must name an absolute readable directory."
        )
    supplied_root = Path(raw_root)
    if not supplied_root.is_absolute():
        raise ConfigurationError(
            "KNOWLEDGE_ROOT must name an absolute readable directory."
        )
    try:
        root = supplied_root.resolve(strict=True)
    except OSError, ValueError:
        raise ConfigurationError(
            "KNOWLEDGE_ROOT must name an existing readable directory."
        ) from None
    try:
        usable_root = root.is_dir() and os.access(root, os.R_OK | os.X_OK)
    except OSError:
        usable_root = False
    if not usable_root:
        raise ConfigurationError(
            "KNOWLEDGE_ROOT must name an existing readable directory."
        )
    model = source.get("KNOWLEDGE_MODEL_DIR")
    cache = source.get("KNOWLEDGE_CACHE_DIR")
    if model is None and cache is None:
        return Config(root=root)
    try:
        if not model or not cache:
            raise ValueError
        model_dir = _directory(model)
        cache_dir = _directory(cache)
        checkout = next(
            (parent for parent in (root, *root.parents) if (parent / ".git").exists()),
            root,
        )
        protected = [checkout]
        # HTTP installs the package inside the project's virtual environment.
        for parent in Path(__file__).resolve().parents:
            if (parent / "pyproject.toml").is_file():
                protected.append(parent)
                break
        if state := source.get("STATE_DIRECTORY"):
            protected.append((Path(state) / "vault.git").resolve())
        for directory in (model_dir, cache_dir):
            if any(
                directory.is_relative_to(other) or other.is_relative_to(directory)
                for other in protected
            ):
                raise ValueError
            protected.append(directory)
    except OSError, ValueError:
        raise ConfigurationError(
            "Configure separate absolute model and cache directories outside the project, vault and proposal repository."
        ) from None
    return Config(root, model_dir, cache_dir)


def _directory(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError
    path = Path(os.path.realpath(path, strict=os.path.ALLOW_MISSING))
    if path.exists() and not path.is_dir():
        raise ValueError
    return path
