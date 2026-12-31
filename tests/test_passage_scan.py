"""Source checks before returning selected Markdown passages."""

import os
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

import pytest

from knowledge_server.core.limits import Limits
from knowledge_server.core.models import DomainErrorCode, KnowledgeError, SearchSkipped
from knowledge_server.core.passage_scan import verify_passages
from knowledge_server.core.passages import Passage
from knowledge_server.core.paths import PathPolicy


def _all(
    passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
) -> tuple[Passage, ...]:
    return passages


def test_scope_and_raw_hash(tmp_path: Path) -> None:
    """Keep line coordinates and hash tied to the same bounded source."""
    folder = tmp_path / "Folder"
    folder.mkdir()
    raw = b"\xef\xbb\xbf# Name\r\nA\rB\xe2\x80\xa8C\n"
    (folder / "Note.MD").write_bytes(raw)
    (folder / ".hidden.md").write_text("hidden")
    (folder / "other.txt").write_text("excluded")
    (folder / "bad.md").write_bytes(b"\0")
    (folder / "big.md").write_bytes(b"x" * 50)
    (tmp_path / "Outside.md").write_text("outside")
    policy = PathPolicy(tmp_path)
    result = verify_passages(policy, "Folder/", _all, Limits(max_file_bytes=32))
    assert result.coverage == "current"
    assert result.skipped == SearchSkipped(invalid_text=1, too_large=1)
    (hit,) = result.passages
    assert hit.path == "Folder/Note.MD"
    assert hit.content_sha256 == sha256(raw).hexdigest()
    assert result.lines == {hit.path: ("# Name", "A\rB\u2028C")}
    assert (hit.start_line, hit.end_line) == (1, 2)
    with pytest.raises(KnowledgeError) as error:
        verify_passages(policy, "Folder/bad.md", _all)
    assert error.value.code == DomainErrorCode.INVALID_ENCODING


@pytest.mark.parametrize("change", ["rename", "hidden", "symlink", "delete"])
def test_discard_stale_path(tmp_path: Path, change: str) -> None:
    """Even an identical file cannot supply evidence under an obsolete path."""
    old = tmp_path / "old.md"
    old.write_text("same")
    calls = 0

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        nonlocal calls
        calls += 1
        if calls == 1:
            if change == "delete":
                old.unlink()
            elif change == "rename":
                old.rename(tmp_path / "new.md")
            else:
                hidden = old.rename(tmp_path / ".hidden.md")
                if change == "symlink":
                    old.symlink_to(hidden)
        return passages

    result = verify_passages(PathPolicy(tmp_path), "", select)
    assert calls == 2
    assert result.coverage == "current"
    expected = ["new.md"] if change == "rename" else []
    assert [hit.path for hit in result.passages] == expected
    assert list(result.lines) == expected


def test_addition_invalidates_empty_selection(tmp_path: Path) -> None:
    """Repeat selection over new sources even if there was no previous hit."""

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        if not passages:
            (tmp_path / "new.md").write_text("new")
        return passages

    result = verify_passages(PathPolicy(tmp_path), "", select)
    assert result.lines == {"new.md": ("new",)}


def test_same_size_edit(tmp_path: Path) -> None:
    """An unchanged timestamp and line content do not imply identical raw bytes."""
    note = tmp_path / "note.md"
    note.write_bytes(b"x\r\ny\n")
    calls = 0

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        nonlocal calls
        calls += 1
        if calls == 1:
            status = note.stat()
            note.write_bytes(b"x\ny\r\n")
            os.utime(note, ns=(status.st_atime_ns, status.st_mtime_ns))
        return passages

    result = verify_passages(PathPolicy(tmp_path), "note.md", select)
    assert calls == 2
    assert result.passages[0].content_sha256 == sha256(b"x\ny\r\n").hexdigest()


def test_changing_skips(tmp_path: Path) -> None:
    """Compare skipped paths, even when counts and all selected notes agree."""
    (tmp_path / "keep.md").write_text("keep")
    (tmp_path / "0.md").write_bytes(b"\xff")
    calls = 0

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        nonlocal calls
        (tmp_path / f"{calls}.md").rename(tmp_path / f"{calls + 1}.md")
        calls += 1
        return passages

    result = verify_passages(PathPolicy(tmp_path), "", select)
    assert calls == 2
    assert result.coverage == "incomplete"
    assert not result.passages
    assert not result.lines
    assert result.skipped == SearchSkipped(invalid_text=1)


@pytest.mark.parametrize(
    "limits", [Limits(max_search_entries=7), Limits(max_search_source_bytes=3)]
)
def test_retry_shares_scan_budget(tmp_path: Path, limits: Limits) -> None:
    """Four scans need eight directory entries and four source bytes."""
    note = tmp_path / "note.md"
    note.write_text("a")
    (tmp_path / ".excluded").write_text("hidden")

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        if lines["note.md"] == ("a",):
            note.write_text("b")
        return passages

    with pytest.raises(KnowledgeError) as error:
        verify_passages(PathPolicy(tmp_path), "", select, limits)
    assert error.value.code == DomainErrorCode.SEARCH_LIMIT_EXCEEDED


def test_stale_selector_result(tmp_path: Path) -> None:
    """A selector must not recycle a previous attempt's source coordinates."""
    note = tmp_path / "note.md"
    note.write_text("old")
    previous: tuple[Passage, ...] = ()

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        nonlocal previous
        if not previous:
            previous = passages
            note.write_text("new")
        return previous

    with pytest.raises(ValueError, match="selection"):
        verify_passages(PathPolicy(tmp_path), "", select)


@pytest.mark.parametrize("cancel", [True, False])
def test_interrupted_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    """A late or cancelled selection cannot bypass the shared deadline."""
    elapsed = 0
    monkeypatch.setattr(
        "knowledge_server.core.passage_scan.time.monotonic", lambda: elapsed
    )

    def check_cancelled() -> None:
        if cancel and elapsed:
            raise InterruptedError

    def select(
        passages: tuple[Passage, ...], lines: Mapping[str, tuple[str, ...]]
    ) -> tuple[Passage, ...]:
        nonlocal elapsed
        elapsed = 30
        return passages

    with pytest.raises(InterruptedError if cancel else KnowledgeError) as error:
        verify_passages(
            PathPolicy(tmp_path), "", select, check_cancelled=check_cancelled
        )
    if isinstance(error.value, KnowledgeError):
        assert error.value.code == DomainErrorCode.SEARCH_LIMIT_EXCEEDED
