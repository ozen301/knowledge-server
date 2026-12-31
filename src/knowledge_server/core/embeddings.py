"""Local Granite embeddings and direct vector scoring."""

import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

from knowledge_server.core.embedding_inputs import (
    EMBEDDING_CONTEXT_TEMPLATE_VERSION,
    PASSAGE_TOKEN_LIMIT,
    EmbeddingError,
    EmbeddingInputTooLong,
)

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray
    from tokenizers import Encoding


MODEL_FILENAME = "model_quint8_avx2.onnx"
MODEL_SHA256 = "f1fdd44e7e1ac51f12ab7957c7bd092e064d596c288513bf9d326842f669edee"
TOKENIZER_FILENAME = "tokenizer.json"
TOKENIZER_SHA256 = "0087c868b33bad550a78a08d19798cfd7f713cde4f020803b8f51f405503e15f"
EMBEDDING_DIMENSIONS = 768
QUERY_TOKEN_LIMIT = 32768
_OUTPUT_NAME = "last_hidden_state"


class Granite:
    """Verify and load the pinned Granite model and tokenizer on demand."""

    def __init__(self, model_dir: Path) -> None:
        """Load local assets into a two-thread CPU session."""
        model_path = model_dir / MODEL_FILENAME
        tokenizer_path = model_dir / TOKENIZER_FILENAME
        _verify_asset(model_path, MODEL_SHA256)
        _verify_asset(tokenizer_path, TOKENIZER_SHA256)

        # ONNX Runtime reads this setting at import, before session settings apply.
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        try:
            import numpy as np
            import onnxruntime as ort
            import tokenizers

            tokenizer = tokenizers.Tokenizer.from_file(str(tokenizer_path))
            tokenizer.padding = None
            tokenizer.truncation = None
            self._tokenizer = tokenizer.compile()
            ort.set_default_logger_severity(4)
            options = ort.SessionOptions()
            options.log_severity_level = 4
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            self._session = ort.InferenceSession(
                model_path,
                sess_options=options,
                providers=["CPUExecutionProvider"],
                enable_fallback=False,
                read_config_from_model=False,
            )
        except Exception:  # noqa: BLE001 - native errors may include private input
            raise EmbeddingError(
                "Could not load the local embedding runtime."
            ) from None

        configuration = {
            "model": MODEL_SHA256,
            "precision": "uint8-avx2",
            "tokenizer": TOKENIZER_SHA256,
            "input": "no prompt prefix, special tokens, no padding or truncation",
            "context_template": EMBEDDING_CONTEXT_TEMPLATE_VERSION,
            "pooling": f"first token of {_OUTPUT_NAME}",
            "normalization": "L2 float64 norm, float32 result",
            "dimensions": EMBEDDING_DIMENSIONS,
            "onnxruntime": ort.__version__,
            "numpy": np.__version__,
            "tokenizers": tokenizers.__version__,
        }
        self._fingerprint = hashlib.sha256(
            json.dumps(configuration, sort_keys=True).encode("utf-8")
        ).hexdigest()

    @property
    def fingerprint(self) -> str:
        """Identify the configuration compatible with vectors from this session."""
        return self._fingerprint

    def count_tokens(self, text: str) -> int:
        """Count the complete input including special tokens."""
        return len(self._encode(text).ids)

    def embed_passage(self, text: str) -> NDArray[np.float32]:
        """Embed complete passage text within the passage token limit."""
        return self._embed(text, PASSAGE_TOKEN_LIMIT)

    def embed_query(self, text: str) -> NDArray[np.float32]:
        """Embed the intact query within the total model token limit."""
        return self._embed(text, QUERY_TOKEN_LIMIT)

    def _encode(self, text: str) -> Encoding:
        try:
            return self._tokenizer.encode(text, add_special_tokens=True)
        except Exception:  # noqa: BLE001 - native errors may include private input
            raise EmbeddingError("Could not tokenize the embedding input.") from None

    def _embed(self, text: str, limit: int) -> NDArray[np.float32]:
        import numpy as np

        encoding = self._encode(text)
        ids = encoding.ids
        if len(ids) > limit:
            raise EmbeddingInputTooLong("Embedding input exceeds its token limit.")
        inputs = {
            "input_ids": np.array([ids], dtype=np.int64),
            "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
        }
        try:
            [hidden] = self._session.run([_OUTPUT_NAME], inputs)
        except Exception:  # noqa: BLE001 - native errors may include private input
            raise EmbeddingError("Local embedding inference failed.") from None
        if (
            not isinstance(hidden, np.ndarray)
            or hidden.shape != (1, len(ids), EMBEDDING_DIMENSIONS)
            or not len(ids)
            or hidden.dtype != np.float32
            or not np.isfinite(hidden).all()
        ):
            raise EmbeddingError("Invalid local embedding output.")
        first_token = hidden[0, 0].astype(np.float64)
        norm = np.linalg.norm(first_token)
        if norm == 0:
            raise EmbeddingError("Local embedding output has zero norm.")
        return (first_token / norm).astype(np.float32)


def embedding_input_key(text: str, fingerprint: str) -> str:
    """Hash the exact input together with its embedding configuration."""
    return hashlib.sha256(f"{fingerprint}\0{text}".encode()).hexdigest()


def score_vectors(
    query: NDArray[np.float32], passages: NDArray[np.float32]
) -> NDArray[np.float32]:
    """Score a normalized query against a matrix of normalized passage vectors."""
    import numpy as np

    if (
        query.shape != (EMBEDDING_DIMENSIONS,)
        or passages.ndim != 2
        or passages.shape[1] != EMBEDDING_DIMENSIONS
        or query.dtype != np.float32
        or passages.dtype != np.float32
        or not np.isfinite(query).all()
        or not np.isfinite(passages).all()
        or not query.any()
        or not passages.any(axis=1).all()
    ):
        raise EmbeddingError("Invalid vectors for embedding scoring.")
    return passages @ query


def _verify_asset(path: Path, expected: str) -> None:
    try:
        if not path.is_file():
            raise EmbeddingError("A pinned embedding asset is missing or unreadable.")
        with path.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        raise EmbeddingError(
            "A pinned embedding asset is missing or unreadable."
        ) from None
    if actual != expected:
        raise EmbeddingError("A pinned embedding asset did not pass verification.")
