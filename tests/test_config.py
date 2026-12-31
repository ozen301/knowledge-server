"""Tests for explicit, safely validated server configuration."""

from pathlib import Path

import pytest

from knowledge_server.config import ConfigurationError, load_config


def test_root_must_be_explicit_absolute_readable_directory(tmp_path: Path) -> None:
    """Startup does not infer a root from its working directory."""
    with pytest.raises(ConfigurationError) as missing:
        load_config({})
    assert str(tmp_path) not in str(missing.value)

    with pytest.raises(ConfigurationError):
        load_config({"KNOWLEDGE_ROOT": "relative"})
    with pytest.raises(ConfigurationError):
        load_config({"KNOWLEDGE_ROOT": "\x00not-a-path"})
    with pytest.raises(ConfigurationError):
        load_config({"KNOWLEDGE_ROOT": f"{tmp_path}\x00not-a-path"})
    with pytest.raises(ConfigurationError):
        load_config({"KNOWLEDGE_ROOT": ""})
    with pytest.raises(ConfigurationError):
        load_config({"KNOWLEDGE_ROOT": str(tmp_path / "missing")})
    root_file = tmp_path / "root-file"
    root_file.write_text("not a directory", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_config({"KNOWLEDGE_ROOT": str(root_file)})

    config = load_config({"KNOWLEDGE_ROOT": str(tmp_path)})
    assert config.root == tmp_path.resolve()


def test_root_access_failure_has_no_filesystem_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup uses a testable read/search check even for privileged runners."""
    monkeypatch.setattr("knowledge_server.config.os.access", lambda *_: False)
    with pytest.raises(ConfigurationError) as error:
        load_config({"KNOWLEDGE_ROOT": str(tmp_path)})
    assert str(tmp_path) not in str(error.value)


def test_root_metadata_failure_is_a_safe_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Root metadata errors never escape startup with their OS detail."""

    def deny_directory(_: Path) -> bool:
        raise PermissionError(f"private {tmp_path}")

    monkeypatch.setattr(Path, "is_dir", deny_directory)
    with pytest.raises(ConfigurationError) as error:
        load_config({"KNOWLEDGE_ROOT": str(tmp_path)})
    assert "private" not in str(error.value)
    assert str(tmp_path) not in str(error.value)


def test_root_symlink_resolves_at_startup(tmp_path: Path) -> None:
    """A controlled root symlink is resolved once before request handling."""
    link = tmp_path.parent / f"{tmp_path.name}-link"
    link.symlink_to(tmp_path, target_is_directory=True)
    assert load_config({"KNOWLEDGE_ROOT": str(link)}).root == tmp_path.resolve()


def test_private_embedding_paths(tmp_path: Path) -> None:
    """Resolve optional model and cache paths without creating them."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / ".git").mkdir()
    env = {"KNOWLEDGE_ROOT": str(root)}
    assert load_config(env).model_dir is load_config(env).cache_dir is None
    model = tmp_path / "model"
    cache = tmp_path / "cache"
    link = tmp_path / "alias"
    link.symlink_to(tmp_path, target_is_directory=True)
    config = load_config(
        env
        | {
            "KNOWLEDGE_MODEL_DIR": str(link / "model"),
            "KNOWLEDGE_CACHE_DIR": str(cache),
        }
    )
    assert (config.model_dir, config.cache_dir) == (model, cache)
    assert not model.exists() and not cache.exists()


def test_reject_overlapping_embedding_paths(tmp_path: Path) -> None:
    """Protect the entire checkout even when only a subtree is visible."""
    checkout = tmp_path / "checkout"
    root = checkout / "notes"
    root.mkdir(parents=True)
    (checkout / ".git").mkdir()
    model = tmp_path / "model"
    alias = tmp_path / "alias"
    alias.symlink_to(checkout)
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    file = tmp_path / "file"
    file.touch()
    env = {"KNOWLEDGE_ROOT": str(root), "KNOWLEDGE_MODEL_DIR": str(model)}
    with pytest.raises(ConfigurationError):
        load_config(env)
    for cache in (
        "",
        "relative",
        "bad\x00path",
        model,
        model / "child",
        root,
        alias / "other",
        tmp_path,
        file,
        file / "child",
        loop,
        Path(__file__).parent / "cache",
    ):
        with pytest.raises(ConfigurationError) as error:
            load_config(env | {"KNOWLEDGE_CACHE_DIR": str(cache)})
        assert str(tmp_path) not in str(error.value)


def test_installed_project_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-editable HTTP installs keep their virtual environment under the project."""
    project = tmp_path / "project"
    installed = (
        project / ".venv/lib/python3.14/site-packages/knowledge_server/config.py"
    )
    installed.parent.mkdir(parents=True)
    (project / "pyproject.toml").touch()
    monkeypatch.setattr("knowledge_server.config.__file__", str(installed))
    root = tmp_path / "vault"
    root.mkdir()
    (root / ".git").mkdir()
    env = {
        "KNOWLEDGE_ROOT": str(root),
        "KNOWLEDGE_MODEL_DIR": str(tmp_path / "model"),
        "KNOWLEDGE_CACHE_DIR": str(project / "cache"),
    }
    with pytest.raises(ConfigurationError):
        load_config(env)
