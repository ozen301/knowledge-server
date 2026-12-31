"""Store passage vectors by input hash and refresh them from the live notes.

The cache holds no paths or text, so it cannot decide what a search may
return. Searches open it read-only and look up only the inputs that they
derive from the notes they scanned.
"""

import fcntl
import os
import sqlite3
import tempfile
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self

from knowledge_server.core.embedding_inputs import (
    EmbeddingError,
    EmbeddingPiece,
    split_passage,
)
from knowledge_server.core.embeddings import (
    EMBEDDING_DIMENSIONS,
    Granite,
    embedding_input_key,
)
from knowledge_server.core.inference import InferenceWorker
from knowledge_server.core.limits import DEFAULT_LIMITS, Limits
from knowledge_server.core.passage_scan import locate_scanned, scan_notes
from knowledge_server.core.passages import Passage
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.search_sources import SearchBudget

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

CACHE_FILENAME = "vectors.sqlite3"
_STAGING_PREFIX = "staging-"
_STAGING_SUFFIX = ".sqlite3"
_FORMAT_VERSION = 1


class VectorCacheError(EmbeddingError):
    """The vector cache cannot be read or refreshed."""


@dataclass(frozen=True, slots=True)
class LocalEmbeddings:
    """The model and vector cache that serve one authorized root.

    Attributes:
        worker: Runs all inference of this process.
        cache_dir: Private directory of the published cache.
    """

    worker: InferenceWorker
    cache_dir: Path

    @classmethod
    def from_directories(
        cls, model_dir: Path | None, cache_dir: Path | None
    ) -> Self | None:
        """Use the configured directories, or return None if they are not set.

        The pinned Granite files are loaded at the first inference.
        """
        if model_dir is None or cache_dir is None:
            return None
        return cls(InferenceWorker(lambda: Granite(model_dir)), cache_dir)


@dataclass(frozen=True, slots=True)
class RefreshResult:
    """Count the vectors that the current notes need after a refresh.

    Attributes:
        computed: Vectors embedded by this refresh.
        reused: Valid vectors kept from the previous cache.
    """

    computed: int
    reused: int


class VectorCache:
    """Read one published cache file for the lifetime of the object."""

    def __init__(self, cache_dir: Path, filename: str = CACHE_FILENAME) -> None:
        """Open a cache file without creating or changing anything.

        Raises:
            VectorCacheError: If the file is missing, unreadable or in another
                format.
        """
        # Published files are replaced, never modified, so SQLite needs no locks.
        uri = f"{(cache_dir / filename).as_uri()}?mode=ro&immutable=1"
        try:
            self._connection = sqlite3.connect(uri, uri=True)
        except sqlite3.Error:
            raise VectorCacheError("The vector cache is unavailable.") from None
        try:
            with _cache_errors():
                [version] = self._connection.execute("PRAGMA user_version").fetchone()
                if version != _FORMAT_VERSION:
                    raise VectorCacheError("The vector cache has another format.")
                rows = self._connection.execute(
                    "SELECT fingerprint FROM configuration"
                ).fetchall()
                if len(rows) != 1:
                    raise VectorCacheError("The vector cache is invalid.")
                self.fingerprint = rows[0][0]
        except VectorCacheError:
            self.close()
            raise

    def __enter__(self) -> Self:
        """Return the open cache."""
        return self

    def __exit__(self, *_exception: object) -> None:
        """Close the cache."""
        self.close()

    def close(self) -> None:
        """Release the file."""
        self._connection.close()

    def keys(self) -> set[str]:
        """Return every stored input hash, including those of invalid vectors."""
        with _cache_errors():
            return {
                key for (key,) in self._connection.execute("SELECT key FROM vectors")
            }

    def read(
        self, keys: Iterable[str], checkpoint: Callable[[], None]
    ) -> dict[str, NDArray[np.float32]]:
        """Return the valid vectors among the requested input hashes."""
        found = {}
        with _cache_errors():
            for key in keys:
                checkpoint()
                row = self._connection.execute(
                    "SELECT vector FROM vectors WHERE key = ?", (key,)
                ).fetchone()
                if row and (vector := _decode(row[0])) is not None:
                    found[key] = vector
        return found


def passage_inputs(
    passages: Iterable[Passage],
    lines: Mapping[str, tuple[str, ...]],
    model: Granite,
    checkpoint: Callable[[], None],
) -> list[list[tuple[str, EmbeddingPiece]]]:
    """Derive the hashed model inputs of each passage from its live source."""
    return [
        [
            (embedding_input_key(piece.text, model.fingerprint), piece)
            for piece in split_passage(
                passage, lines[passage.path], model.count_tokens, checkpoint=checkpoint
            )
        ]
        for passage in passages
    ]


def refresh_cache(
    policy: PathPolicy,
    embeddings: LocalEmbeddings,
    limits: Limits = DEFAULT_LIMITS,
    checkpoint: Callable[[], None] = lambda: None,
) -> RefreshResult:
    """Bring the cache in line with the notes that a search of the root can see.

    Any failure keeps the previous cache. The two scans share one search's
    entry and byte budgets, but there is no deadline.

    Args:
        policy: The policy for the authorized root.
        embeddings: The model and the cache directory of this root.
        limits: Scan limits.
        checkpoint: Raises to stop the refresh between passages and files.

    Returns:
        The number of vectors computed and reused.

    Raises:
        EmbeddingError: If the model fails, the notes change during the
            refresh, another refresh is running or the cache cannot be written.
        KnowledgeError: If the root cannot be scanned within the limits.
    """
    try:
        embeddings.cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _exclusive(embeddings.cache_dir):
            for abandoned in embeddings.cache_dir.glob(
                f"{_STAGING_PREFIX}*{_STAGING_SUFFIX}"
            ):
                abandoned.unlink()
            return _refresh(policy, embeddings, limits, checkpoint)
    except OSError, sqlite3.Error:
        raise VectorCacheError("The vector cache could not be written.") from None


def _refresh(
    policy: PathPolicy,
    embeddings: LocalEmbeddings,
    limits: Limits,
    checkpoint: Callable[[], None],
) -> RefreshResult:
    worker = embeddings.worker
    budget = SearchBudget(limits, checkpoint)
    before = scan_notes(policy, "", budget)
    model = worker.run_background(lambda loaded: loaded, checkpoint)
    inputs = {
        key: piece.text
        for pieces in passage_inputs(
            locate_scanned(before, checkpoint), before.lines, model, checkpoint
        )
        for key, piece in pieces
    }

    vectors: dict[str, NDArray[np.float32]] = {}
    current = False
    try:
        with VectorCache(embeddings.cache_dir) as cache:
            if cache.fingerprint == model.fingerprint:
                vectors = cache.read(inputs, checkpoint)
                current = len(vectors) == len(inputs) and cache.keys() == set(inputs)
    except VectorCacheError:
        # Rebuild from scratch rather than trust part of a broken cache.
        vectors = {}
    reused = len(vectors)
    if current:
        return RefreshResult(computed=0, reused=reused)

    for key, text in inputs.items():
        if key not in vectors:
            vectors[key] = worker.run_background(
                lambda loaded, text=text: loaded.embed_passage(text), checkpoint
            )

    descriptor, name = tempfile.mkstemp(
        prefix=_STAGING_PREFIX, suffix=_STAGING_SUFFIX, dir=embeddings.cache_dir
    )
    os.close(descriptor)
    staging = Path(name)
    try:
        _write(staging, model.fingerprint, vectors)
        if scan_notes(policy, "", budget, keep=set()) != before:
            raise VectorCacheError(
                "Notes changed during the refresh. The previous cache was kept."
            )
        with VectorCache(embeddings.cache_dir, staging.name) as staged:
            if (
                staged.fingerprint != model.fingerprint
                or staged.keys() != set(inputs)
                or len(staged.read(inputs, checkpoint)) != len(inputs)
            ):
                raise VectorCacheError("The new vector cache is invalid.")
        checkpoint()
        os.replace(staging, embeddings.cache_dir / CACHE_FILENAME)
    finally:
        staging.unlink(missing_ok=True)
    return RefreshResult(computed=len(inputs) - reused, reused=reused)


def _write(
    path: Path, fingerprint: str, vectors: Mapping[str, NDArray[np.float32]]
) -> None:
    with closing(sqlite3.connect(path)) as connection:
        # The staging file is disposable, so a journal file would add nothing.
        connection.execute("PRAGMA journal_mode = MEMORY")
        with connection:
            connection.execute(f"PRAGMA user_version = {_FORMAT_VERSION}")
            connection.execute("CREATE TABLE configuration(fingerprint TEXT NOT NULL)")
            connection.execute(
                "CREATE TABLE vectors("
                "key TEXT PRIMARY KEY, vector BLOB NOT NULL) WITHOUT ROWID"
            )
            connection.execute("INSERT INTO configuration VALUES (?)", (fingerprint,))
            connection.executemany(
                "INSERT INTO vectors VALUES (?, ?)",
                (
                    (key, vector.astype("<f4").tobytes())
                    for key, vector in vectors.items()
                ),
            )


def _decode(value: object) -> NDArray[np.float32] | None:
    """Return a stored vector, or None unless it is a finite unit vector."""
    import numpy as np

    if not isinstance(value, bytes) or len(value) != 4 * EMBEDDING_DIMENSIONS:
        return None
    vector = np.frombuffer(value, "<f4").astype(np.float32)
    # A finite norm near one also rules out nonfinite and zero vectors.
    norm = float(np.linalg.norm(vector.astype(np.float64)))
    return vector if abs(norm - 1) < 1e-3 else None


@contextmanager
def _cache_errors() -> Generator[None]:
    try:
        yield
    except sqlite3.Error:
        raise VectorCacheError("The vector cache is unreadable.") from None


@contextmanager
def _exclusive(directory: Path) -> Generator[None]:
    """Hold a lock that ends with the process, even after a crash."""
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise VectorCacheError(
                "Another refresh of this vector cache is running."
            ) from None
        yield
    finally:
        os.close(descriptor)
