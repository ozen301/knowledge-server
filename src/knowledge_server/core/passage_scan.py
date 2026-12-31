"""Select passages and verify their sources against a second live scan."""

import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from knowledge_server.core.limits import DEFAULT_LIMITS, Limits
from knowledge_server.core.models import DomainErrorCode, KnowledgeError, SearchSkipped
from knowledge_server.core.passages import Passage, locate_passages
from knowledge_server.core.paths import PathPolicy, ResolvedPath, TargetKind
from knowledge_server.core.reader import load_note
from knowledge_server.core.search_sources import SearchBudget

type _Lines = Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class VerifiedPassages:
    """Selection from a stable scope, or no evidence after two detected changes.

    Attributes:
        coverage: Whether the two scans of the last attempt agreed.
        passages: Selected passages in caller order.
        lines: Verified note lines by selected path, indexed from zero.
        skipped: Counts by reason in the final scan.
    """

    coverage: Literal["current", "incomplete"]
    passages: tuple[Passage, ...]
    lines: _Lines
    skipped: SearchSkipped


@dataclass(slots=True)
class SourceScan:
    """One pass over a scope, equal to another pass that saw the same sources.

    Attributes:
        hashes: Raw content hash by path for each readable note.
        skipped: Skip reason by path for each unreadable source.
        lines: Lines by path for the notes that the caller keeps.
    """

    hashes: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    # A second pass keeps fewer lines, so compare raw hashes instead.
    lines: dict[str, tuple[str, ...]] = field(default_factory=dict, compare=False)


def verify_passages(
    policy: PathPolicy,
    path: str,
    select: Callable[[tuple[Passage, ...], _Lines], tuple[Passage, ...]],
    limits: Limits = DEFAULT_LIMITS,
    *,
    check_cancelled: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> VerifiedPassages:
    """Locate passages, ask the caller to select from them and verify the scope.

    The caller may select again if any source changes. Both attempts share
    one deadline and scan budget. The cancellation hook may raise to stop work.
    The optional absolute deadline uses the monotonic clock.

    Raises:
        KnowledgeError: On an invalid or inaccessible target, an unreadable
            explicit file or an exceeded search limit.
        ValueError: If the selector supplies an unknown source version.
    """
    deadline = (
        deadline
        if deadline is not None
        else time.monotonic() + limits.passage_deadline_seconds
    )

    def checkpoint() -> None:
        if check_cancelled is not None:
            check_cancelled()
        if time.monotonic() >= deadline:
            raise KnowledgeError(DomainErrorCode.SEARCH_LIMIT_EXCEEDED)

    budget = SearchBudget(limits, checkpoint)
    retried = False
    while True:
        before = scan_notes(policy, path, budget)
        passages = locate_scanned(before, checkpoint)
        checkpoint()
        selected = select(passages, before.lines)
        if any(before.hashes.get(hit.path) != hit.content_sha256 for hit in selected):
            raise ValueError("Passage selection contains an unknown source version")
        after = scan_notes(policy, path, budget, {hit.path for hit in selected})
        checkpoint()
        skipped = SearchSkipped(**Counter(after.skipped.values()))
        if before == after:
            return VerifiedPassages("current", selected, after.lines, skipped)
        if retried:
            return VerifiedPassages("incomplete", (), {}, skipped)
        retried = True


def locate_scanned(
    scan: SourceScan, checkpoint: Callable[[], None]
) -> tuple[Passage, ...]:
    """Locate the sections of every kept note in path and line order."""
    return tuple(
        passage
        for name, lines in scan.lines.items()
        for passage in locate_passages(
            name, scan.hashes[name], lines, checkpoint=checkpoint
        )
    )


def scan_notes(
    policy: PathPolicy, path: str, budget: SearchBudget, keep: set[str] | None = None
) -> SourceScan:
    """Load and hash every visible note in a file or directory.

    Args:
        policy: The policy for the vault root.
        path: Root-relative file or directory.
        budget: Entry and byte limits, shared with the caller's other scans.
        keep: Paths whose lines to retain; None retains all of them.

    Returns:
        The hashes, skipped sources and retained lines.

    Raises:
        KnowledgeError: On an invalid or inaccessible target, an unreadable
            explicit file or an exceeded limit.
    """
    budget.checkpoint()
    target = policy.resolve(path, TargetKind.EITHER)
    explicit = target.kind is TargetKind.FILE
    scan = SourceScan()
    if explicit:
        paths = [target.relative_path]
    else:
        unreadable: list[str] = []
        paths = budget.discover(policy, target, unreadable)
        scan.skipped.update(dict.fromkeys(unreadable, "unreadable"))

    for name in paths:
        budget.checkpoint()
        resolved = ResolvedPath(policy.root / name, name, TargetKind.FILE)
        try:
            note = load_note(
                policy,
                resolved,
                budget.limits,
                byte_budget=budget.remaining_bytes,
                checkpoint=budget.checkpoint,
                on_read=budget.charge,
            )
        except KnowledgeError as error:
            if explicit or error.code not in {
                DomainErrorCode.NOT_FOUND,
                DomainErrorCode.ACCESS_DENIED,
                DomainErrorCode.NOT_A_FILE,
            }:
                raise
            scan.skipped[name] = "unreadable"
            continue

        if note.unreadable_reason is not None:
            if explicit:
                if note.unreadable_reason == "too_large":
                    raise KnowledgeError(DomainErrorCode.FILE_TOO_LARGE)
                raise KnowledgeError(DomainErrorCode.INVALID_ENCODING)
            scan.skipped[name] = note.unreadable_reason
            continue
        assert note.lines is not None and note.content_sha256 is not None
        scan.hashes[name] = note.content_sha256
        if keep is None or name in keep:
            scan.lines[name] = note.lines
    return scan
