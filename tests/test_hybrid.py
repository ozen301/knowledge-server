"""Checks for hybrid ranked search with an invented model and a real cache."""

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from fake_granite import FakeGranite, fake_embeddings, observe_submissions
from numpy.typing import NDArray

from knowledge_server.core import passage_scan, ranked
from knowledge_server.core.embedding_inputs import EmbeddingError
from knowledge_server.core.embeddings import Granite
from knowledge_server.core.inference import InferenceWorker
from knowledge_server.core.limits import DEFAULT_LIMITS, Limits
from knowledge_server.core.models import (
    DomainErrorCode,
    KnowledgeError,
    PassageSearchRequest,
    PassageSearchResult,
)
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.vector_cache import (
    CACHE_FILENAME,
    LocalEmbeddings,
    refresh_cache,
)


class _Vault:
    """An invented root, its cache and a recording model."""

    def __init__(self, directory: Path) -> None:
        self.root = directory / "vault"
        self.root.mkdir()
        self.cache = directory / "cache"
        self.model = FakeGranite()
        self.embeddings = fake_embeddings(self.cache, self.model)

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def refresh(self) -> None:
        refresh_cache(PathPolicy(self.root), self.embeddings)
        self.model.passages.clear()

    def start(
        self,
        *queries: str,
        path: str = "",
        limits: Limits = DEFAULT_LIMITS,
        embeddings: LocalEmbeddings | None = None,
    ):
        return ranked.search_passages(
            PathPolicy(self.root),
            PassageSearchRequest(queries=list(queries), path=path),
            limits,
            embeddings or self.embeddings,
        )

    def search(self, *queries: str, **options) -> PassageSearchResult:
        return asyncio.run(self.start(*queries, **options))

    def bm25(self, *queries: str, path: str = "") -> PassageSearchResult:
        return asyncio.run(
            ranked.search_passages(
                PathPolicy(self.root),
                PassageSearchRequest(queries=list(queries), path=path),
            )
        )


@pytest.fixture
def vault(tmp_path: Path) -> _Vault:
    """Start with an empty root and no cache."""
    return _Vault(tmp_path)


def _lines(result: PassageSearchResult) -> list[tuple[str, int]]:
    return [
        (note.path, item.start_line) for note in result.notes for item in note.passages
    ]


def test_vectors_recover_other_wording(vault: _Vault) -> None:
    """A passage that shares no word with the query is found and cited."""
    vault.write("ops.md", "# Ops\n## 保存\nNightly.\n")
    vault.write("other.md", "# Garden\nRoses.\n")
    vault.refresh()
    query = "archive"
    assert vault.bm25(query).notes == []
    result = vault.search(query)
    assert (result.method, result.fallback, result.coverage) == (
        "hybrid",
        None,
        "current",
    )
    assert result.notes[0].path == "ops.md"
    assert result.notes[0].passages[0].text == "2\t## 保存\n3\tNightly."
    assert vault.model.queries == [query]
    assert vault.model.passages == []


def test_bm25_reports_the_fallback(vault: _Vault) -> None:
    """Without configured embeddings only keyword ranking runs."""
    vault.write("note.md", "backup\n")
    result = vault.bm25("backup")
    assert (result.method, result.fallback) == ("bm25", "semantic_unavailable")
    assert _lines(result) == [("note.md", 1)]


def test_alternates_vector_and_keyword_hits(vault: _Vault) -> None:
    """Take vector before keyword hits per query and rank, skipping repeats."""
    vault.write("a.md", "archive\n")
    vault.write("b.md", "backup backup backup filler filler filler filler\n")
    vault.write("c.md", "car\n")
    vault.write("d.md", "automobile automobile filler filler filler\n")
    vault.write("e.md", "unrelated\n")
    vault.refresh()
    # "backup" ranks a (synonym) above b by vector and finds only b by keyword.
    # "automobile" ranks c above d by vector and finds only d by keyword.
    assert _lines(vault.search("backup", "automobile"))[:4] == [
        ("a.md", 1),
        ("b.md", 1),
        ("c.md", 1),
        ("d.md", 1),
    ]
    # A repeated phrasing adds no new sections ahead of the others.
    assert _lines(vault.search("backup", "backup", "automobile"))[:4] == [
        ("a.md", 1),
        ("b.md", 1),
        ("c.md", 1),
        ("d.md", 1),
    ]


def test_ten_first_places_each_appear_once(vault: _Vault) -> None:
    """Five queries leave room for the winner of both methods for each query."""
    meanings = ["one", "two", "three", "four", "five"]
    lexical = ["six", "seven", "eight", "nine", "ten"]
    unrelated = np.eye(768, dtype=np.float32)[-1]

    class Paired(FakeGranite):
        """Match each query only with the note that shares none of its words."""

        @staticmethod
        def vector(text: str) -> NDArray[np.float32]:
            for words in (meanings, lexical):
                if text in words:
                    return np.eye(768, dtype=np.float32)[words.index(text)]
            return unrelated

    for word in (*meanings, *(f"{word} {word}" for word in lexical)):
        vault.write(f"{word.split()[0]}.md", word + "\n")
    vault.model = Paired()
    vault.embeddings = fake_embeddings(vault.cache, vault.model)
    vault.refresh()
    result = vault.search(*lexical)
    expected = [
        f"{word}.md" for pair in zip(meanings, lexical, strict=True) for word in pair
    ]
    assert [note.path for note in result.notes] == expected
    assert not result.truncated
    # Under a tighter byte limit the loss of candidates is reported.
    limited = vault.search(*lexical, limits=Limits(max_passage_result_bytes=1500))
    assert [note.path for note in limited.notes] == expected[: len(limited.notes)]
    assert 0 < len(limited.notes) < 10
    assert limited.truncated


def test_query_without_terms_uses_vectors(vault: _Vault) -> None:
    """Without keywords to match, only the vector ranking has hits."""
    vault.write("note.md", "backup\n")
    vault.refresh()
    assert vault.bm25("???").notes == []
    result = vault.search("???")
    assert result.method == "hybrid"
    assert _lines(result) == [("note.md", 1)]


def test_equal_scores_keep_path_and_line_order(vault: _Vault) -> None:
    """Identical inputs share one score and are ordered by source position."""
    for name in "cab":
        vault.write(f"{name}.md", "## Same\nred\n## Same\nred\n")
    vault.refresh()
    assert vault.search("crimson").truncated
    assert _lines(vault.search("crimson")) == [
        ("a.md", 1),
        ("a.md", 3),
        ("b.md", 1),
        ("b.md", 3),
        ("c.md", 1),
    ]


@pytest.mark.parametrize(
    "failure",
    [
        "no model",
        "no cache",
        "broken cache",
        "damaged cache",
        "other configuration",
        "other format",
        "query failure",
        "passage failure",
        "too long",
    ],
)
def test_fallback_equals_bm25(vault: _Vault, failure: str) -> None:
    """Any semantic failure gives plain BM25 without partial vector hits."""
    vault.write("a.md", "archive\n")
    vault.write("b.md", "backup\n")
    vault.write("bad.md", "")
    (vault.root / "bad.md").write_bytes(b"\xff")
    file = vault.cache / CACHE_FILENAME
    if failure != "no cache":
        vault.refresh()
    embeddings = vault.embeddings

    def fail(text: str) -> NDArray[np.float32]:
        raise EmbeddingError("private diagnostics")

    if failure == "no model":

        def load() -> Granite:
            raise EmbeddingError("missing")

        embeddings = LocalEmbeddings(InferenceWorker(load), vault.cache)
    elif failure == "broken cache":
        file.write_bytes(b"not a database" * 500)
    elif failure == "damaged cache":
        with file.open("r+b") as cache:
            cache.seek(200)
            cache.write(b"\xff" * (file.stat().st_size - 200))
    elif failure == "other configuration":
        embeddings = fake_embeddings(vault.cache, FakeGranite("b" * 64))
    elif failure == "other format":
        connection = sqlite3.connect(file)
        connection.execute("PRAGMA user_version = 99")
        connection.close()
    elif failure == "query failure":
        vault.model.embed_query = fail
    elif failure == "passage failure":
        vault.write("new.md", "new\n")
        vault.model.embed_passage = fail
    elif failure == "too long":
        vault.write("new.md", "new\n")
        vault.model.count_tokens = lambda text: 1000 if "n" in text else 2
    before = file.read_bytes() if file.exists() else None
    result = vault.search("backup", embeddings=embeddings)
    assert (result.method, result.fallback) == ("bm25", "semantic_unavailable")
    assert result == vault.bm25("backup")
    assert result.skipped.invalid_text == 1
    assert (file.read_bytes() if file.exists() else None) == before


def test_empty_root_follows_a_model_change(vault: _Vault) -> None:
    """Refresh an empty cache too, so that later notes can use the new model."""
    vault.refresh()
    vault.model = FakeGranite("b" * 64)
    vault.embeddings = fake_embeddings(vault.cache, vault.model)
    vault.refresh()
    vault.write("new.md", "backup\n")
    assert vault.search("archive").method == "hybrid"


def test_query_that_equals_a_new_passage_is_embedded_once(vault: _Vault) -> None:
    """One request computes one vector for one text, whatever its role."""
    vault.write("old.md", "old\n")
    vault.refresh()
    vault.write("note.md", "backup\n")
    result = vault.search("backup")
    assert (result.method, _lines(result)[0]) == ("hybrid", ("note.md", 1))
    assert (vault.model.queries, vault.model.passages) == (["backup"], [])


def test_new_passages_are_embedded_once_in_memory(vault: _Vault) -> None:
    """Search covers a new note without writing its vector to the cache."""
    vault.write("old.md", "old\n")
    vault.refresh()
    before = (vault.cache / CACHE_FILENAME).read_bytes()
    vault.write("new.md", "archive\n")
    vault.write("copy.md", "archive\n")
    result = vault.search("保存", "保存")
    assert result.method == "hybrid"
    assert _lines(result)[:2] == [("copy.md", 1), ("new.md", 1)]
    assert vault.model.passages == ["archive"]
    assert vault.model.queries == ["保存"]
    assert (vault.cache / CACHE_FILENAME).read_bytes() == before
    assert [path.name for path in vault.cache.iterdir()] == [CACHE_FILENAME]


def test_cached_vectors_grant_no_access(vault: _Vault) -> None:
    """Notes hidden, removed or outside the path never return from the cache."""
    vault.write("shared/seen.md", "backup seen\n")
    hidden = vault.write("shared/hidden.md", "backup hidden\n")
    deleted = vault.write("shared/deleted.md", "backup deleted\n")
    linked = vault.write("shared/linked.md", "backup linked\n")
    outside = vault.write("outside.md", "backup outside\n")
    vault.refresh()
    hidden.rename(hidden.with_name(".hidden.md"))
    deleted.unlink()
    linked.unlink()
    linked.symlink_to(outside)
    result = vault.search("archive", path="shared")
    assert result.method == "hybrid"
    assert _lines(result) == [("shared/seen.md", 1)]
    # The same holds for a narrower root that still finds the wider cache.
    narrow = asyncio.run(
        ranked.search_passages(
            PathPolicy(vault.root / "shared"),
            PassageSearchRequest(queries=["archive"]),
            embeddings=vault.embeddings,
        )
    )
    assert _lines(narrow) == [("seen.md", 1)]
    assert vault.model.passages == []


def test_long_section_starts_at_the_matching_piece(vault: _Vault) -> None:
    """Show the piece that matched when no line shares a word with the query."""
    lines = [f"filler{number} " * 12 for number in range(400)]
    lines[300] = "automobile " * 100
    vault.write("long.md", "\n\n".join(lines))
    vault.refresh()
    result = vault.search("car", limits=Limits(max_passage_result_bytes=3000))
    [passage] = result.notes[0].passages
    assert passage.start_line <= 601 <= passage.end_line
    assert "automobile" in passage.text


def test_oversized_block_starts_at_the_matching_piece(vault: _Vault) -> None:
    """Choose the matching rows of a list too long to show in full."""
    items = [f"- filler{number} text" for number in range(900)]
    items[600:603] = ["- automobile one", "- automobile two", "- automobile three"]
    vault.write("list.md", "\n".join(items))
    vault.refresh()
    result = vault.search("car", limits=Limits(max_passage_result_bytes=6000))
    [passage] = result.notes[0].passages
    assert passage.start_line <= 601 and 603 <= passage.end_line
    assert passage.partial


@pytest.mark.parametrize("change_twice", [False, True])
def test_retry_reuses_vectors_and_current_sources(
    vault: _Vault, change_twice: bool
) -> None:
    """Rank a changed scope again and cite only its current text."""
    vault.write("old.md", "old\n")
    vault.refresh()
    note = vault.write("note.md", "archive first\n")
    original = vault.model.embed_passage
    edits = ["archive second\n", "archive third\n"][: 1 + change_twice]

    def embed(text: str) -> NDArray[np.float32]:
        if edits:
            note.write_text(edits.pop(0))
        return original(text)

    vault.model.embed_passage = embed
    result = vault.search("backup")
    assert vault.model.passages == ["archive first", "archive second"]
    assert vault.model.queries == ["backup"]
    assert result.method == "hybrid"
    if change_twice:
        assert (result.coverage, result.notes) == ("incomplete", [])
    else:
        assert result.coverage == "current"
        assert result.notes[0].passages[0].text == "1\tarchive second"


class _Clock:
    """Replace the monotonic clock with one that the test advances."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1000.0
        monkeypatch.setattr(time, "monotonic", lambda: self.now)


def test_retry_shares_the_inference_budget(
    vault: _Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retry gets only what the first attempt left of the 25 seconds."""
    vault.write("old.md", "old\n")
    vault.refresh()
    note = vault.write("note.md", "backup first\n")
    clock = _Clock(monkeypatch)
    original = vault.model.embed_passage
    methods: list[str] = []

    def embed(text: str) -> NDArray[np.float32]:
        clock.now += 13
        if not vault.model.passages:
            note.write_text("backup second\n")
        methods.append(text)
        return original(text)

    vault.model.embed_passage = embed
    result = vault.search("backup")
    # Each attempt needs 13 seconds. The second one ends at second 26.
    assert methods == ["backup first", "backup second"]
    assert (result.method, result.fallback) == ("bm25", "semantic_unavailable")
    assert result.coverage == "current"
    assert [note.path for note in result.notes] == ["note.md"]
    assert result.notes[0].passages[0].text == "1\tbackup second"


@pytest.mark.parametrize(("seconds", "method"), [(24.9, "hybrid"), (25, "bm25")])
def test_inference_boundary(
    vault: _Vault, monkeypatch: pytest.MonkeyPatch, seconds: float, method: str
) -> None:
    """Accept a result before second 25 and fall back from then on."""
    vault.write("note.md", "backup\n")
    vault.refresh()
    clock = _Clock(monkeypatch)
    original = vault.model.embed_query

    def embed(text: str) -> NDArray[np.float32]:
        clock.now += seconds
        return original(text)

    vault.model.embed_query = embed
    assert vault.search("backup").method == method


def test_overall_deadline_still_applies(
    vault: _Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Falling back cannot extend the request beyond its 30 seconds."""
    vault.write("note.md", "backup\n")
    vault.refresh()
    clock = _Clock(monkeypatch)

    def embed(text: str) -> NDArray[np.float32]:
        clock.now += 30
        return FakeGranite.vector(text)

    vault.model.embed_query = embed
    with pytest.raises(KnowledgeError) as error:
        vault.search("backup")
    assert error.value.code is DomainErrorCode.SEARCH_LIMIT_EXCEEDED


class _BlockedModel(FakeGranite):
    """Hold every query inference until the test releases it."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def embed_query(self, text: str) -> NDArray[np.float32]:
        self.entered.set()
        assert self.release.wait(5)
        return super().embed_query(text)


def test_stops_waiting_for_a_running_inference(vault: _Vault) -> None:
    """Fall back while the model is still busy and ignore its late result."""
    vault.write("note.md", "backup\n")
    vault.refresh()
    vault.model = model = _BlockedModel()
    vault.embeddings = fake_embeddings(vault.cache, model)
    try:
        result = vault.search("backup", limits=Limits(inference_deadline_seconds=0.3))
        assert model.entered.is_set() and not model.queries
        assert (result.method, _lines(result)) == ("bm25", [("note.md", 1)])
    finally:
        model.release.set()
    assert vault.search("backup").method == "hybrid"


def test_cancelled_search_leaves_no_queued_inference(
    vault: _Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel a search whose inference is queued behind another caller's."""
    vault.write("note.md", "backup\n")
    vault.refresh()
    vault.model = model = _BlockedModel()
    vault.embeddings = fake_embeddings(vault.cache, model)

    async def run() -> None:
        first = asyncio.create_task(vault.start("first"))
        assert await asyncio.to_thread(model.entered.wait, 5)
        submitted = observe_submissions(monkeypatch, vault.embeddings.worker)
        second = asyncio.create_task(vault.start("second"))
        queued = await asyncio.to_thread(submitted.get, timeout=5)
        done = threading.Event()
        queued.add_done_callback(lambda _: done.set())
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(second, 1)
        assert await asyncio.to_thread(done.wait, 3)
        assert queued.cancelled()
        model.release.set()
        assert (await first).method == "hybrid"
        assert (await vault.start("third")).method == "hybrid"

    asyncio.run(run())
    assert model.queries == ["first", "third"]


def test_concurrent_searches_and_refresh(vault: _Vault) -> None:
    """Two searches during a refresh agree with searches on an idle server."""
    for number in range(12):
        vault.write(f"{number}.md", f"note{number}\n")
    vault.write("ops.md", "archive\n")
    vault.refresh()
    expected = [vault.search("backup"), vault.search("note3")]
    for number in range(12):
        vault.write(f"more/{number}.md", f"extra{number}\n")
    active = threading.Lock()
    original = vault.model.embed_passage

    def embed(text: str) -> NDArray[np.float32]:
        assert active.acquire(blocking=False), "Two inferences overlapped"
        try:
            time.sleep(0.01)
            return original(text)
        finally:
            active.release()

    vault.model.embed_passage = embed

    async def run() -> list[PassageSearchResult]:
        return list(await asyncio.gather(vault.start("backup"), vault.start("note3")))

    with ThreadPoolExecutor(1) as executor:
        refresh = executor.submit(
            refresh_cache, PathPolicy(vault.root), vault.embeddings
        )
        results = asyncio.run(run())
        assert refresh.result(10).computed == 12
    for result, idle in zip(results, expected, strict=True):
        assert result.method == "hybrid"
        assert result.notes[0] == idle.notes[0]


def test_only_two_ranked_searches_run_at_once(
    vault: _Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A third search waits its turn, and its wait counts against its deadline."""
    vault.write("note.md", "backup\n")
    entered = threading.Semaphore(0)
    release = threading.Event()
    original: Callable = passage_scan.load_note

    def blocked(*args, **kwargs):
        entered.release()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(passage_scan, "load_note", blocked)

    async def run() -> None:
        running = [asyncio.create_task(vault.start("backup")) for _ in range(2)]
        try:
            for _ in running:
                assert await asyncio.to_thread(entered.acquire, timeout=5)
            with pytest.raises(KnowledgeError) as error:
                await vault.start("backup", limits=Limits(passage_deadline_seconds=0.3))
            assert error.value.code is DomainErrorCode.SEARCH_LIMIT_EXCEEDED
            assert not entered.acquire(blocking=False)
        finally:
            release.set()
        for task in running:
            assert (await task).coverage == "current"

    asyncio.run(run())
