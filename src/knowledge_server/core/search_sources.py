"""Directory traversal and cumulative source limits for a single search."""

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from knowledge_server.core.limits import Limits
from knowledge_server.core.models import DomainErrorCode, KnowledgeError
from knowledge_server.core.paths import PathPolicy, ResolvedPath, TargetKind


@dataclass(slots=True)
class SearchBudget:
    """Count entries and bytes across all scans, before visibility or content checks.

    Attributes:
        limits: Per-request limits for discovery and loading.
        checkpoint: Check for cancellation and deadline expiry.
    """

    limits: Limits
    checkpoint: Callable[[], None]
    _entries: int = field(default=0, init=False)
    _bytes: int = field(default=0, init=False)

    @property
    def remaining_bytes(self) -> int:
        """Return the remaining raw bytes for the bounded loader."""
        return self.limits.max_search_source_bytes - self._bytes

    def charge(self, size: int) -> None:
        """Count a chunk as soon as it is read, even if a later read fails."""
        self._bytes += size
        if self.remaining_bytes < 0:
            raise KnowledgeError(DomainErrorCode.SEARCH_LIMIT_EXCEEDED)

    def discover(
        self,
        policy: PathPolicy,
        directory: ResolvedPath,
        unreadable: list[str],
    ) -> list[str]:
        """Return sorted note paths and append unscannable subdirectories to unreadable."""
        notes: list[str] = []
        pending = [directory.relative_path]
        while pending:
            self.checkpoint()
            parent = pending.pop()
            try:
                with os.scandir(
                    policy.root / parent if parent else policy.root
                ) as scan:
                    for entry in scan:
                        self._entries += 1
                        if self._entries > self.limits.max_search_entries:
                            raise KnowledgeError(DomainErrorCode.SEARCH_LIMIT_EXCEEDED)
                        self.checkpoint()
                        child = policy.visible_child(parent, entry.name)
                        if child is None:
                            continue
                        if child.kind is TargetKind.DIRECTORY:
                            pending.append(child.relative_path)
                        else:
                            notes.append(child.relative_path)
            except OSError as error:
                if parent != directory.relative_path:
                    unreadable.append(parent)
                elif isinstance(error, FileNotFoundError):
                    raise KnowledgeError(DomainErrorCode.NOT_FOUND) from None
                else:
                    raise KnowledgeError(DomainErrorCode.ACCESS_DENIED) from None
        return sorted(notes)
