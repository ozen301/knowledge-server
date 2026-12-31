"""Rank the current vault's Markdown passages by meaning and by keywords."""

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import zip_longest

from knowledge_server.core.embedding_inputs import EmbeddingError, SourceSpan
from knowledge_server.core.excerpts import Ranking, render_passages
from knowledge_server.core.limits import DEFAULT_LIMITS, Limits
from knowledge_server.core.models import (
    DomainErrorCode,
    KnowledgeError,
    PassageSearchRequest,
    PassageSearchResult,
)
from knowledge_server.core.passage_scan import verify_passages
from knowledge_server.core.passages import Passage, heading_text
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.semantic import SemanticHit, SemanticRanking
from knowledge_server.core.terms import lexical_terms
from knowledge_server.core.vector_cache import LocalEmbeddings

_HITS_PER_QUERY = 10
# A search can wait many seconds for the model. Its own small pool keeps other
# tools from running out of worker threads.
_workers = ThreadPoolExecutor(2, thread_name_prefix="knowledge-ranked")


class _Stopped(Exception):
    """The request stopped waiting for its worker."""


async def search_passages(
    policy: PathPolicy,
    request: PassageSearchRequest,
    limits: Limits = DEFAULT_LIMITS,
    embeddings: LocalEmbeddings | None = None,
) -> PassageSearchResult:
    """Find ranked passages and verify their evidence within one request budget.

    Without embeddings, or if they cannot cover the request in time, only
    keyword ranking runs. The worker checks for cancellation throughout
    ranking, scanning, and rendering. A blocked filesystem call can finish
    after the request ends.
    """
    started = time.monotonic()
    deadline = started + limits.passage_deadline_seconds
    if len(request.queries) > limits.max_search_queries or any(
        len(query) > limits.max_query_length for query in request.queries
    ):
        raise KnowledgeError(DomainErrorCode.INVALID_ARGUMENT)

    stop = threading.Event()
    timeout = asyncio.timeout(deadline - time.monotonic())
    try:
        async with timeout:
            return await asyncio.get_running_loop().run_in_executor(
                _workers, _search, policy, request, limits, embeddings, started, stop
            )
    except TimeoutError:
        if not timeout.expired():
            raise
        raise KnowledgeError(DomainErrorCode.SEARCH_LIMIT_EXCEEDED) from None
    finally:
        stop.set()


def _search(
    policy: PathPolicy,
    request: PassageSearchRequest,
    limits: Limits,
    embeddings: LocalEmbeddings | None,
    started: float,
    stop: threading.Event,
) -> PassageSearchResult:
    deadline = started + limits.passage_deadline_seconds

    def check_cancelled() -> None:
        if stop.is_set():
            raise _Stopped

    def checkpoint() -> None:
        check_cancelled()
        if time.monotonic() >= deadline:
            raise KnowledgeError(DomainErrorCode.SEARCH_LIMIT_EXCEEDED)

    def interrupt_sqlite() -> bool:
        return stop.is_set() or time.monotonic() >= deadline

    expressions = [
        " OR ".join(f'"{term}"' for term in dict.fromkeys(lexical_terms(query)))
        for query in request.queries
    ]
    max_hits = max(5, 2 * len(expressions))
    ranking = Ranking("bm25", False, {})
    semantic = (
        SemanticRanking(
            embeddings,
            request.queries,
            started + limits.inference_deadline_seconds,
            checkpoint,
        )
        if embeddings is not None
        else None
    )

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        nonlocal ranking
        try:
            keyword = _rank(passages, lines, expressions, checkpoint, interrupt_sqlite)
        except sqlite3.Error:
            # SQLite signals an interrupted operation as an ordinary error.
            checkpoint()
            raise KnowledgeError(DomainErrorCode.SEARCH_FAILED) from None
        vector: list[list[SemanticHit]] | None = None
        if semantic is not None:
            try:
                vector = semantic.rank(passages, lines, _HITS_PER_QUERY)
            except EmbeddingError:
                # Keyword ranking still covers the whole scope. The result
                # reports the fallback.
                pass
        chosen = _combine(vector, keyword)
        selected = {
            passages[index]: piece for index, piece in list(chosen.items())[:max_hits]
        }
        ranking = Ranking(
            "bm25" if vector is None else "hybrid",
            len(chosen) > max_hits,
            {
                passage: _piece_lines(piece)
                for passage, piece in selected.items()
                if piece is not None
            },
        )
        return tuple(selected)

    try:
        verified = verify_passages(
            policy,
            request.path,
            select,
            limits,
            check_cancelled=check_cancelled,
            deadline=deadline,
        )
    finally:
        if semantic is not None:
            semantic.close()
    checkpoint()
    if verified.coverage == "incomplete":
        ranking = Ranking(ranking.method, False, {})
    result = render_passages(verified, request.queries, ranking, limits, checkpoint)
    checkpoint()
    return result


def _combine(
    vector: list[list[SemanticHit]] | None, keyword: list[list[int]]
) -> dict[int, SourceSpan | None]:
    """Alternate vector and keyword hits for each query at each rank.

    Each distinct passage keeps its first place. It maps to the matching piece
    if a vector hit chose it, or to None if a keyword hit did.
    """
    lists: list[list[tuple[int, SourceSpan | None]]] = []
    for position, hits in enumerate(keyword):
        if vector is not None:
            lists.append([(hit.passage_index, hit.piece) for hit in vector[position]])
        lists.append([(index, None) for index in hits])
    chosen: dict[int, SourceSpan | None] = {}
    for row in zip_longest(*lists):
        for hit in filter(None, row):
            index, piece = hit
            chosen.setdefault(index, piece)
    return chosen


def _piece_lines(piece: SourceSpan) -> tuple[int, int]:
    # A span that ends before the first character of a line excludes that line.
    end = piece.end_line - (piece.end_offset == 0)
    return piece.start_line, max(piece.start_line, end)


def _rank(
    passages: tuple[Passage, ...],
    lines: Mapping[str, tuple[str, ...]],
    expressions: list[str],
    checkpoint: Callable[[], None],
    interrupt_sqlite: Callable[[], bool],
) -> list[list[int]]:
    with closing(sqlite3.connect(":memory:")) as database:
        database.set_progress_handler(interrupt_sqlite, 1000)
        database.execute("PRAGMA temp_store = MEMORY")
        # Terms have already been separated and case-folded in Python. FTS5's
        # ASCII tokenizer keeps each non-ASCII character in its supplied term.
        database.execute(
            "CREATE VIRTUAL TABLE sections USING fts5(terms, tokenize='ascii')"
        )
        # The scan supplies sections in path and line order, so row IDs
        # provide the tie-break order without storing separate sort columns.
        for rowid, section in enumerate(passages, start=1):
            note = lines[section.path]
            context = dict.fromkeys(
                [
                    section.title_line,
                    *(ancestor.heading_line for ancestor in section.ancestors),
                ]
            )
            parts: list[str] = []
            for line in context:
                if (
                    line is not None
                    and not section.start_line <= line <= section.end_line
                ):
                    parts.append(" ".join(lexical_terms(heading_text(note[line - 1]))))
            for index in range(section.start_line - 1, section.end_line):
                checkpoint()
                parts.append(" ".join(lexical_terms(note[index])))
            database.execute(
                "INSERT INTO sections(rowid, terms) VALUES (?, ?)",
                (rowid, " ".join(parts)),
            )

        hits: list[list[int]] = []
        for expression in expressions:
            checkpoint()
            rows = (
                database.execute(
                    "SELECT rowid FROM sections WHERE sections MATCH ? ORDER BY bm25(sections), rowid LIMIT ?",
                    (expression, _HITS_PER_QUERY),
                )
                if expression
                else ()
            )
            hits.append([rowid - 1 for (rowid,) in rows])
        return hits
