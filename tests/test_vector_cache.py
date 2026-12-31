"""Checks for reuse, privacy and publication of the passage vector cache."""

import fcntl
import os
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from fake_granite import FakeGranite, fake_embeddings
from numpy.typing import NDArray

from knowledge_server.core import vector_cache
from knowledge_server.core.embedding_inputs import EmbeddingError
from knowledge_server.core.limits import Limits
from knowledge_server.core.models import DomainErrorCode, KnowledgeError
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.vector_cache import (
    CACHE_FILENAME,
    RefreshResult,
    VectorCache,
    VectorCacheError,
    refresh_cache,
)


class _Setup:
    """An invented root with a refreshable cache and a recording model."""

    def __init__(self, directory: Path) -> None:
        self.root = directory / "vault"
        self.root.mkdir()
        self.cache = directory / "private" / "cache"
        self.file = self.cache / CACHE_FILENAME
        self.model = FakeGranite()

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def refresh(
        self, *, root: Path | None = None, limits: Limits | None = None
    ) -> RefreshResult:
        self.model.passages.clear()
        return refresh_cache(
            PathPolicy(root or self.root),
            fake_embeddings(self.cache, self.model),
            limits or Limits(),
        )

    def rows(self) -> dict[str, bytes]:
        connection = sqlite3.connect(self.file)
        try:
            return dict(connection.execute("SELECT key, vector FROM vectors"))
        finally:
            connection.close()


@pytest.fixture
def setup(tmp_path: Path) -> _Setup:
    """Start with two notes and no cache."""
    setup = _Setup(tmp_path)
    setup.write("one.md", "# One\n## Part\nred\n## Other\nblue\n")
    setup.write("two.md", "green\n")
    return setup


def _identity(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_ino, status.st_mtime_ns


def test_first_refresh_then_unchanged(setup: _Setup) -> None:
    """Create a private cache once and leave a current one untouched."""
    assert setup.refresh() == RefreshResult(computed=3, reused=0)
    assert stat.S_IMODE(setup.cache.stat().st_mode) == 0o700
    assert stat.S_IMODE(setup.file.stat().st_mode) == 0o600
    before = _identity(setup.file)
    assert setup.refresh() == RefreshResult(computed=0, reused=3)
    assert _identity(setup.file) == before
    assert [path.name for path in setup.cache.iterdir()] == [CACHE_FILENAME]


def test_reuse_by_exact_input(setup: _Setup) -> None:
    """Moves cost nothing, and an edit costs only the inputs that it changes."""
    setup.refresh()
    (setup.root / "two.md").rename(setup.root / "moved.md")
    assert setup.refresh() == RefreshResult(computed=0, reused=3)
    setup.write("moved.md", "yellow\n")
    assert setup.refresh() == RefreshResult(computed=1, reused=2)
    assert setup.model.passages == ["yellow"]
    # Both children of the changed parent include it in their input.
    setup.write("one.md", "# Renamed\n## Part\nred\n## Other\nblue\n")
    assert setup.refresh() == RefreshResult(computed=2, reused=1)
    assert len(setup.rows()) == 3


def test_shared_input_is_computed_once(setup: _Setup) -> None:
    """Identical notes share a vector, which outlives either of them."""
    copy = setup.write("copy.md", "green\n")
    assert setup.refresh() == RefreshResult(computed=3, reused=0)
    copy.unlink()
    assert setup.refresh() == RefreshResult(computed=0, reused=3)


@pytest.mark.parametrize("damage", ["short", "nan", "zero", "scaled", "text"])
def test_invalid_vector_is_replaced(setup: _Setup, damage: str) -> None:
    """Recompute one damaged vector and reuse the rest."""
    setup.refresh()
    before = setup.rows()
    key, vector = next(iter(before.items()))
    values: NDArray[np.float32] = np.frombuffer(vector, "<f4").copy()
    if damage == "nan":
        values[0] = np.nan
    values *= {"zero": 0, "scaled": 2}.get(damage, 1)
    broken: object = {"short": vector[:-4], "text": "x"}.get(damage, values.tobytes())
    connection = sqlite3.connect(setup.file)
    with connection:
        connection.execute("UPDATE vectors SET vector = ? WHERE key = ?", (broken, key))
    connection.close()
    assert setup.refresh() == RefreshResult(computed=1, reused=2)
    assert setup.rows() == before


@pytest.mark.parametrize("damage", ["fingerprint", "version", "garbage", "empty"])
def test_unusable_cache_is_rebuilt(setup: _Setup, damage: str) -> None:
    """Never reuse vectors from another configuration, format or a broken file."""
    setup.refresh()
    if damage == "fingerprint":
        setup.model = FakeGranite("b" * 64)
    elif damage == "version":
        connection = sqlite3.connect(setup.file)
        connection.execute("PRAGMA user_version = 99")
        connection.close()
    else:
        setup.file.write_bytes(b"not a database" * 500 if damage == "garbage" else b"")
    assert setup.refresh() == RefreshResult(computed=3, reused=0)
    assert setup.refresh() == RefreshResult(computed=0, reused=3)


def test_subtree_excludes_other_sources_and_private_text(
    setup: _Setup, caplog: pytest.LogCaptureFixture
) -> None:
    """Persist only vectors and hashes for the visible notes under the root."""
    setup.write("shared/Private title.md", "# Secretheading\nsecretbody\n")
    setup.write("shared/.hidden/note.md", "hiddenbody\n")
    setup.write("shared/.hidden.md", "hiddenbody\n")
    (setup.root / "shared/link.md").symlink_to(setup.root / "two.md")
    assert setup.refresh(root=setup.root / "shared") == RefreshResult(1, 0)
    assert setup.model.passages == ["# Secretheading\nsecretbody"]
    contents = setup.file.read_bytes().lower()
    for private in (b"secret", b"private", b"hidden", b"shared", b"vault"):
        assert private not in contents
    connection = sqlite3.connect(setup.file)
    tables = connection.execute("SELECT name FROM sqlite_schema").fetchall()
    connection.close()
    assert set(tables) == {("configuration",), ("vectors",)}
    assert not caplog.records


def test_narrowed_root_drops_vectors_and_staging(setup: _Setup) -> None:
    """The next refresh drops vectors and staged files from the wider scope."""
    setup.write("shared/note.md", "shared\n")
    setup.refresh()
    (setup.cache / "staging-old.sqlite3").write_bytes(b"abandoned")
    (setup.cache / "staging-export.json").write_bytes(b"unrelated")
    assert setup.refresh(root=setup.root / "shared") == RefreshResult(0, 1)
    assert len(setup.rows()) == 1
    assert {path.name for path in setup.cache.iterdir()} == {
        CACHE_FILENAME,
        "staging-export.json",
    }


def test_cache_lookup_can_be_stopped(setup: _Setup) -> None:
    """Check for cancellation between lookups, not only after all of them."""
    setup.refresh()
    checks = 0

    def checkpoint() -> None:
        nonlocal checks
        checks += 1
        if checks == 2:
            raise InterruptedError

    with VectorCache(setup.cache) as cache, pytest.raises(InterruptedError):
        cache.read(cache.keys(), checkpoint)
    assert checks == 2


def test_stable_skips_do_not_block_publication(setup: _Setup) -> None:
    """A note that stays invalid contributes nothing and blocks nothing."""
    (setup.root / "bad.md").write_bytes(b"\xff")
    assert setup.refresh() == RefreshResult(computed=3, reused=0)


def _on_passage(setup: _Setup, action: Callable[[], object]) -> None:
    """Act once while the model computes the next passage."""
    original = setup.model.embed_passage
    pending = [action]

    def embed(text: str) -> NDArray[np.float32]:
        if pending:
            pending.pop()()
        return original(text)

    setup.model.embed_passage = embed


@pytest.mark.parametrize("change", ["add", "edit", "delete", "recover", "hide"])
def test_changed_sources_discard_the_staged_file(setup: _Setup, change: str) -> None:
    """Keep the previous cache if anything readable or skipped changes."""
    bad = setup.root / "bad.md"
    bad.write_bytes(b"\xff")
    setup.refresh()
    before = _identity(setup.file)
    setup.write("two.md", "purple\n")
    actions: dict[str, Callable[[], object]] = {
        "add": lambda: setup.write("new.md", "new\n"),
        "edit": lambda: setup.write("one.md", "edited\n"),
        "delete": lambda: (setup.root / "one.md").unlink(),
        "recover": lambda: bad.write_text("recovered\n"),
        "hide": lambda: (setup.root / "one.md").rename(setup.root / ".one.md"),
    }
    _on_passage(setup, actions[change])
    with pytest.raises(VectorCacheError, match="changed"):
        setup.refresh()
    assert _identity(setup.file) == before
    assert [path.name for path in setup.cache.iterdir()] == [CACHE_FILENAME]
    setup.refresh()
    assert _identity(setup.file) != before
    if change == "recover":
        assert "recovered" in setup.model.passages


@pytest.mark.parametrize("failure", ["inference", "interrupt", "replace", "limit"])
def test_failure_keeps_the_previous_cache(
    setup: _Setup, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Publish nothing after a failed or interrupted step."""
    setup.refresh()
    before = setup.file.read_bytes()
    setup.write("two.md", "purple\n")
    limits = Limits()
    expected: type[BaseException] = EmbeddingError

    def fail(*_args: object) -> None:
        raise {"inference": EmbeddingError("failed"), "replace": OSError("private")}[
            failure
        ]

    if failure == "inference":
        _on_passage(setup, fail)
    elif failure == "replace":
        monkeypatch.setattr(vector_cache.os, "replace", fail)
    elif failure == "limit":
        # The first scan fits, and the second exceeds the shared budget.
        limits = Limits(max_search_entries=3)
        expected = KnowledgeError
    else:
        expected = KeyboardInterrupt

        def interrupt(*_args: object) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(vector_cache.os, "replace", interrupt)
    with pytest.raises(expected) as error:
        setup.refresh(limits=limits)
    if isinstance(error.value, KnowledgeError):
        assert error.value.code is DomainErrorCode.SEARCH_LIMIT_EXCEEDED
    assert "private" not in str(error.value)
    assert setup.file.read_bytes() == before
    monkeypatch.undo()
    assert setup.refresh().reused == 2
    assert [path.name for path in setup.cache.iterdir()] == [CACHE_FILENAME]


def test_only_one_refresh_runs(setup: _Setup) -> None:
    """A second writer fails while another process holds the lock."""
    setup.refresh()
    setup.write("two.md", "purple\n")
    before = _identity(setup.file)
    descriptor = os.open(setup.cache, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        with pytest.raises(VectorCacheError, match="Another refresh"):
            setup.refresh()
    finally:
        os.close(descriptor)
    assert _identity(setup.file) == before
    assert setup.refresh() == RefreshResult(computed=1, reused=2)


def test_reader_keeps_one_generation(setup: _Setup) -> None:
    """An open cache stays readable and unchanged after a new publication."""
    setup.refresh()
    before = set(setup.rows())
    with VectorCache(setup.cache) as cache:
        setup.write("two.md", "purple\n")
        setup.refresh()
        [old] = before - set(setup.rows())
        assert set(cache.read([old], lambda: None)) == {old}
