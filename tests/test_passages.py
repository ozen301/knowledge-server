"""Check source ranges and context before ranking any passages."""

from pathlib import Path

import pytest

from knowledge_server.core.passages import Ancestor, Passage, locate_passages
from knowledge_server.core.paths import PathPolicy, TargetKind
from knowledge_server.core.reader import load_note

_VM = "infrastructure/ubuntu-development-environment.md"
_CV = "computer-vision/物体状態変化.md"


def _locate(*lines: str) -> tuple[Passage, ...]:
    return locate_passages("Note.md", "version", lines)


@pytest.mark.parametrize(
    ("path", "hit", "start", "end", "parents"),
    [
        ("llm/local-llm-quantization.md", 13, 12, 14, (1, 5)),
        ("computer-vision/一人称視点映像.md", 13, 5, 22, (1,)),
        (_VM, 216, 216, 224, (1, 214)),
        (_VM, 128, 111, 137, (1,)),
        (_CV, 35, 30, 41, (1,)),
        (_CV, 49, 44, 60, (1, 42)),
        (_VM, 209, 204, 213, (1,)),
        (_VM, 78, 72, 82, (1,)),
        (_VM, 95, 92, 98, (1, 72)),
    ],
)
def test_sample_sections(
    path: str, hit: int, start: int, end: int, parents: tuple[int, ...]
) -> None:
    """Locate the evidence from the boundary comparison, including both VM hits."""
    policy = PathPolicy(Path(__file__).parent / "fixtures" / "vault")
    note = load_note(policy, policy.resolve(path, TargetKind.FILE))
    assert note.lines and note.content_sha256
    passages = locate_passages(path, note.content_sha256, note.lines)
    (section,) = (p for p in passages if p.start_line <= hit <= p.end_line)
    assert section.path == path
    assert section.content_sha256 == note.content_sha256
    assert section.title_line == 1
    assert (section.start_line, section.end_line) == (start, end)
    assert tuple(parent.heading_line for parent in section.ancestors) == parents
    assert section.next_heading_line == end + 1


def test_omitted_introductions_and_next_heading() -> None:
    """Keep pointers to warnings before and after the command."""
    passages = _locate(
        "# Guide",
        "Check permissions.",
        "## Restore",
        "A" * 65536,
        "Lab only.",
        "### Commands",
        "Run the restore job.",
        "### Exceptions",
        "Consult the operator.",
    )
    assert [p.start_line for p in passages] == [1, 3, 6, 8]
    assert passages[2].ancestors == (Ancestor(1, 2), Ancestor(3, 5))
    assert passages[2].next_heading_line == 8
    assert passages[3].next_heading_line is None


def test_heading_only_parents_and_repeated_headings() -> None:
    """Carry heading-only parents into children and keep standalone headings."""
    passages = _locate("# A", "", "### B", "#### C", "### B", "## D", "# E")
    assert [p.start_line for p in passages] == [4, 5, 6, 7]
    assert passages[0].ancestors == (Ancestor(1, None), Ancestor(3, None))
    assert passages[1].ancestors == passages[2].ancestors == (Ancestor(1, None),)
    assert passages[3].ancestors == ()


def test_fences_and_unrecognized_markup() -> None:
    """Ignore hash markers until a matching fence of sufficient length closes."""
    passages = _locate(
        "Preamble",
        "   ````sh",
        "# code",
        "```",
        "## code",
        "~~~",
        "```` extra",
        "# still code",
        "````` ",
        "  ##\tHeading",
        "~~~",
        "# code",
        "~~~",
        "#tag",
        "    # indented",
        "####### too deep",
        "###### End",
        "```",
        "# code",
    )
    assert [(p.start_line, p.end_line) for p in passages] == [
        (1, 9),
        (10, 16),
        (17, 19),
    ]
    assert passages[0].heading_line is None
    assert passages[1].heading_line == 10
    assert passages[2].title_line is None


def test_leading_frontmatter() -> None:
    """Preserve unknown fields and comments as source, with the title line."""
    preamble, section = _locate(
        "---", "custom: value", "# comment", "title: Name", "---", "# Body", "Text"
    )
    assert (preamble.start_line, preamble.end_line) == (1, 5)
    assert section.start_line == 6
    assert preamble.title_line == section.title_line == 4


@pytest.mark.parametrize(
    "lines",
    [
        ("---", "title: Name", "# Heading"),
        ("---", "text", "# Heading", "---"),
        ("---", "title: Name", "# Heading", "ordinary prose", "---"),
        ("Intro", "---", "# Heading", "title: Name", "---"),
    ],
)
def test_uncertain_frontmatter_is_text(lines: tuple[str, ...]) -> None:
    """Keep headings visible when metadata boundaries are uncertain."""
    first, second = _locate(*lines)
    assert (first.start_line, first.end_line) == (1, 2)
    assert second.title_line == second.start_line == 3


def test_no_hash_headings() -> None:
    """Keep underlined headings and ordinary prose in a single passage."""
    assert _locate() == ()
    (section,) = _locate("Title", "===", "", "é🙂\u2028text")
    assert (section.start_line, section.end_line) == (1, 4)
    assert section.title_line is section.heading_line is None


def test_cancel_section_discovery() -> None:
    """A caller can stop processing a note during discovery."""

    def cancel() -> None:
        raise TimeoutError

    with pytest.raises(TimeoutError):
        locate_passages("Note.md", "version", ("# Title", "Body"), checkpoint=cancel)


@pytest.mark.parametrize(
    "title", ["title:", "title: |", "title: >-", "title: # comment"]
)
def test_no_inline_title(title: str) -> None:
    """Use the level-one heading when metadata has no inline title."""
    _, section = _locate("---", title, "  details", "...", "# Body")
    assert section.title_line == 5
