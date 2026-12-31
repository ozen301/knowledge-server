"""Check passage excerpts against invented Markdown and compact result limits."""

from dataclasses import replace

from knowledge_server.core.excerpts import Ranking, render_passages
from knowledge_server.core.limits import DEFAULT_LIMITS
from knowledge_server.core.models import PassageSearchResult, SearchSkipped
from knowledge_server.core.passage_scan import VerifiedPassages
from knowledge_server.core.passages import locate_passages


def _render(
    notes: dict[str, tuple[str, ...]],
    hits: list[tuple[str, int]],
    queries: list[str],
    budget: int = DEFAULT_LIMITS.max_passage_result_bytes,
) -> PassageSearchResult:
    sections = {
        (path, passage.start_line): passage
        for path, lines in notes.items()
        for passage in locate_passages(path, "a" * 64, lines)
    }
    verified = VerifiedPassages(
        "current", tuple(sections[hit] for hit in hits), notes, SearchSkipped()
    )
    result = render_passages(
        verified,
        queries,
        Ranking("bm25", False, {}),
        replace(DEFAULT_LIMITS, max_passage_result_bytes=budget),
        lambda: None,
    )
    assert len(result.model_dump_json().encode("utf-8")) <= budget
    return result


def test_complete_sections_merge_overlapping_parent_intro() -> None:
    """Return source lines only once when a ranked section covers an introduction."""
    lines = (
        "# Travels",
        "Leave a note before leaving.",
        "",
        "## Rail",
        "Keep the paper ticket.",
        "## Sea",
        "Bring a flag.",
    )
    result = _render(
        {"Travel.md": lines}, [("Travel.md", 4), ("Travel.md", 1)], ["ticket"]
    )

    note = result.notes[0]
    assert note.content_sha256 == "a" * 64
    ranges = [(excerpt.start_line, excerpt.end_line) for excerpt in note.passages]
    covered = [line for start, end in ranges for line in range(start, end + 1)]
    assert sorted(covered) == [1, 2, 3, 4, 5]
    assert not result.truncated
    section = next(excerpt for excerpt in note.passages if excerpt.end_line == 5)
    assert section.text.endswith("4\t## Rail\n5\tKeep the paper ticket.")
    assert section.omitted == []
    assert section.next_heading_line == 6
    assert section.next_heading == "## Sea"


def test_parent_introduction_has_numbered_source_and_higher_one_is_pointed_to() -> None:
    """Include the nearest short introduction and point to a higher introduction."""
    lines = (
        "# Parent",
        "The outer warning applies.",
        "## Branch",
        "Read the current instructions.",
        "",
        "### Answer",
        "Current answer.",
    )
    result = _render({"Note.md": lines}, [("Note.md", 6)], ["answer"])

    passages = result.notes[0].passages
    assert any("4\tRead the current instructions." in item.text for item in passages)
    introduction = next(item for item in passages if item.start_line == 4)
    assert [heading.line for heading in introduction.headings] == [1, 3]
    answer = next(item for item in passages if item.end_line == 7)
    assert any(item.line == 1 and item.text == "Parent" for item in answer.headings)
    assert [(item.start_line, item.end_line) for item in answer.omitted] == [(2, 2)]


def test_short_anchors_fit_in_rank_order_before_expansion() -> None:
    """Reserve room for short hits and keep a pointer to an oversized next heading."""
    notes = {
        "First.md": (
            "# First",
            "Very long earlier paragraph " + "摩" * 500,
            "",
            "Café model",
            "",
            'Some context with escaped characters \\ and "',
            "## " + "長" * 500,
        ),
        "Second.md": ("# Second", "Second model"),
    }
    result = _render(
        notes, [("First.md", 1), ("Second.md", 1)], ["Cafe\u0301", "model"], 800
    )

    assert [item.path for item in result.notes] == ["First.md", "Second.md"]
    excerpt = result.notes[0].passages[0]
    assert "4\tCafé model" in excerpt.text
    assert all("Very long" not in item.text for item in result.notes[0].passages)
    assert excerpt.next_heading_line == 7
    assert excerpt.next_heading is None
    assert not result.truncated


def test_partial_table_keeps_labels_as_separate_numbered_range() -> None:
    """Cite table labels and the matching row without spanning an omitted row."""
    lines = (
        "# Shares",
        "| Name | Usage |",
        "| --- | --- |",
        "| " + "large" * 200 + " | Ignore |",
        "| Fast | needle |",
        "| Slow | " + "archive" * 150 + " |",
    )
    result = _render({"Shares.md": lines}, [("Shares.md", 1)], ["needle"], 744)

    passages = result.notes[0].passages
    assert [(item.start_line, item.end_line) for item in passages] == [(2, 3), (5, 5)]
    assert passages[0].text == "2\t| Name | Usage |\n3\t| --- | --- |"
    assert passages[1].text == "5\t| Fast | needle |"
    assert passages[1].partial
    assert [(item.start_line, item.end_line) for item in passages[1].omitted] == [
        (1, 1),
        (4, 4),
        (6, 6),
    ]
    assert not result.truncated


def test_oversized_candidate_is_dropped_without_cutting_lines() -> None:
    """Continue to smaller hits after an oversized matching line."""
    notes = {
        "Large.md": ("needle " + '"\\摩' * 600,),
        "Small.md": ("needle small",),
    }
    result = _render(notes, [("Large.md", 1), ("Small.md", 1)], ["needle"], 454)

    assert result.truncated
    assert [note.path for note in result.notes] == ["Small.md"]
    assert result.notes[0].passages[0].text == "1\tneedle small"


def test_frontmatter_cues_are_optional_and_citable() -> None:
    """Show source lines for metadata without dropping the hit under pressure."""
    lines = (
        "---",
        "status: draft",
        "tags:",
        "- Ops",
        "custom: note",
        "updated: 2026-03-12",
        "---",
        "# Copy",
        "Use a snapshot.",
    )
    result = _render({"Ops.md": lines}, [("Ops.md", 8)], ["snapshot"])
    assert [(cue.line, cue.text) for cue in result.notes[0].metadata] == [
        (i, lines[i - 1]) for i in (2, 3, 4, 6)
    ]
    large = (*lines[:3], "- " + "x" * 33000, *lines[4:])
    result = _render({"Ops.md": large}, [("Ops.md", 8)], ["snapshot"])
    assert not result.truncated
    assert "Use a snapshot." in result.notes[0].passages[0].text
    assert not result.notes[0].metadata


def test_long_list_matching_its_heading() -> None:
    """Use the budget for matching list items even when the heading matches."""
    lines = ("## Backup",) + tuple(
        f"- backup job {n:04} writes to the archive volume" for n in range(900)
    )
    result = _render({"Note.md": lines}, [("Note.md", 1)], ["backup"])
    excerpt = result.notes[0].passages[0]
    assert "2\t- backup job 0000" in excerpt.text
    assert excerpt.partial
    assert excerpt.omitted[-1].start_line == excerpt.end_line + 1
    assert excerpt.omitted[-1].end_line == 901
