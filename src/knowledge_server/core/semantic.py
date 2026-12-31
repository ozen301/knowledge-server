"""Rank the live passages of one search request by vector similarity."""

import time
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple

from knowledge_server.core.embedding_inputs import EmbeddingError, SourceSpan
from knowledge_server.core.embeddings import score_vectors
from knowledge_server.core.passages import Passage
from knowledge_server.core.vector_cache import (
    LocalEmbeddings,
    VectorCache,
    VectorCacheError,
    passage_inputs,
)

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


class InferenceTimeout(EmbeddingError):
    """The request's time for embeddings ran out."""


class SemanticHit(NamedTuple):
    """A passage's position in the scan and the piece that matched best."""

    passage_index: int
    piece: SourceSpan


class SemanticRanking:
    """Rank passages with vectors that live only as long as one request.

    Both attempts of a request share the time limit, the open cache file and
    every vector computed so far. Paths and lines always come from the caller's
    current scan.
    """

    def __init__(
        self,
        embeddings: LocalEmbeddings,
        queries: Sequence[str],
        deadline: float,
        checkpoint: Callable[[], None],
    ) -> None:
        """Prepare a request without opening the cache or loading the model.

        Args:
            embeddings: The model and cache for the authorized root.
            queries: The request's queries, possibly repeated.
            deadline: When to stop waiting, on the monotonic clock.
            checkpoint: Raises when the whole request must stop.
        """
        self._embeddings = embeddings
        self._queries = queries
        self._deadline = deadline
        self._check_request = checkpoint
        self._cache: VectorCache | None = None
        self._vectors: dict[str, NDArray[np.float32]] = {}
        self._query_vectors: dict[str, NDArray[np.float32]] = {}

    def close(self) -> None:
        """Close the cache file if a ranking opened it."""
        if self._cache is not None:
            self._cache.close()

    def rank(
        self,
        passages: tuple[Passage, ...],
        lines: Mapping[str, tuple[str, ...]],
        count: int,
    ) -> list[list[SemanticHit]]:
        """Return up to count hits per query, best first and then in scan order.

        Raises:
            EmbeddingError: If any query or passage has no usable vector in
                time. The caller must then ignore vector ranking altogether.
        """
        # Without a cache, skip loading the model for a search that would need
        # to embed the whole scope.
        if self._cache is None:
            self._cache = VectorCache(self._embeddings.cache_dir)
        worker = self._embeddings.worker
        with worker.searching():
            model = worker.run(lambda loaded: loaded, self._checkpoint)
            if self._cache.fingerprint != model.fingerprint:
                raise VectorCacheError("The vector cache is for another model.")
            inputs = passage_inputs(passages, lines, model, self._checkpoint)
            texts = {key: piece.text for pieces in inputs for key, piece in pieces}
            self._vectors |= self._cache.read(
                texts.keys() - self._vectors.keys(), self._checkpoint
            )
            for query in self._queries:
                if query not in self._query_vectors:
                    self._query_vectors[query] = worker.run(
                        lambda loaded, text=query: loaded.embed_query(text),
                        self._checkpoint,
                    )
            for key, text in texts.items():
                if key in self._vectors:
                    continue
                # Equal text has the same vector as a query and as a passage.
                vector = self._query_vectors.get(text)
                if vector is None:
                    vector = worker.run(
                        lambda loaded, text=text: loaded.embed_passage(text),
                        self._checkpoint,
                    )
                self._vectors[key] = vector
        if not texts:
            return [[] for _ in self._queries]

        import numpy as np

        # Score each distinct input once so that equal text has equal scores.
        matrix = np.stack([self._vectors[key] for key in texts])
        rows = {key: row for row, key in enumerate(texts)}
        rankings = []
        for query in self._queries:
            scores = score_vectors(self._query_vectors[query], matrix).tolist()
            best = []
            for index, pieces in enumerate(inputs):
                key, piece = max(pieces, key=lambda item: scores[rows[item[0]]])
                best.append((-scores[rows[key]], index, piece.source))
            best.sort(key=lambda item: item[:2])
            rankings.append(
                [SemanticHit(index, source) for _, index, source in best[:count]]
            )
            self._checkpoint()
        return rankings

    def _checkpoint(self) -> None:
        self._check_request()
        if time.monotonic() >= self._deadline:
            raise InferenceTimeout("Embeddings were not ready in time.")
