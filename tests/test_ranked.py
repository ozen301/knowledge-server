"""Checks for ranked search with real FTS5 and a synthetic vault."""

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from knowledge_server.core import passage_scan, ranked
from knowledge_server.core.limits import DEFAULT_LIMITS, Limits
from knowledge_server.core.models import (
    DomainErrorCode,
    KnowledgeError,
    PassageSearchRequest,
    PassageSearchResult,
)
from knowledge_server.core.paths import PathPolicy, ResolvedPath
from knowledge_server.core.reader import LoadedNote


def _search(
    root: Path,
    *queries: str,
    path: str = "",
    limits: Limits = DEFAULT_LIMITS,
) -> PassageSearchResult:
    return asyncio.run(
        ranked.search_passages(
            PathPolicy(root),
            PassageSearchRequest(queries=list(queries), path=path),
            limits,
        )
    )


def test_sample_comparison() -> None:
    """Separate Japanese terms recover evidence missed by one literal phrase."""
    root = Path(__file__).parent / "fixtures" / "vault"
    query = "一人称視点 三人称視点 利点"
    result = _search(root, query)
    assert result.method == "bm25"
    assert result.coverage == "current"
    assert result.notes[0].path == "computer-vision/一人称視点映像.md"
    assert any(
        "13\t" in passage.text and "手の動きが見えやすい" in passage.text
        for passage in result.notes[0].passages
    )


def test_term_frequency_and_whole_scope(tmp_path: Path) -> None:
    """Repeated terms outrank isolated terms, including in untracked notes."""
    (tmp_path / "a.md").write_text("rare ordinary ordinary ordinary\n")
    (tmp_path / "b.md").write_text("rare rare rare ordinary\n")
    (tmp_path / "c.md").write_text("ordinary ordinary ordinary ordinary\n")
    (tmp_path / ".hidden.md").write_text("rare rare rare rare\n")
    assert [note.path for note in _search(tmp_path, "rare").notes] == ["b.md", "a.md"]
    assert [note.path for note in _search(tmp_path, "rare", path="a.md").notes] == [
        "a.md"
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        ".hidden.md",
        "a.md",
        "b.md",
        "c.md",
    ]


def test_round_robin_ties_and_truncation(tmp_path: Path) -> None:
    """Deduplicate round-robin hits and break equal scores by path and line."""
    for name in "edcba":
        (tmp_path / f"{name}.md").write_text("## Same\nred\n## Same\nred\n")
    (tmp_path / "z.md").write_text("blue\n")
    result = _search(tmp_path, "red", "blue", "red")
    assert result.truncated
    assert [
        (note.path, [item.start_line for item in note.passages])
        for note in result.notes
    ] == [
        ("a.md", [1, 3]),
        ("z.md", [1]),
        ("b.md", [1, 3]),
        ("c.md", [1]),
    ]
    assert not _search(tmp_path, "blue", "blue").truncated


def test_title_ancestors_cjk_and_exact_source(tmp_path: Path) -> None:
    """Use heading context and normalized terms while returning original lines."""
    (tmp_path / "note.md").write_text(
        "---\ntitle: Telescope\n---\n# Ancestry\n## Evidence\n"
        "漢語詞彙 デホ\u309a Cafe\u0301\n## Standalone\n火\n"
    )
    hits = _search(tmp_path, "語詞 デポ Café").notes[0].passages
    assert any("6\t漢語詞彙 デホ\u309a Cafe\u0301" in hit.text for hit in hits)
    for query in ["Ancestry", "Telescope"]:
        assert any(
            "6\t" in hit.text for hit in _search(tmp_path, query).notes[0].passages
        )
    assert any("8\t火" in hit.text for hit in _search(tmp_path, "火").notes[0].passages)


def test_queries_are_plain_terms(tmp_path: Path) -> None:
    """Quotes, operators, column names and SQL-looking text have no syntax."""
    (tmp_path / "blue.md").write_text("blue\n")
    (tmp_path / "red.md").write_text("red\n")
    (tmp_path / "neither.md").write_text("green\n")
    (tmp_path / "prefix.md").write_text("reddish\n")
    result = _search(
        tmp_path, '"blue" AND {misleading}: NEAR(red*) \' ; DROP TABLE sections;--'
    )
    assert {note.path for note in result.notes} == {"blue.md", "red.md"}
    assert _search(tmp_path, '"*:+-{}()').notes == []


def test_fts_failure_is_sanitized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unavailable FTS5 index is an error without SQLite diagnostics."""
    (tmp_path / "hit.md").write_text("hit\n")
    connect = sqlite3.connect

    def unavailable(*args: object, **kwargs: object) -> sqlite3.Connection:
        raise sqlite3.OperationalError("private diagnostics")

    monkeypatch.setattr(sqlite3, "connect", unavailable)
    with pytest.raises(KnowledgeError) as error:
        _search(tmp_path, "hit")
    assert error.value.code is DomainErrorCode.SEARCH_FAILED
    assert error.value.__suppress_context__
    assert "private diagnostics" not in str(error.value)
    monkeypatch.setattr(sqlite3, "connect", connect)
    assert _search(tmp_path, "hit").notes


@pytest.mark.parametrize("cancel", [True, False])
def test_blocked_scan_stops_at_next_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    """Return while a call is blocked and stop the worker once it resumes."""
    (tmp_path / "hit.md").write_text("hit\n")
    entered = threading.Event()
    release = threading.Event()
    stopped = threading.Event()
    original = passage_scan.load_note

    def blocked(
        policy: PathPolicy,
        resolved: ResolvedPath,
        limits: Limits,
        *,
        byte_budget: int,
        checkpoint: Callable[[], None],
        on_read: Callable[[int], None],
    ) -> LoadedNote:
        entered.set()
        assert release.wait(5)
        try:
            return original(
                policy,
                resolved,
                limits,
                byte_budget=byte_budget,
                checkpoint=checkpoint,
                on_read=on_read,
            )
        except Exception:
            stopped.set()
            raise

    monkeypatch.setattr(passage_scan, "load_note", blocked)

    async def run() -> None:
        limits = Limits(passage_deadline_seconds=30 if cancel else 0.3)
        task = asyncio.create_task(
            ranked.search_passages(
                PathPolicy(tmp_path), PassageSearchRequest(queries=["hit"]), limits
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            if cancel:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 1)
            else:
                with pytest.raises(KnowledgeError) as error:
                    await asyncio.wait_for(task, 1)
                assert error.value.code is DomainErrorCode.SEARCH_LIMIT_EXCEEDED
        finally:
            release.set()
        assert await asyncio.to_thread(stopped.wait, 3)

    asyncio.run(run())


@pytest.mark.parametrize("change_twice", [True, False])
def test_retry_rebuilds_live_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change_twice: bool
) -> None:
    """A file added after an empty ranking triggers a new in-memory index."""
    (tmp_path / "plain.md").write_text("ordinary\n")
    added = tmp_path / "added.md"
    connect = sqlite3.connect
    databases: list[sqlite3.Connection] = []
    searches = 0

    def change_between_scans(statement: str) -> None:
        nonlocal searches
        if not statement.startswith("SELECT rowid FROM sections"):
            return
        searches += 1
        if searches == 1:
            added.write_text("fresh evidence\n")
        elif change_twice:
            added.unlink()

    def track(database: str) -> sqlite3.Connection:
        assert database == ":memory:"
        connection = connect(database, check_same_thread=False)
        connection.set_trace_callback(change_between_scans)
        databases.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", track)
    result = _search(tmp_path, "fresh")
    assert len(databases) == searches == 2
    for connection in databases:
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")
    assert not result.truncated
    if change_twice:
        assert result.coverage == "incomplete"
        assert result.notes == []
    else:
        assert result.coverage == "current"
        assert [note.path for note in result.notes] == ["added.md"]
        assert result.notes[0].passages[0].text == "1\tfresh evidence"


def test_cancellation_interrupts_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancelled query interrupts SQLite and closes its connection."""
    (tmp_path / "many.md").write_text("".join("## hit\nhit\n" for _ in range(1200)))
    entered = threading.Event()
    release = threading.Event()
    interrupted = threading.Event()
    closed = threading.Event()
    connect = sqlite3.connect

    class TrackedConnection(sqlite3.Connection):
        def set_progress_handler(
            self, progress_handler: Callable[[], int | None] | None, n: int
        ) -> None:
            def progress() -> int | None:
                assert progress_handler is not None
                stop = progress_handler()
                if stop:
                    interrupted.set()
                return stop

            super().set_progress_handler(progress, n)

        def close(self) -> None:
            super().close()
            closed.set()

    def pause_query(statement: str) -> None:
        if statement.startswith("SELECT rowid FROM sections"):
            entered.set()
            release.wait(5)

    def track(database: str) -> sqlite3.Connection:
        connection = connect(database, factory=TrackedConnection)
        connection.set_trace_callback(pause_query)
        return connection

    monkeypatch.setattr(sqlite3, "connect", track)

    async def run() -> None:
        task = asyncio.create_task(
            ranked.search_passages(
                PathPolicy(tmp_path), PassageSearchRequest(queries=["hit"])
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        finally:
            release.set()
        assert await asyncio.to_thread(closed.wait, 3)
        assert interrupted.is_set()

    asyncio.run(run())


def test_title_key_is_not_repeated_as_context(tmp_path: Path) -> None:
    """The field name belongs to the preamble and the value to the whole note."""
    (tmp_path / "a.md").write_text("---\ntitle: Alpha\n---\n" + "## Part\nshort\n" * 6)
    (tmp_path / "b.md").write_text("job title " + "work " * 200)
    result = _search(tmp_path, "title")
    assert {note.path for note in result.notes} == {"a.md", "b.md"}
    assert not result.truncated
