"""Request and result models for the tools, and the domain errors.

The models are strict: they reject unknown fields and do not convert values,
so `"5"` is not accepted where an integer is required. Field descriptions are
written for tool callers, so that tool schemas built from these models can
show them.
"""

import json
import re
import unicodedata
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from knowledge_server.core.limits import DEFAULT_LIMITS


class DomainErrorCode(StrEnum):
    """Error codes that the contract exposes to tool callers."""

    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    INVALID_PATH = "INVALID_PATH"
    NOT_FOUND = "NOT_FOUND"
    ACCESS_DENIED = "ACCESS_DENIED"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    NOT_A_FILE = "NOT_A_FILE"
    NOT_A_DIRECTORY = "NOT_A_DIRECTORY"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    INVALID_ENCODING = "INVALID_ENCODING"
    LINE_TOO_LONG = "LINE_TOO_LONG"
    SEARCH_LIMIT_EXCEEDED = "SEARCH_LIMIT_EXCEEDED"
    DIRECTORY_LIMIT_EXCEEDED = "DIRECTORY_LIMIT_EXCEEDED"
    SEARCH_FAILED = "SEARCH_FAILED"
    ALREADY_EXISTS = "ALREADY_EXISTS"
    GIT_FAILED = "GIT_FAILED"
    STALE_CONTENT = "STALE_CONTENT"
    TEXT_NOT_FOUND = "TEXT_NOT_FOUND"
    TEXT_NOT_UNIQUE = "TEXT_NOT_UNIQUE"
    MIXED_LINE_ENDINGS = "MIXED_LINE_ENDINGS"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# Fixed messages keep file paths, note text, and exception details out of
# responses: an error message never includes the input that caused it.
# `invalid_argument_message` replaces the INVALID_ARGUMENT message with one
# that names the rejected arguments, still without their values, and
# `edit_error` puts the failing edit's position before a TEXT_* message.
_SAFE_MESSAGES: dict[DomainErrorCode, str] = {
    DomainErrorCode.INVALID_ARGUMENT: "The request arguments are invalid.",
    DomainErrorCode.INVALID_PATH: "The requested path is invalid.",
    DomainErrorCode.NOT_FOUND: "The requested item was not found.",
    DomainErrorCode.ACCESS_DENIED: "Access to the requested item is denied.",
    DomainErrorCode.UNSUPPORTED_TYPE: "The requested file type is not supported.",
    DomainErrorCode.NOT_A_FILE: "The requested item is not a file.",
    DomainErrorCode.NOT_A_DIRECTORY: "The requested item is not a directory.",
    DomainErrorCode.FILE_TOO_LARGE: "The requested file exceeds the size limit.",
    DomainErrorCode.INVALID_ENCODING: "The requested file is not valid text.",
    DomainErrorCode.LINE_TOO_LONG: "The requested line exceeds the content limit.",
    DomainErrorCode.SEARCH_LIMIT_EXCEEDED: "The search exceeded a resource limit.",
    DomainErrorCode.DIRECTORY_LIMIT_EXCEEDED: "The directory exceeds the entry limit.",
    DomainErrorCode.SEARCH_FAILED: "The search could not be completed.",
    DomainErrorCode.ALREADY_EXISTS: "The requested note or branch already exists.",
    DomainErrorCode.GIT_FAILED: "The Git operation could not be completed.",
    DomainErrorCode.STALE_CONTENT: (
        "The content or branch changed. Check the latest version and try again."
    ),
    DomainErrorCode.TEXT_NOT_FOUND: "The text to replace was not found.",
    DomainErrorCode.TEXT_NOT_UNIQUE: (
        "The text to replace occurs more than once; include surrounding lines."
    ),
    DomainErrorCode.MIXED_LINE_ENDINGS: (
        "The note mixes CRLF and LF line endings and cannot be edited."
    ),
    DomainErrorCode.INTERNAL_ERROR: "An internal server error occurred.",
}


class KnowledgeError(Exception):
    """A domain error with a contract code and a fixed, safe message.

    Attributes:
        code: The contract error code.
        message: A message for the code that contains no request data.
    """

    def __init__(self, code: DomainErrorCode, message: str | None = None) -> None:
        """Create an error for a contract code.

        Args:
            code: The contract error code to report.
            message: A safe message to use instead of the code's fixed one.
        """
        self.code = code
        self.message = _SAFE_MESSAGES[code] if message is None else message
        super().__init__(self.message)


def edit_error(code: DomainErrorCode, position: int) -> KnowledgeError:
    """Return a TEXT_* error whose message names the failing edit.

    Args:
        code: `TEXT_NOT_FOUND` or `TEXT_NOT_UNIQUE`.
        position: The edit's position in the request, counted from 1.

    Returns:
        The error, with a message such as `Edit 3: The text to replace was not
        found.`
    """
    return KnowledgeError(code, f"Edit {position}: {_SAFE_MESSAGES[code]}")


def invalid_argument_message(model: type[BaseModel], error: ValidationError) -> str:
    """Describe rejected arguments without repeating any supplied value.

    Each rejected argument is named with the values its schema accepts, so the
    message follows the limits. An unknown argument is not named, because the
    caller chose the name; the message lists the valid arguments instead.

    Args:
        model: The request model that rejected the arguments.
        error: The error raised by validating the arguments.

    Returns:
        One sentence per problem, joined by spaces.
    """
    properties = model.model_json_schema()["properties"]
    sentences: list[str] = []
    for problem in error.errors():
        location = problem["loc"]
        if problem["type"] == "extra_forbidden" and len(location) == 1:
            sentence = f"Unknown argument. Valid arguments: {', '.join(properties)}."
        elif problem["type"] == "value_error" and not location and "ctx" in problem:
            # Raised by this module's model validators with fixed text.
            sentence = str(problem["ctx"]["error"])
        elif location and location[0] in properties:
            name = location[0]
            required = " is required and" if problem["type"] == "missing" else ""
            sentence = f"{name}{required} must be {_accepted_values(properties[name])}."
        else:
            sentence = _SAFE_MESSAGES[DomainErrorCode.INVALID_ARGUMENT]
        sentences.append(sentence)
    return " ".join(dict.fromkeys(sentences))


def _accepted_values(schema: dict[str, Any]) -> str:
    options = schema.get("anyOf", [schema])
    value = next(option for option in options if option.get("type") != "null")
    if "const" in value:
        text = json.dumps(value["const"])
    elif value["type"] == "integer":
        text = "an integer"
        if "maximum" in value:
            text += f" from {value['minimum']} to {value['maximum']}"
        elif "minimum" in value:
            text += f" of at least {value['minimum']}"
    elif value["type"] == "string" and "pattern" in value:
        text = f"a string matching {value['pattern']}"
    elif value["type"] == "array" and "maxItems" in value:
        items = value["items"]
        if items.get("type") == "string" and "maxLength" in items:
            kind = f"strings of {items['minLength']} to {items['maxLength']} characters"
        else:
            kind = "items"
        text = f"a list of {value['minItems']} to {value['maxItems']} {kind}"
    elif value["type"] == "string" and "maxLength" in value:
        text = f"a string of {value['minLength']} to {value['maxLength']} characters"
    elif value["type"] == "string":
        text = "a string"
    elif value["type"] == "boolean":
        text = "true or false"
    else:
        text = f"a valid {value['type']}"
    return text + (" or null" if len(options) > 1 else "")


class ContractModel(BaseModel):
    """Base model that rejects unknown fields and all type conversion."""

    model_config = ConfigDict(extra="forbid", strict=True)


StrictPositiveInt = Annotated[int, Field(strict=True, ge=1)]
StrictNonNegativeInt = Annotated[int, Field(strict=True, ge=0)]

_PATH_DESCRIPTION = "Path relative to the vault root, using '/' as separator."
_TEXT_RULE = (
    "Text must be valid Unicode without NUL, CR, or U+FEFF characters; use LF "
    "for line breaks."
)
_TEXT_LIMIT_KIB = DEFAULT_LIMITS.max_write_text_bytes // 1024


def write_text_bytes(texts: Iterable[str]) -> int:
    """Return the UTF-8 size of a write request's texts, after checking them.

    Args:
        texts: A new note's content, or every old and new text of an edit.

    Returns:
        The total size in UTF-8 bytes.

    Raises:
        ValueError: With a fixed message if a text contains NUL, CR, or
            U+FEFF, or a lone surrogate that UTF-8 cannot encode.
    """
    total = 0
    for text in texts:
        if "\x00" in text or "\r" in text or "\ufeff" in text:
            raise ValueError(_TEXT_RULE)
        try:
            total += len(text.encode())
        except UnicodeEncodeError:
            raise ValueError(_TEXT_RULE) from None
    return total


def _check_write_text(texts: Iterable[str]) -> None:
    if write_text_bytes(texts) > DEFAULT_LIMITS.max_write_text_bytes:
        raise ValueError(f"The text must be at most {_TEXT_LIMIT_KIB} KiB of UTF-8.")


_Queries = Annotated[
    list[
        Annotated[
            str,
            Field(
                strict=True, min_length=1, max_length=DEFAULT_LIMITS.max_query_length
            ),
        ]
    ],
    Field(min_length=1, max_length=DEFAULT_LIMITS.max_search_queries),
]
_SHA256_PATTERN = r"^[0-9a-f]{64}$"


class _SearchRequest(ContractModel):
    queries: _Queries
    path: str = Field(
        default="",
        strict=True,
        description=(
            "Note or directory to search, relative to the vault root. "
            "Empty searches the whole vault; directories are searched "
            "recursively."
        ),
    )

    @model_validator(mode="after")
    def validate_queries(self) -> Self:
        """Reject blank or multi-line queries without trimming their spaces.

        Returns:
            The unchanged request.

        Raises:
            ValueError: If a query is only whitespace or contains a line break
                or NUL character.
        """
        for query in self.queries:
            if not query.strip() or "\n" in query or "\r" in query or "\x00" in query:
                raise ValueError(
                    "Each query must contain non-space text on a single line, "
                    "without NUL characters."
                )
        return self


class PassageSearchRequest(_SearchRequest):
    """Arguments for ranked passage retrieval."""

    queries: _Queries = Field(
        description=(
            f"Send 1 to {DEFAULT_LIMITS.max_search_queries} single-line phrasings or translations, "
            f"each up to {DEFAULT_LIMITS.max_query_length} characters. Terms match independently."
        ),
    )


class LiteralSearchRequest(_SearchRequest):
    """Arguments for literal search with one or more alternative queries."""

    queries: _Queries = Field(
        strict=True,
        description=(
            f"1 to {DEFAULT_LIMITS.max_search_queries} literal texts to find "
            "within one line, each at most "
            f"{DEFAULT_LIMITS.max_query_length} characters. A line matches if "
            "it contains any of them, so one call can try alternative "
            "wordings. Spaces are significant; there is no regular expression "
            "or query syntax."
        ),
    )
    max_results: Annotated[
        int, Field(strict=True, ge=1, le=DEFAULT_LIMITS.max_search_results)
    ] = Field(
        default=DEFAULT_LIMITS.default_search_results,
        description=(
            f"Most matches to return, from 1 to {DEFAULT_LIMITS.max_search_results}."
        ),
    )
    case_sensitive: bool = Field(
        default=False,
        strict=True,
        description="Match letter case exactly when true.",
    )


class ReadRequest(ContractModel):
    """Arguments for reading a range of lines from one note."""

    path: str = Field(strict=True, description=f"Note to read. {_PATH_DESCRIPTION}")
    start_line: StrictPositiveInt = Field(
        default=1, description="First line to return. Line numbers start at 1."
    )
    end_line: StrictPositiveInt | None = Field(
        default=None,
        description=(
            "Last line to return, inclusive. Null requests the default number "
            "of lines. The range can be at most "
            f"{DEFAULT_LIMITS.max_read_lines} lines; a range beyond the end of "
            "the note is shortened."
        ),
    )

    expected_sha256: str | None = Field(
        default=None,
        pattern=_SHA256_PATTERN,
        description="Pass the earlier content_sha256 to reject changed content. Omit for a fresh read.",
    )

    @model_validator(mode="after")
    def validate_range(self) -> ReadRequest:
        """Check that an explicit range is ordered and within the maximum.

        Returns:
            The unchanged request.

        Raises:
            ValueError: If `end_line` is before `start_line` or the range is
                longer than the maximum read range.
        """
        if self.end_line is not None and (
            self.end_line < self.start_line
            or self.end_line - self.start_line + 1 > DEFAULT_LIMITS.max_read_lines
        ):
            raise ValueError(
                "end_line must not be before start_line, and the range must be "
                f"at most {DEFAULT_LIMITS.max_read_lines} lines."
            )
        return self


class ListRequest(ContractModel):
    """Arguments for listing one page of a directory's immediate children."""

    path: str = Field(
        default="",
        strict=True,
        description=f"Directory to list; empty lists the root. {_PATH_DESCRIPTION}",
    )
    offset: StrictNonNegativeInt = Field(
        default=0,
        description=(
            "Number of entries to skip, 0 or more. Pass the previous result's "
            "`next_offset` to get the next page."
        ),
    )
    limit: Annotated[
        int, Field(strict=True, ge=1, le=DEFAULT_LIMITS.max_directory_page)
    ] = Field(
        default=DEFAULT_LIMITS.default_directory_page,
        description=(
            "Most entries to return in this page, from 1 to "
            f"{DEFAULT_LIMITS.max_directory_page}."
        ),
    )


TOPIC_PATTERN = r"[a-z0-9]+(?:-[a-z0-9]+)*"
PROPOSAL_PATTERN = rf"proposal/({TOPIC_PATTERN})-[0-9a-f]{{4}}"


def validate_proposal(proposal: str) -> None:
    """Reject a branch name outside the proposal namespace before running Git."""
    match = re.fullmatch(PROPOSAL_PATTERN, proposal)
    if match is None or not 1 <= len(match[1]) <= 40:
        raise KnowledgeError(DomainErrorCode.INVALID_ARGUMENT)


class ProposalReadRequest(ReadRequest):
    """Read arguments for HTTP with proposal access enabled."""

    proposal: str | None = Field(
        default=None,
        description=(
            "Proposal branch to read the note from, such as "
            "'proposal/sleep-notes-cleanup-3f9a'. Omit it to read the vault."
        ),
    )

    @model_validator(mode="after")
    def validate_branch(self) -> ProposalReadRequest:
        """Check the optional proposal name.

        Returns:
            The validated request.
        """
        if self.proposal is not None:
            try:
                validate_proposal(self.proposal)
            except KnowledgeError:
                raise ValueError(
                    "proposal must be a valid proposal branch name."
                ) from None
        return self


class ProposalSelection(ContractModel):
    """Reviewer summary and selection of a new or existing proposal branch."""

    summary: str = Field(
        min_length=1,
        max_length=200,
        description=(
            "One line, at most 200 characters, that tells the reviewer what "
            "the change does and why, such as 'Merge the duplicate sleep "
            "notes'. The server puts it in the commit message."
        ),
    )

    topic: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        pattern=rf"^{TOPIC_PATTERN}$",
        description=(
            "Short name for a new proposal branch, such as "
            "'sleep-notes-cleanup': lowercase letters and digits, with single "
            "hyphens between words. Omit it when proposal is given."
        ),
    )
    proposal: str | None = Field(
        default=None,
        description=(
            "Existing proposal branch to add this change to, such as "
            "'proposal/sleep-notes-cleanup-3f9a'. Omit it when topic is given."
        ),
    )

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: str) -> str:
        """Reject blank summaries and characters that break the single line.

        Returns:
            The supplied summary, including any surrounding spaces.
        """
        if not value.strip() or any(
            unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in value
        ):
            raise ValueError(
                "summary must not be blank or contain control characters "
                "or Unicode line or paragraph separators."
            )
        return value

    @model_validator(mode="after")
    def validate_selection(self) -> ProposalSelection:
        """Require exactly one valid branch selection.

        Returns:
            The validated request.
        """
        if (self.topic is None) == (self.proposal is None):
            raise ValueError(
                "Pass either topic, to start a proposal branch, or proposal, "
                "to revise one, but not both."
            )
        if self.proposal is not None:
            try:
                validate_proposal(self.proposal)
            except KnowledgeError:
                raise ValueError(
                    "proposal must be a valid proposal branch name."
                ) from None
        return self


class ProposeNoteRequest(ProposalSelection):
    """Arguments for proposing a new note."""

    path: str = Field(
        strict=True,
        description=(
            "Vault path the new note should have, such as 'Projects/Plan.md', "
            "using '/' as separator. No note may exist at the path in the "
            "vault, or on the branch when proposal is given."
        ),
    )
    content: str = Field(
        strict=True,
        description=(
            f"The note's Markdown text, at most {_TEXT_LIMIT_KIB} KiB of UTF-8, "
            "with LF line breaks."
        ),
    )

    @model_validator(mode="after")
    def validate_text(self) -> ProposeNoteRequest:
        """Check the content's characters and size.

        Returns:
            The unchanged request.

        Raises:
            ValueError: If the content contains NUL, CR, or U+FEFF, or is
                larger than the write-text limit.
        """
        _check_write_text([self.content])
        return self


class TextEdit(ContractModel):
    """One exact text replacement in a note."""

    old: str = Field(
        strict=True,
        min_length=1,
        description=(
            "Exact text to replace. It must occur exactly once in the note, as "
            "the earlier edits left it; include surrounding lines to make it "
            "unique."
        ),
    )
    new: str = Field(strict=True, description="Replacement text; empty deletes `old`.")


class ProposeEditRequest(ProposalSelection):
    """Arguments for proposing text replacements in a note."""

    path: str = Field(
        strict=True,
        description=(
            "Note to edit, relative to the vault root. With proposal, the "
            "tool edits the note's version on that branch."
        ),
    )
    base_sha256: str = Field(
        strict=True,
        pattern=_SHA256_PATTERN,
        description=(
            "The note's `content_sha256` from knowledge_read, "
            "or from the previous proposal result. The edit fails if the note "
            "has changed since."
        ),
    )
    edits: list[TextEdit] = Field(
        strict=True,
        min_length=1,
        max_length=DEFAULT_LIMITS.max_edits,
        description=(
            f"1 to {DEFAULT_LIMITS.max_edits} replacements, applied in order to "
            "the note text without line numbers; all or none take effect. The "
            f"old and new texts together are at most {_TEXT_LIMIT_KIB} KiB of "
            "UTF-8."
        ),
    )

    @model_validator(mode="after")
    def validate_text(self) -> ProposeEditRequest:
        """Check the characters and total size of all old and new texts.

        Returns:
            The unchanged request.

        Raises:
            ValueError: If a text contains NUL, CR, or U+FEFF, or the texts
                together are larger than the write-text limit.
        """
        _check_write_text(text for edit in self.edits for text in (edit.old, edit.new))
        return self


class SearchMatch(ContractModel):
    """One line that matches a search query."""

    path: str = Field(description="Matching note, relative to the vault root.")
    line: StrictPositiveInt = Field(description="Line number of the match.")
    snippet: str = Field(
        description=(
            "Part of the line around the first match, in Unicode NFC form. "
            "Copy edit text from knowledge_read, not from a snippet."
        )
    )
    snippet_truncated: bool = Field(
        description="True when the snippet is shorter than the whole line."
    )


class SearchSkipped(ContractModel):
    """Counts of notes that a recursive search could not search."""

    too_large: StrictNonNegativeInt = Field(
        default=0, description="Notes larger than the file-size limit."
    )
    invalid_text: StrictNonNegativeInt = Field(
        default=0, description="Notes that are not valid UTF-8 or contain NUL bytes."
    )
    unreadable: StrictNonNegativeInt = Field(
        default=0,
        description="Notes that could not be opened, or disappeared first.",
    )


class LiteralSearchResult(ContractModel):
    """Result of a literal search."""

    matches: list[SearchMatch] = Field(
        default_factory=list,
        description="Matches ordered by path and then line number.",
    )
    truncated: bool = Field(
        default=False,
        description="True when more matches exist than were returned.",
    )
    skipped: SearchSkipped = Field(
        default_factory=SearchSkipped,
        description="Counts of skipped notes by reason.",
    )


class LineRange(ContractModel):
    """An inclusive range of source lines."""

    start_line: StrictPositiveInt = Field(
        description="First source line, starting at 1."
    )
    end_line: StrictPositiveInt = Field(description="Last source line, inclusive.")


class SourceLine(ContractModel):
    """A heading or metadata line outside the numbered excerpt."""

    line: StrictPositiveInt = Field(description="One-based source line.")
    text: str = Field(description="Heading text or original metadata line.")


class PassageExcerpt(LineRange):
    """A contiguous range of verified source text and its context."""

    text: str = Field(description="Original lines prefixed by line number and a tab.")
    headings: list[SourceLine] = Field(
        default_factory=list, description="Enclosing headings outside the excerpt."
    )
    omitted: list[LineRange] = Field(
        default_factory=list,
        description="Omitted context to check with knowledge_read.",
    )
    partial: bool = Field(default=False, description="True when a block is split.")
    next_heading_line: StrictPositiveInt | None = Field(
        default=None, description="Line of the following heading, if any."
    )
    next_heading: str | None = Field(
        default=None, description="Following heading when space permits."
    )


class PassageNote(ContractModel):
    """Selected passages from one version of a note."""

    path: str = Field(description="Root-relative note path.")
    content_sha256: str = Field(
        description="Raw file hash to pass as expected_sha256 to knowledge_read."
    )
    metadata: list[SourceLine] = Field(
        default_factory=list, description="Status, tags and dates for context only."
    )
    passages: list[PassageExcerpt] = Field(
        description="Numbered excerpts in this note."
    )


class PassageSearchResult(ContractModel):
    """Ranked results with source coverage and method."""

    notes: list[PassageNote] = Field(description="Notes grouped in first-hit order.")
    method: Literal["hybrid", "bm25"] = Field(
        description="Hybrid combines meaning and keywords. bm25 uses keywords only."
    )
    fallback: Literal["semantic_unavailable"] | None = Field(
        description=(
            "Set when only keyword ranking ran. Try wording from the source "
            "language. Null for hybrid."
        )
    )
    coverage: Literal["current", "incomplete"] = Field(
        description="Incomplete means sources kept changing. Retry later."
    )
    skipped: SearchSkipped = Field(
        description="Counts of eligible sources skipped by reason."
    )
    truncated: bool = Field(
        description="True if a limit dropped candidates from the combined top-ten lists."
    )


class ReadResult(ContractModel):
    """Result of reading a range of lines from one note."""

    path: str = Field(description="Note that was read, relative to the vault root.")
    numbered_content: str = Field(
        description=(
            "Returned lines. Each line is its line number, a tab, the line "
            "text, and a line feed, so a citation can use the number directly. "
            "Consecutive pages can be joined directly."
        )
    )
    start_line: StrictPositiveInt | None = Field(
        description="First returned line, or null if no lines were returned."
    )
    end_line: StrictPositiveInt | None = Field(
        description="Last returned line, or null if no lines were returned."
    )
    total_lines: StrictNonNegativeInt = Field(
        description="Number of lines in the whole note."
    )
    next_line: StrictPositiveInt | None = Field(
        description=(
            "First line after `end_line`, to continue reading; null at the end "
            "of the note."
        )
    )
    truncated: bool = Field(
        description=(
            "True when the content size limit stopped the read before the end "
            "of the requested range."
        )
    )
    content_sha256: str = Field(
        description=(
            "SHA-256 of the note's file bytes as loaded, to detect changes "
            "between calls."
        )
    )


class ListEntry(ContractModel):
    """One visible immediate child of a listed directory."""

    path: str = Field(description="Entry path, relative to the vault root.")
    kind: Literal["file", "directory"] = Field(
        description="Whether the entry is a note or a directory."
    )


class ListResult(ContractModel):
    """Result of listing one page of a directory."""

    path: str = Field(
        description="Listed directory, relative to the vault root; empty for the root."
    )
    entries: list[ListEntry] = Field(
        description="Visible entries in this page, ordered by path."
    )
    next_offset: StrictNonNegativeInt | None = Field(
        description=(
            "Offset to request the next page, or null when this page is the last."
        )
    )


class ProposalResult(ContractModel):
    """Result of a write proposal."""

    proposal: str = Field(
        description=(
            "Proposal branch that holds the change. Pass it as proposal to "
            "revise the branch."
        )
    )
    path: str = Field(description="Note path, relative to the vault root.")
    content_sha256: str = Field(
        description=(
            "SHA-256 of the note's bytes on the branch. Pass it as `base_sha256`, "
            "with this proposal, to edit the note again."
        )
    )


class ListProposalsRequest(ContractModel):
    """No arguments are accepted when listing proposal branches."""


class ProposalEntry(ContractModel):
    """One proposal and the visible notes it changes."""

    proposal: str = Field(description="Proposal branch name.")
    paths: list[str] = Field(
        description="Notes that the branch changes, relative to the vault root, sorted."
    )


class ListProposalsResult(ContractModel):
    """The proposals fetched from the vault remote."""

    proposals: list[ProposalEntry] = Field(
        description="Proposal branches ordered by name."
    )
