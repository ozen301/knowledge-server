"""Checks for the command that refreshes a stdio installation's cache."""

from pathlib import Path

import pytest
from fake_granite import FakeGranite

from knowledge_server import refresh
from knowledge_server.core import vector_cache
from knowledge_server.core.vector_cache import CACHE_FILENAME


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Configure an invented root and a private cache directory."""
    root = tmp_path / "vault"
    (root / ".git").mkdir(parents=True)
    (root / "Private.md").write_text("one\n")
    monkeypatch.setenv("KNOWLEDGE_ROOT", str(root))
    monkeypatch.setenv("KNOWLEDGE_MODEL_DIR", str(tmp_path / "model"))
    monkeypatch.setenv("KNOWLEDGE_CACHE_DIR", str(tmp_path / "cache"))
    return root


def test_reports_counts(
    root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Build the cache, then report that nothing is left to compute."""
    monkeypatch.setattr(vector_cache, "Granite", lambda model_dir: FakeGranite())
    assert refresh.main() == 0
    assert refresh.main() == 0
    assert capsys.readouterr().out.splitlines() == [
        "Vectors computed: 1, reused: 0",
        "Vectors computed: 0, reused: 1",
    ]
    assert (tmp_path / "cache" / CACHE_FILENAME).is_file()


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("model", "A pinned embedding asset is missing or unreadable."),
        ("settings", "Set KNOWLEDGE_MODEL_DIR and KNOWLEDGE_CACHE_DIR."),
        ("root", "KNOWLEDGE_ROOT must name an absolute readable directory."),
    ],
)
def test_failures_are_safe(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    problem: str,
    message: str,
) -> None:
    """Exit with status 1 and a fixed message without paths or note names."""
    if problem == "settings":
        monkeypatch.delenv("KNOWLEDGE_MODEL_DIR")
        monkeypatch.delenv("KNOWLEDGE_CACHE_DIR")
    elif problem == "root":
        monkeypatch.delenv("KNOWLEDGE_ROOT")
    assert refresh.main() == 1
    assert capsys.readouterr().out == ""
    assert [record.getMessage() for record in caplog.records] == [message]
