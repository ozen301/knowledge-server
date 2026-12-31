"""A deterministic stand-in for Granite, shared by the hybrid search tests."""

import re
import threading
import zlib
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from queue import Queue
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from knowledge_server.core.embeddings import EMBEDDING_DIMENSIONS, Granite
from knowledge_server.core.inference import InferenceWorker
from knowledge_server.core.vector_cache import LocalEmbeddings

# Words that share a meaning point in the same direction.
_SYNONYMS = {"保存": "backup", "archive": "backup", "automobile": "car"}


class FakeGranite(Granite):
    """Embed words as directions and count one token per word plus one.

    Attributes:
        passages: Every passage embedded so far, in order.
        queries: Every query embedded so far, in order.
    """

    def __init__(self, fingerprint: str = "a" * 64) -> None:
        """Skip the pinned files and the native runtime."""
        self._fingerprint = fingerprint
        self.passages: list[str] = []
        self.queries: list[str] = []

    def count_tokens(self, text: str) -> int:
        """Count words, plus one for a special token."""
        return len(text.split()) + 1

    def embed_passage(self, text: str) -> NDArray[np.float32]:
        """Record and embed one passage."""
        self.passages.append(text)
        return self.vector(text)

    def embed_query(self, text: str) -> NDArray[np.float32]:
        """Record and embed one query."""
        self.queries.append(text)
        return self.vector(text)

    @staticmethod
    def vector(text: str) -> NDArray[np.float32]:
        """Return the normalized sum of one direction per word."""
        total = np.zeros(EMBEDDING_DIMENSIONS, np.float64)
        total[0] = 0.01
        for word in re.findall(r"\w+", text.casefold()):
            meaning = _SYNONYMS.get(word) or word
            direction = zlib.crc32(meaning.encode())
            total[1 + direction % (EMBEDDING_DIMENSIONS - 1)] += 1
        return (total / np.linalg.norm(total)).astype(np.float32)


def fake_embeddings(cache_dir: Path, model: Granite | None = None) -> LocalEmbeddings:
    """Combine a cache directory with a worker that serves an invented model."""
    model = model or FakeGranite()
    return LocalEmbeddings(InferenceWorker(lambda: model), cache_dir)


def observe_submissions(
    monkeypatch: pytest.MonkeyPatch,
    worker: InferenceWorker,
    resume: threading.Event | None = None,
) -> Queue[Future[Any]]:
    """Record submitted work and optionally hold the caller before submit returns."""
    submitted: Queue[Future[Any]] = Queue()
    submit = worker._executor.submit

    def observe(operation: Callable[..., Any], *args: Any) -> Future[Any]:
        future = submit(operation, *args)
        submitted.put(future)
        if resume is not None:
            assert resume.wait(5)
        return future

    monkeypatch.setattr(worker._executor, "submit", observe)
    return submitted
