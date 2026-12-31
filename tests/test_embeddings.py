"""Tests for local embedding inference and scoring."""

import hashlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from tokenizers import (
    Padding,
    Tokenizer,
    Truncation,
    models,
    pre_tokenizers,
    processors,
)

from knowledge_server.core import embeddings
from knowledge_server.core.embedding_inputs import EmbeddingError, EmbeddingInputTooLong
from knowledge_server.core.embeddings import Granite, embedding_input_key, score_vectors


@pytest.fixture
def model_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pin an invented graph and a tokenizer with default truncation and padding."""
    tokenizer = Tokenizer(
        models.WordLevel({"[UNK]": 0, "[CLS]": 1, "text": 2}, "[UNK]")
    )
    tokenizer.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    tokenizer.post_processor = processors.TemplateProcessing(
        single=[{"ids": [1]}, {"seq": "A"}]
    )
    tokenizer.truncation = Truncation(max_length=2)
    tokenizer.padding = Padding(length=5)
    tokenizer.save(str(tmp_path / "tokenizer.json"))
    (tmp_path / "model_quint8_avx2.onnx").write_bytes(b"invented model")
    for filename, attribute in (
        ("model_quint8_avx2.onnx", "MODEL_SHA256"),
        ("tokenizer.json", "TOKENIZER_SHA256"),
    ):
        monkeypatch.setattr(
            embeddings,
            attribute,
            hashlib.sha256((tmp_path / filename).read_bytes()).hexdigest(),
        )
    return tmp_path


class FakeSession:
    """Return dissimilar first and later token vectors from a local graph."""

    def __init__(self) -> None:
        """Record the graph inputs and use deterministic outputs."""
        self.calls: list[tuple[list[str], dict[str, NDArray[np.int64]]]] = []
        self.make_output: Callable[[int], NDArray[np.float32]] = self._valid_output

    def run(
        self, outputs: list[str], inputs: dict[str, NDArray[np.int64]]
    ) -> list[NDArray[np.float32]]:
        """Record one inference and return its hidden states."""
        self.calls.append((outputs, inputs))
        return [self.make_output(inputs["input_ids"].shape[1])]

    @staticmethod
    def _valid_output(tokens: int) -> NDArray[np.float32]:
        output = np.ones((1, tokens, 768), dtype=np.float32)
        output[0, 0] = 0
        output[0, 0, :2] = [3, 4]
        return output


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> FakeSession:
    """Intercept the inference session and check the runtime configuration."""
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "1")
    import onnxruntime as ort

    session = FakeSession()

    def make_session(
        path: Path,
        *,
        sess_options: ort.SessionOptions,
        providers: list[str],
        enable_fallback: bool,
        read_config_from_model: bool,
    ) -> FakeSession:
        assert Path(path).name == "model_quint8_avx2.onnx"
        assert providers == ["CPUExecutionProvider"]
        assert not read_config_from_model
        assert enable_fallback is False
        assert sess_options.intra_op_num_threads == 2
        assert (
            sess_options.get_session_config_entry("session.intra_op.allow_spinning")
            == "0"
        )
        return session

    monkeypatch.setattr(ort, "InferenceSession", make_session)
    return session


def test_import_does_not_load_local_inference_runtimes() -> None:
    """Import the embedding interface without loading heavy dependencies."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import knowledge_server.core.embeddings; "
                "assert {'onnxruntime', 'tokenizers', 'numpy'}.isdisjoint(sys.modules)"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_first_token_pooling_and_exact_input(
    model_dir: Path, session: FakeSession
) -> None:
    """Normalize the first token and pass measured tokens unchanged into the graph."""
    model = Granite(model_dir)
    assert model.count_tokens("text text") == 3
    vector = model.embed_passage("text text")
    np.testing.assert_array_equal(model.embed_query("text text"), vector)
    assert vector.shape == (768,)
    assert vector.dtype == np.float32
    np.testing.assert_allclose(vector[:2], [0.6, 0.8])
    assert not vector[2:].any()
    for outputs, inputs in session.calls:
        assert outputs == ["last_hidden_state"]
        assert set(inputs) == {"input_ids", "attention_mask"}
        np.testing.assert_array_equal(inputs["input_ids"], [[1, 2, 2]])
        np.testing.assert_array_equal(inputs["attention_mask"], [[1, 1, 1]])
        assert all(tensor.dtype == np.int64 for tensor in inputs.values())


def test_token_caps_include_special_tokens(
    model_dir: Path, session: FakeSession
) -> None:
    """Accept complete boundary inputs and stop oversized ones before inference."""
    model = Granite(model_dir)
    for embed, limit in ((model.embed_passage, 256), (model.embed_query, 32768)):
        assert model.count_tokens("text " * limit) == limit + 1
        embed("text " * (limit - 1))
        assert session.calls[-1][1]["input_ids"].shape == (1, limit)
        calls = len(session.calls)
        with pytest.raises(EmbeddingInputTooLong):
            embed("text " * limit)
        assert len(session.calls) == calls


@pytest.mark.parametrize("filename", ["model_quint8_avx2.onnx", "tokenizer.json"])
@pytest.mark.parametrize("missing", [True, False])
def test_rejects_unverified_assets_before_loading(
    model_dir: Path, monkeypatch: pytest.MonkeyPatch, filename: str, missing: bool
) -> None:
    """Require both pinned files before invoking either loader."""
    asset = model_dir / filename
    if missing:
        asset.unlink()
    else:
        asset.write_bytes(b"unverified contents")

    def unexpected_load(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Runtime received an unverified model directory")

    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "1")
    monkeypatch.setattr("onnxruntime.InferenceSession", unexpected_load)
    monkeypatch.setattr(Tokenizer, "from_file", unexpected_load)
    with pytest.raises(EmbeddingError) as error:
        Granite(model_dir)
    assert str(model_dir) not in str(error.value)


@pytest.mark.parametrize(
    "invalid", ["batch", "sequence", "dimensions", "zero", "nan", "inf"]
)
def test_rejects_invalid_model_output(
    model_dir: Path, session: FakeSession, invalid: str
) -> None:
    """Reject unexpected output shape and invalid pooled values."""
    shapes = {"batch": (2, 2, 768), "sequence": (1, 1, 768), "dimensions": (1, 2, 767)}
    fill = {"zero": 0, "nan": np.nan, "inf": np.inf}
    session.make_output = lambda _: np.full(
        shapes.get(invalid, (1, 2, 768)), fill.get(invalid, 1), np.float32
    )
    with pytest.raises(EmbeddingError):
        Granite(model_dir).embed_query("text")


def test_runtime_error_omits_private_details(
    model_dir: Path, session: FakeSession
) -> None:
    """Translate inference exceptions without displaying their original message."""
    private = "private query and file path"

    def fail(_tokens: int) -> NDArray[np.float32]:
        raise RuntimeError(private)

    session.make_output = fail
    with pytest.raises(EmbeddingError) as error:
        Granite(model_dir).embed_query(private)
    assert private not in str(error.value)
    assert error.value.__suppress_context__


def test_fingerprint_and_exact_input_key(
    model_dir: Path, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Include runtime and template compatibility and distinguish byte-exact inputs."""
    fingerprint = Granite(model_dir).fingerprint
    assert Granite(model_dir).fingerprint == fingerprint
    text = "e\u0301\n"
    key = embedding_input_key(text, fingerprint)
    assert len(bytes.fromhex(key)) == 32
    assert embedding_input_key(text, fingerprint) == key
    assert embedding_input_key("é\n", fingerprint) != key
    assert embedding_input_key("e\u0301", fingerprint) != key

    monkeypatch.setattr(embeddings, "EMBEDDING_CONTEXT_TEMPLATE_VERSION", 2)
    new_template = Granite(model_dir).fingerprint
    assert new_template != fingerprint
    assert embedding_input_key(text, new_template) != key
    monkeypatch.setattr("onnxruntime.__version__", "99.0.0")
    assert Granite(model_dir).fingerprint != new_template


def test_scores_vectors_by_dot_product() -> None:
    """Return one float32 dot product per passage in input order."""
    query = np.zeros(768, dtype=np.float32)
    query[:2] = [0.6, 0.8]
    passages = np.zeros((3, 768), dtype=np.float32)
    passages[:, :2] = [[-1, 0], [0.6, 0.8], [0.8, -0.6]]
    scores = score_vectors(query, passages)
    assert scores.dtype == np.float32
    np.testing.assert_allclose(scores, [-0.6, 1, 0], atol=1e-7)
    assert score_vectors(query, passages[:0]).shape == (0,)


@pytest.mark.parametrize("invalid", ["shape", "zero", "nan", "inf"])
def test_rejects_invalid_score_inputs(invalid: str) -> None:
    """Reject vectors whose shape or values cannot support a valid score."""
    query = np.zeros(768, dtype=np.float32)
    query[0] = 1
    passage = np.ones(768, dtype=np.float32)
    if invalid == "shape":
        passage = passage[:767]
    else:
        passage[:] = {"zero": 0, "nan": np.nan, "inf": np.inf}[invalid]
    with pytest.raises(EmbeddingError):
        score_vectors(query, passage[np.newaxis, :])
