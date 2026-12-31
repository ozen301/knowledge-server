"""Fit Markdown passages to the model while retaining source coordinates."""

from bisect import bisect_right
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import accumulate

from knowledge_server.core.passages import Passage, markdown_blocks

PASSAGE_TOKEN_LIMIT = 256
EMBEDDING_CONTEXT_TEMPLATE_VERSION = 1


class EmbeddingError(RuntimeError):
    """Local embeddings could not be computed."""


class EmbeddingInputTooLong(EmbeddingError):
    """The input cannot fit the model's token limit."""


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Locate a contiguous, half-open range of decoded source text.

    Attributes:
        start_line: One-based line at the start of the range.
        start_offset: Zero-based character offset within the start line.
        end_line: One-based line at the exclusive end of the range.
        end_offset: Zero-based character offset within the end line. A span
            ending at offset zero of a later line includes the preceding LF.
    """

    start_line: int
    start_offset: int
    end_line: int
    end_offset: int


@dataclass(frozen=True, slots=True)
class EmbeddingPiece:
    """Retain the model input and its source within the passage.

    Attributes:
        text: Source text with any repeated context at the start.
        source: Coordinates of the unmodified source suffix.
    """

    text: str
    source: SourceSpan


def split_passage(
    passage: Passage,
    lines: tuple[str, ...],
    count_tokens: Callable[[str], int],
    *,
    max_tokens: int = PASSAGE_TOKEN_LIMIT,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[EmbeddingPiece, ...]:
    """Fit a passage using token counts that include all model overhead.

    Take whole blocks where possible, then whole lines and character spans.
    Retain as much heading context as will fit with each source span.
    Raise EmbeddingInputTooLong if no valid split can cover the source.
    """
    source_lines = lines[passage.start_line - 1 : passage.end_line]
    body = "\n".join(source_lines)
    line_starts = (0, *accumulate(len(line) + 1 for line in source_lines[:-1]))
    line_ends = (*line_starts[1:], len(body))

    def check() -> None:
        if checkpoint is not None:
            checkpoint()

    def fits(text: str) -> bool:
        check()
        return count_tokens(text) <= max_tokens

    headings = dict.fromkeys(
        (
            passage.title_line,
            *(ancestor.heading_line for ancestor in passage.ancestors),
            passage.heading_line,
        )
    )
    context = tuple(
        (line, prefix)
        for line in headings
        if line is not None and fits(prefix := lines[line - 1] + "\n")
    )

    def piece(start: int, end: int) -> EmbeddingPiece:
        first = bisect_right(line_starts, start) - 1
        last = bisect_right(line_starts, end) - 1
        span = SourceSpan(
            passage.start_line + first,
            start - line_starts[first],
            passage.start_line + last,
            end - line_starts[last],
        )
        text = body[start:end]
        for line, prefix in reversed(context):
            if (line < span.start_line or line > passage.end_line) and fits(
                prefix + text
            ):
                text = prefix + text
        return EmbeddingPiece(text, span)

    if fits(body):
        return (piece(0, len(body)),)

    def pack(start: int, ends: Sequence[int]) -> Iterator[tuple[int, int, bool]]:
        index = 0
        while index < len(ends):
            length = _fitting_prefix(
                len(ends) - index,
                lambda length, start=start, index=index: fits(
                    body[start : ends[index + length - 1]]
                ),
            )
            following = index + max(length, 1)
            end = ends[following - 1]
            # A trailing empty line shares its end with the preceding LF.
            if end > start:
                yield start, end, bool(length)
            start, index = end, following

    block_ends = tuple(
        line_ends[block.end - passage.start_line]
        for block in markdown_blocks(passage, lines, check)
    )
    pieces: list[EmbeddingPiece] = []
    for start, end, fits_block in pack(0, block_ends):
        if fits_block:
            pieces.append(piece(start, end))
            continue
        first = bisect_right(line_ends, start)
        last = bisect_right(line_ends, end)
        for line_start, line_end, fits_line in pack(start, line_ends[first:last]):
            if fits_line:
                pieces.append(piece(line_start, line_end))
                continue
            for left, right, fits_span in pack(
                line_start, range(line_start + 1, line_end + 1)
            ):
                if not fits_span:
                    raise EmbeddingInputTooLong(
                        "Passage input exceeds the token limit."
                    )
                pieces.append(piece(left, right))
    return tuple(pieces)


def _fitting_prefix(length: int, fits: Callable[[int], bool]) -> int:
    # Bound the work on a long remainder by growing from the current start.
    best, probe = 0, 1
    while fits(probe):
        best = probe
        if best == length:
            return best
        probe = min(length, 2 * probe)
    while best + 1 < probe:
        middle = (best + probe) // 2
        if fits(middle):
            best = middle
        else:
            probe = middle
    return best
