"""Check that bounded model inputs preserve decoded passage text."""

from collections.abc import Iterable

import pytest

from knowledge_server.core.embedding_inputs import (
    EmbeddingInputTooLong,
    EmbeddingPiece,
    SourceSpan,
    split_passage,
)
from knowledge_server.core.passages import Passage, locate_passages


def _sections(lines: tuple[str, ...]) -> tuple[Passage, ...]:
    return locate_passages("Invented.md", "version", lines)


def _count(text: str) -> int:
    return len(text) + 2


def _slice(lines: tuple[str, ...], source: SourceSpan) -> str:
    start, end = source.start_line - 1, source.end_line - 1
    if start == end:
        return lines[start][source.start_offset : source.end_offset]
    return "\n".join(
        (
            lines[start][source.start_offset :],
            *lines[start + 1 : end],
            lines[end][: source.end_offset],
        )
    )


def _assert_coverage(
    lines: tuple[str, ...], section: Passage, pieces: Iterable[EmbeddingPiece]
) -> None:
    position = (section.start_line, 0)
    body = []
    for piece in pieces:
        source = piece.source
        assert (source.start_line, source.start_offset) == position
        position = source.end_line, source.end_offset
        part = _slice(lines, source)
        assert part and piece.text.endswith(part)
        body.append(part)
    assert position == (section.end_line, len(lines[section.end_line - 1]))
    assert "".join(body) == "\n".join(lines[section.start_line - 1 : section.end_line])


def test_complete_section_with_heading_context() -> None:
    """Use the title and ancestor once, with exact unnormalized source."""
    lines = ("# Guide", "## Repeat", "### Repeat", "数値é🙂\u2028test")
    (section,) = _sections(lines)
    (piece,) = split_passage(section, lines, _count)
    assert piece.text == "\n".join(lines)
    assert piece.source == SourceSpan(3, 0, 4, len(lines[3]))


def test_drops_repeated_context_before_splitting_source() -> None:
    """Keep a whole section by using its nearest ancestor as context."""
    lines = ("# " + "x" * 16384, "## Parent", "### Child", "Data")
    (section,) = _sections(lines)
    (piece,) = split_passage(section, lines, _count, max_tokens=26)
    assert piece.text == "## Parent\n### Child\nData"
    _assert_coverage(lines, section, (piece,))


def test_prefers_a_block_boundary_to_breaking_a_fence() -> None:
    """Keep a complete fenced block together even when line packing could fill more."""
    lines = ("abcdefg", "", "```", "# xyz", "```", "", "last")
    (section,) = _sections(lines)
    pieces = split_passage(section, lines, _count, max_tokens=21)
    assert [piece.text for piece in pieces] == [
        "abcdefg\n\n",
        "```\n# xyz\n```\n\nlast",
    ]
    _assert_coverage(lines, section, pieces)


def test_splits_table_lines_and_long_unicode_line() -> None:
    """Recover every table row, character in a fenced line and final exception."""
    lines = (
        "# 手順",
        "",
        "| 値 | 単位 |",
        "| - | - |",
        *(f"| 数値 {row} | m |" for row in range(40)),
        "",
        "```",
        "数値＋単位é🙂\u2028" * 80,
        "```",
        "",
        "最後の例外。",
    )
    (section,) = _sections(lines)
    pieces = split_passage(section, lines, _count, max_tokens=60)
    assert all(_count(piece.text) <= 60 for piece in pieces)
    assert any(piece.source.start_offset > 0 for piece in pieces)
    assert any(piece.text.startswith("# 手順\n| 数値") for piece in pieces)
    _assert_coverage(lines, section, pieces)


def test_oversized_section_heading_remains_source() -> None:
    """Preserve every character of a heading too large to use as context."""
    lines = ("# " + "見出し" * 256, "body", "")
    (section,) = _sections(lines)
    pieces = split_passage(section, lines, _count, max_tokens=20)
    assert len(pieces) > 2
    assert all(_count(piece.text) <= 20 for piece in pieces)
    _assert_coverage(lines, section, pieces)


def test_cannot_fit_one_character() -> None:
    """Reject a section if one source character exceeds the complete input limit."""
    lines = ("🙂",)
    (section,) = _sections(lines)
    with pytest.raises(EmbeddingInputTooLong):
        split_passage(section, lines, lambda text: len(text.encode()) + 2, max_tokens=5)


def test_checks_actual_input_instead_of_adding_token_counts() -> None:
    """A contextual input can tokenize differently from its separate parts."""
    lines = ("# Guide", "## Ref", "Text")
    (section,) = _sections(lines)

    def count(text: str) -> int:
        return 257 if text.startswith("# Guide\n## Ref") else _count(text)

    (piece,) = split_passage(section, lines, count)
    assert piece.text == "## Ref\nText"
    assert count(piece.text) <= 256


def test_long_lines_have_bounded_tokenizer_work() -> None:
    """Avoid retokenizing the entire unprocessed remainder for every split."""
    lines = ("x" * 65536,)
    (section,) = _sections(lines)
    measured = 0

    def count(text: str) -> int:
        nonlocal measured
        measured += len(text)
        return _count(text)

    pieces = split_passage(section, lines, count)
    assert measured < len(lines[0]) * 24
    _assert_coverage(lines, section, pieces)


def test_long_block_followed_by_empty_line() -> None:
    """The trailing LF belongs to one piece and adds no empty inputs."""
    lines = ("abc" * 10, "")
    (section,) = _sections(lines)
    pieces = split_passage(section, lines, _count, max_tokens=14)
    _assert_coverage(lines, section, pieces)
