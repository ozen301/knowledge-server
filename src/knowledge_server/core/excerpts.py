"""Fit numbered evidence from verified notes into the passage result."""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import partial
from itertools import chain
from typing import Literal, NamedTuple

from knowledge_server.core.limits import Limits
from knowledge_server.core.models import (
    DomainErrorCode,
    KnowledgeError,
    LineRange,
    PassageExcerpt,
    PassageNote,
    PassageSearchResult,
    SourceLine,
)
from knowledge_server.core.passage_scan import VerifiedPassages
from knowledge_server.core.passages import (
    MarkdownBlock,
    Passage,
    heading_text,
    markdown_blocks,
)
from knowledge_server.core.terms import lexical_terms

_MAX_INTRO_BYTES = 1024


class _Range(NamedTuple):
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Ranking:
    """How ranking chose the verified passages.

    Attributes:
        method: The ranking that ran over the whole scope.
        truncated: Whether ranking dropped candidates.
        pieces: For a passage chosen by its vector, the first and last line of
            the piece that matched.
    """

    method: Literal["hybrid", "bm25"]
    truncated: bool
    pieces: Mapping[Passage, tuple[int, int]]


@dataclass(frozen=True, slots=True)
class _Selection:
    passage: Passage
    ranges: tuple[_Range, ...]
    block_starts: frozenset[int]
    block_ends: frozenset[int]
    next_heading_text: bool = False


def render_passages(
    verified: VerifiedPassages,
    queries: list[str],
    ranking: Ranking,
    limits: Limits,
    checkpoint: Callable[[], None],
) -> PassageSearchResult:
    """Fit short hits before adding context, counting compact UTF-8 JSON bytes."""
    terms = {term for query in queries for term in lexical_terms(query)}
    truncated = ranking.truncated
    chosen: list[_Selection] = []

    def assemble() -> PassageSearchResult:
        by_path: dict[str, list[_Selection]] = {}
        for selection in chosen:
            by_path.setdefault(selection.passage.path, []).append(selection)
        return PassageSearchResult(
            notes=[
                _render_note(selections, verified.lines[path])
                for path, selections in by_path.items()
            ],
            method=ranking.method,
            fallback=None if ranking.method == "hybrid" else "semantic_unavailable",
            coverage=verified.coverage,
            skipped=verified.skipped,
            truncated=truncated,
        )

    def fits() -> bool:
        checkpoint()
        return (
            len(assemble().model_dump_json().encode())
            <= limits.max_passage_result_bytes
        )

    def update(index: int, candidate: _Selection) -> bool:
        previous = chosen[index]
        chosen[index] = candidate
        if fits():
            return True
        chosen[index] = previous
        return False

    def update_ranges(index: int, ranges: tuple[_Range, ...]) -> bool:
        return update(index, replace(chosen[index], ranges=ranges))

    anchors: list[tuple[int, _Range, tuple[MarkdownBlock, ...]]] = []
    for passage in verified.passages:
        lines = verified.lines[passage.path]
        blocks = tuple(markdown_blocks(passage, lines, checkpoint))
        complete = _Range(passage.start_line, passage.end_line)
        piece = ranking.pieces.get(passage)
        anchor = _anchor(
            passage, lines, terms, _Range(*piece) if piece else complete, checkpoint
        )
        block = next(block for block in blocks if block.start <= anchor <= block.end)
        chosen.append(
            _Selection(
                passage,
                _with_labels(block, anchor, anchor),
                frozenset(block.start for block in blocks),
                frozenset(block.end for block in blocks),
            )
        )
        if fits() or update_ranges(len(chosen) - 1, (complete,)):
            match = _Range(*piece) if piece else _Range(anchor, anchor)
            anchors.append((anchor, match, blocks))
        else:
            chosen.pop()
            truncated = True

    for index, (anchor, match, blocks) in enumerate(anchors):
        _expand(
            chosen[index].passage,
            anchor,
            match,
            blocks,
            partial(update_ranges, index),
        )

    for index, selection in enumerate(chosen):
        passage = selection.passage
        lines = verified.lines[passage.path]
        if passage.ancestors:
            parent = passage.ancestors[-1]
            start = parent.heading_line + 1
            end = parent.introduction_end
            if end is not None and _short_intro(lines, start, end):
                intro = _Range(start, end)
                with_intro = replace(selection, ranges=(intro, *selection.ranges))
                if update(index, with_intro):
                    selection = with_intro
        if passage.next_heading_line is not None:
            update(index, replace(selection, next_heading_text=True))

    result = assemble()
    # Metadata must never displace a selected passage or split a field.
    cues = {item.passage.path: item.passage.metadata_lines for item in chosen}
    for note in result.notes:
        lines = verified.lines[note.path]
        remaining = limits.max_passage_result_bytes - len(
            result.model_dump_json().encode()
        )
        for number in cues[note.path]:
            checkpoint()
            line = SourceLine(line=number, text=lines[number - 1])
            remaining -= len(line.model_dump_json().encode()) + bool(note.metadata)
            if remaining < 0:
                note.metadata.clear()
                break
            note.metadata.append(line)
    # The configured limit always has room for the empty response envelope.
    if len(result.model_dump_json().encode()) > limits.max_passage_result_bytes:
        raise KnowledgeError(DomainErrorCode.SEARCH_LIMIT_EXCEEDED)
    checkpoint()
    return result


def _short_intro(lines: tuple[str, ...], start: int, end: int) -> bool:
    if end - start >= _MAX_INTRO_BYTES:
        return False
    return (
        sum(len(line.encode()) + 1 for line in lines[start - 1 : end])
        <= _MAX_INTRO_BYTES
    )


def _anchor(
    passage: Passage,
    lines: tuple[str, ...],
    terms: set[str],
    within: _Range,
    checkpoint: Callable[[], None],
) -> int:
    anchor, high_score = within.start, 0
    for number in range(within.start, within.end + 1):
        checkpoint()
        score = len(terms.intersection(lexical_terms(lines[number - 1])))
        if score > high_score or (
            score and score == high_score and anchor == passage.heading_line
        ):
            anchor, high_score = number, score
            if score == len(terms) and anchor != passage.heading_line:
                break
    return anchor


def _with_labels(block: MarkdownBlock, start: int, end: int) -> tuple[_Range, ...]:
    if not block.labels_end:
        return (_Range(start, end),)
    if start <= block.labels_end + 1:
        return (_Range(block.start, max(end, block.labels_end)),)
    return (_Range(block.start, block.labels_end), _Range(start, end))


def _expand(
    passage: Passage,
    anchor: int,
    match: _Range,
    blocks: tuple[MarkdownBlock, ...],
    fit: Callable[[tuple[_Range, ...]], bool],
) -> None:
    """Grow from the anchor to the end of the match, then backward, then onward."""
    if fit((_Range(passage.start_line, passage.end_line),)):
        return

    index = next(
        i for i, block in enumerate(blocks) if block.start <= anchor <= block.end
    )
    block = blocks[index]
    if not fit((_Range(block.start, block.end),)):
        # When the matching block is too large, retain as many whole lines as fit.
        last = anchor + _longest_prefix(
            min(match.end, block.end) - anchor,
            lambda size: fit(_with_labels(block, anchor, anchor + size)),
        )
        before = _longest_prefix(
            anchor - block.start,
            lambda size: fit(_with_labels(block, anchor - size, last)),
        )
        _longest_prefix(
            block.end - last,
            lambda size: fit(_with_labels(block, anchor - before, last + size)),
        )
        return

    matched = sum(anchor < block.start <= match.end for block in blocks)
    last = index + _longest_prefix(
        matched,
        lambda size: fit((_Range(block.start, blocks[index + size].end),)),
    )
    before = _longest_prefix(
        index,
        lambda size: fit((_Range(blocks[index - size].start, blocks[last].end),)),
    )
    _longest_prefix(
        len(blocks) - last - 1,
        lambda size: fit(
            (_Range(blocks[index - before].start, blocks[last + size].end),)
        ),
    )


def _longest_prefix(length: int, fit: Callable[[int], bool]) -> int:
    if length == 0 or fit(length):
        return length
    best = 0
    while best + 1 < length:
        middle = (best + length) // 2
        if fit(middle):
            best = middle
        else:
            length = middle
    return best


def _render_note(selections: list[_Selection], lines: tuple[str, ...]) -> PassageNote:
    merged: list[tuple[_Range, set[int]]] = []
    for span, index in sorted(
        (span, index)
        for index, source in enumerate(selections)
        for span in source.ranges
    ):
        if merged and span.start <= merged[-1][0].end:
            previous, contributors = merged[-1]
            contributors.add(index)
            merged[-1] = (
                _Range(previous.start, max(previous.end, span.end)),
                contributors,
            )
        else:
            merged.append((span, {index}))

    passages = []
    for span, contributors in sorted(merged, key=lambda item: (min(item[1]), item[0])):
        sources = [selections[index] for index in sorted(contributors)]
        tails = [source for source in sources if source.ranges[-1].end <= span.end]
        heading_lines: set[int] = set()
        context: list[_Range] = []
        partial = False
        for source in sources:
            passage = source.passage
            heading_lines.update(parent.heading_line for parent in passage.ancestors)
            if passage.title_line is not None:
                heading_lines.add(passage.title_line)
            if passage.heading_line is not None and span.end >= passage.start_line:
                heading_lines.add(passage.heading_line)
            partial |= (
                passage.start_line < span.start <= passage.end_line
                and span.start not in source.block_starts
            ) or (
                passage.start_line <= span.end < passage.end_line
                and span.end not in source.block_ends
            )
        for source in tails:
            passage = source.passage
            context.append(_Range(passage.start_line, passage.end_line))
            context.extend(
                _Range(parent.heading_line + 1, parent.introduction_end)
                for parent in passage.ancestors
                if parent.introduction_end is not None
            )
        omitted = _omitted(context, [covered for covered, _ in merged])
        navigation = max(
            (
                source
                for source in tails
                if source.passage.next_heading_line is not None
            ),
            key=lambda source: source.passage.end_line,
            default=None,
        )
        next_line = navigation.passage.next_heading_line if navigation else None
        passages.append(
            PassageExcerpt(
                start_line=span.start,
                end_line=span.end,
                text="\n".join(
                    f"{number}\t{lines[number - 1]}"
                    for number in range(span.start, span.end + 1)
                ),
                headings=[
                    SourceLine(line=number, text=heading_text(lines[number - 1]))
                    for number in sorted(heading_lines)
                    if not span.start <= number <= span.end
                ],
                omitted=omitted,
                partial=partial,
                next_heading_line=next_line,
                next_heading=(
                    lines[next_line - 1]
                    if next_line is not None
                    and navigation
                    and navigation.next_heading_text
                    else None
                ),
            )
        )
    first = selections[0].passage
    return PassageNote(
        path=first.path, content_sha256=first.content_sha256, passages=passages
    )


def _omitted(context: list[_Range], covered: list[_Range]) -> list[LineRange]:
    ranges = sorted(set(chain.from_iterable(_gaps(span, covered) for span in context)))
    merged: list[_Range] = []
    for span in ranges:
        if merged and span.start <= merged[-1].end + 1:
            previous = merged[-1]
            merged[-1] = _Range(previous.start, max(previous.end, span.end))
        else:
            merged.append(span)
    return [LineRange(start_line=span.start, end_line=span.end) for span in merged]


def _gaps(span: _Range, covered: list[_Range]) -> Iterator[_Range]:
    start = span.start
    for other in covered:
        if other.end < start:
            continue
        if other.start > span.end:
            break
        if start < other.start:
            yield _Range(start, other.start - 1)
        start = other.end + 1
    if start <= span.end:
        yield _Range(start, span.end)
