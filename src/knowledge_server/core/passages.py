"""Locate Markdown sections and their context in a single version of a note."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from typing import NamedTuple

_LIST = re.compile(r"[ \t]*(?:[-+*]|[0-9]{1,9}[.)])[ \t]+")
_TABLE_CELL_RULE = re.compile(r":?-+:?")
_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]|$)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_FIELD = re.compile(r"([^\s:#][^:]*):(?:[ \t]|$)")


@dataclass(frozen=True, slots=True)
class Ancestor:
    """Point to an enclosing heading and any prose before its first child.

    Attributes:
        heading_line: One-based line of the heading.
        introduction_end: Last line before the first child, inclusive. The
            introduction starts after the heading. None if empty or blank.
    """

    heading_line: int
    introduction_end: int | None


@dataclass(frozen=True, slots=True)
class Passage:
    """Locate a section by one-based source lines, without copying its text.

    Attributes:
        path: Vault-relative note path.
        content_sha256: Hash of the original note bytes.
        start_line: First line, including the section heading when present.
        end_line: Last line, including any trailing blanks.
        title_line: Frontmatter title or first level-one heading, if present.
        metadata_lines: Source lines of frontmatter cues for this note.
        heading_line: Section heading, or None for text before any heading.
        ancestors: Enclosing headings, outermost first.
        next_heading_line: Where to continue reading, or None at end of note.
    """

    path: str
    content_sha256: str
    start_line: int
    end_line: int
    title_line: int | None
    metadata_lines: tuple[int, ...]
    heading_line: int | None
    ancestors: tuple[Ancestor, ...]
    next_heading_line: int | None


def locate_passages(
    path: str,
    content_sha256: str,
    lines: tuple[str, ...],
    *,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[Passage, ...]:
    """Find searchable sections in lines and a hash from the same bounded load.

    A heading with children and no introduction appears only in the
    children's ancestry. A heading without children stands on its own.
    The optional checkpoint may raise to interrupt either pass.
    """
    metadata_end, title, metadata = _frontmatter(lines, checkpoint)
    headings = list(_headings(lines, metadata_end, checkpoint))
    if title is None:
        title = next((line for line, level in headings if level == 1), None)

    # Level zero marks the preamble, which may be the whole note.
    if not headings or headings[0][0] > 1:
        headings.insert(0, (1, 0))
    headings.append((len(lines) + 1, 0))
    passages: list[Passage] = []
    parents: list[tuple[int, Ancestor]] = []
    for (start, level), (following, next_level) in pairwise(headings):
        if checkpoint is not None:
            checkpoint()
        while parents and parents[-1][0] >= level:
            parents.pop()
        end = following - 1
        body_start = start + 1 if level else start
        has_body = any(lines[i].strip() for i in range(body_start - 1, end))
        has_children = level > 0 and next_level > level
        if has_body or (level and not has_children):
            passages.append(
                Passage(
                    path=path,
                    content_sha256=content_sha256,
                    start_line=start,
                    end_line=end,
                    title_line=title,
                    metadata_lines=metadata,
                    heading_line=start if level else None,
                    ancestors=tuple(parent for _, parent in parents),
                    next_heading_line=following if next_level else None,
                )
            )
        if has_children:
            parents.append((level, Ancestor(start, end if has_body else None)))
    return tuple(passages)


def _frontmatter(
    lines: tuple[str, ...], checkpoint: Callable[[], None] | None
) -> tuple[int, int | None, tuple[int, ...]]:
    """Recognize a leading, closed metadata block without interpreting YAML."""
    if not lines or lines[0] != "---":
        return 0, None, ()
    title = None
    has_field = False
    cue = False
    metadata: list[int] = []
    for index in range(1, len(lines)):
        if checkpoint is not None:
            checkpoint()
        line = lines[index]
        if line in ("---", "..."):
            if has_field:
                return index + 1, title, tuple(metadata)
            break
        field = _FIELD.match(line)
        if field:
            has_field = True
            cue = field[1] in {"status", "tags", "date", "created", "updated"}
            if field[1] == "title":
                value = line[field.end() :].strip()
                if value and not value.startswith(("#", "|", ">")):
                    title = index + 1
        elif not line.strip() or line.lstrip().startswith("#"):
            continue
        elif not has_field or not line.startswith((" ", "\t", "- ")):
            break
        if cue:
            metadata.append(index + 1)
    return 0, None, ()


def heading_text(line: str) -> str:
    """Extract the label of a hash heading or a frontmatter title."""
    if heading := _HEADING.match(line):
        return line[heading.end() :].strip()
    return line.partition(":")[2].strip()


def opening_fence(line: str) -> str | None:
    """Return the marker of a valid opening code fence."""
    if (marker := _FENCE.match(line)) and (
        marker[1][0] == "~" or "`" not in line[marker.end() :]
    ):
        return marker[1]
    return None


def closes_fence(line: str, fence: str) -> bool:
    """Check whether a line closes the given opening fence."""
    marker = _FENCE.match(line)
    return bool(
        marker and marker[1].startswith(fence) and not line[marker.end() :].strip(" \t")
    )


def _headings(
    lines: tuple[str, ...], metadata_end: int, checkpoint: Callable[[], None] | None
) -> Iterator[tuple[int, int]]:
    """Yield each hash heading's line and level outside metadata and fences."""
    fence = None
    for index in range(metadata_end, len(lines)):
        if checkpoint is not None:
            checkpoint()
        line = lines[index]
        if fence:
            if closes_fence(line, fence):
                fence = None
        elif (fence := opening_fence(line)) is None and (
            heading := _HEADING.match(line)
        ):
            yield index + 1, len(heading[1])


class MarkdownBlock(NamedTuple):
    """Inclusive line range with an optional last table header line."""

    start: int
    end: int
    labels_end: int = 0


def markdown_blocks(
    passage: Passage, lines: tuple[str, ...], checkpoint: Callable[[], None]
) -> Iterator[MarkdownBlock]:
    """Group source lines into blocks for excerpts and embedding inputs."""
    number = passage.start_line
    if passage.heading_line == number:
        yield MarkdownBlock(number, number)
        number += 1

    while number <= passage.end_line:
        checkpoint()
        line = lines[number - 1]
        end = number
        labels_end = 0
        if fence := opening_fence(line):
            while end < passage.end_line:
                checkpoint()
                end += 1
                if closes_fence(lines[end - 1], fence):
                    break
        elif _table_start(lines, number, passage.end_line):
            labels_end = end = number + 1
            while end < passage.end_line and "|" in lines[end] and lines[end].strip():
                checkpoint()
                end += 1
        else:
            blank = not line.strip()
            is_list = bool(_LIST.match(line))
            while end < passage.end_line:
                checkpoint()
                following = lines[end]
                if blank:
                    if following.strip():
                        break
                elif (
                    not following.strip()
                    or opening_fence(following)
                    or _table_start(lines, end + 1, passage.end_line)
                    or (not is_list and _LIST.match(following))
                ):
                    break
                end += 1
        yield MarkdownBlock(number, end, labels_end)
        number = end + 1


def _table_start(lines: tuple[str, ...], number: int, end: int) -> bool:
    if number == end or "|" not in lines[number - 1]:
        return False
    rule = lines[number].strip().removeprefix("|").removesuffix("|")
    return all(
        _TABLE_CELL_RULE.fullmatch(cell.strip()) is not None for cell in rule.split("|")
    )
