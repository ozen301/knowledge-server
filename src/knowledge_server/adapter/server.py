"""The knowledge tools, registered on an MCP SDK server.

The four read tools are always served. The proposal tools, which use
unreviewed branches, are served only when a vault remote is configured; the
stdio entry point never does.

Each tool validates its arguments with the request model, calls one core
operation, and returns the result model, which the SDK sends as structured
content with an equivalent JSON text item. Failures become tool results with
`isError=true` whose text is a JSON object with the error `code` and a fixed
`message`. The core decides policy and errors; this module only translates.
"""

import asyncio
import importlib.metadata
import json
import logging
import traceback
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

# The SDK does not export these classes. Building `Tool` objects directly is
# the only way to publish the request models' schemas and still receive the
# raw arguments, so that the strict models, not the SDK's lenient argument
# model, validate them. Check this module when upgrading the SDK.
from mcp.server.mcpserver.tools.base import Tool
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase, FuncMetadata
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, ValidationError

from knowledge_server.core.git import SSH_COMMAND, ProposalBranches
from knowledge_server.core.limits import DEFAULT_LIMITS, Limits
from knowledge_server.core.models import (
    DomainErrorCode,
    KnowledgeError,
    ListProposalsRequest,
    ListProposalsResult,
    ListRequest,
    ListResult,
    LiteralSearchRequest,
    LiteralSearchResult,
    PassageSearchRequest,
    PassageSearchResult,
    ProposalReadRequest,
    ProposalResult,
    ProposeEditRequest,
    ProposeNoteRequest,
    ReadRequest,
    ReadResult,
    invalid_argument_message,
)
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.ranked import search_passages
from knowledge_server.core.reader import list_directory, read_note
from knowledge_server.core.search import search_literal
from knowledge_server.core.vector_cache import LocalEmbeddings
from knowledge_server.core.writer import propose_edit, propose_note

_logger = logging.getLogger(__name__)
# The HTTP log filter recognizes this record by its format string.
TOOL_FAILURE_FORMAT = "%s failed with %s%s"

_LITERAL_SEARCH_DESCRIPTION = (
    "Find literal text in vault lines. Up to five alternatives share one "
    "limit in path and line order. Case is ignored by default. For questions "
    "use knowledge_search_passages. Narrow a truncated search."
)
_PASSAGE_SEARCH_DESCRIPTION = (
    "Find ranked passages for a question about the vault. Send one to five "
    "phrasings or translations together. Check the numbered lines for support. "
    "Even unrelated passages can rank. Truncation alone does not warrant a retry."
)
_READ_DESCRIPTION = (
    "Read numbered vault lines from a path. Follow next_line for more. "
    "Pass the earlier hash as expected_sha256 to check the version."
)
_LIST_DESCRIPTION = (
    "Browse one vault directory. Start at the root with an empty path. "
    "Continue with next_offset."
)
_WRITE_GUIDANCE = (
    " Save an unreviewed proposal. Use topic for a new branch or proposal to "
    "revise one. Changes take effect only after the owner reviews and merges. "
    "Note conventions are in AGENTS.md at the root if present. Links use vault "
    "paths. After GIT_FAILED or a lost reply, the push may have succeeded. "
    "Call knowledge_list_proposals, then use knowledge_read with proposal to "
    "check the note on the revised branch or on each branch matching the "
    "topic and path. Rule out a duplicate before retrying."
)
_PROPOSE_NOTE_DESCRIPTION = (
    "Propose a new Markdown note at an unused vault path." + _WRITE_GUIDANCE
)
_PROPOSE_EDIT_DESCRIPTION = (
    "Read the note first, using the same proposal for a revision. Pass "
    "content_sha256 as base_sha256. Replace exact text without line numbers. "
    "Include surrounding lines to make each match unique. Edits apply "
    "in order, all or nothing." + _WRITE_GUIDANCE
)


def create_server(
    policy: PathPolicy,
    *,
    ripgrep: str,
    limits: Limits = DEFAULT_LIMITS,
    embeddings: LocalEmbeddings | None = None,
    vault_remote: str | None = None,
    state_directory: Path | None = None,
    ssh_command: str | None = SSH_COMMAND,
) -> MCPServer:
    """Create a server that serves the knowledge tools.

    Blocking reads and writes run in a worker thread so that they do not
    block the protocol loop. Both searches are awaited directly so
    cancellation reaches the core operation.

    Args:
        policy: The policy for the vault root.
        ripgrep: Path of the ripgrep executable.
        limits: Limits for every operation.
        embeddings: The local model and vector cache; None leaves ranked search
            with keywords only.
        vault_remote: Vault remote URL; configuring it enables proposal tools.
        state_directory: Internal state directory; None uses STATE_DIRECTORY.
        ssh_command: Remote SSH command; None disables it for local tests.

    Returns:
        A server that has not started yet.
    """
    proposal_branches = (
        ProposalBranches(
            policy,
            vault_remote,
            state_directory=state_directory,
            limits=limits,
            ssh_command=ssh_command,
        )
        if vault_remote is not None
        else None
    )

    async def literal(request: LiteralSearchRequest) -> LiteralSearchResult:
        return await search_literal(policy, request, limits, ripgrep=ripgrep)

    async def ranked(request: PassageSearchRequest) -> PassageSearchResult:
        return await search_passages(policy, request, limits, embeddings)

    async def read(request: ReadRequest) -> ReadResult:
        if isinstance(request, ProposalReadRequest) and request.proposal is not None:
            assert proposal_branches is not None
            return await asyncio.to_thread(proposal_branches.read, request)
        return await asyncio.to_thread(read_note, policy, request, limits)

    async def list_(request: ListRequest) -> ListResult:
        return await asyncio.to_thread(list_directory, policy, request, limits)

    async def note(request: ProposeNoteRequest) -> ProposalResult:
        assert proposal_branches is not None
        return await asyncio.to_thread(propose_note, proposal_branches, request, limits)

    async def edit(request: ProposeEditRequest) -> ProposalResult:
        assert proposal_branches is not None
        return await asyncio.to_thread(propose_edit, proposal_branches, request, limits)

    async def proposals(request: ListProposalsRequest) -> ListProposalsResult:
        assert proposal_branches is not None
        return await asyncio.to_thread(proposal_branches.list_proposals)

    tools = [
        _tool(
            "knowledge_search_literal",
            "Search literal text",
            _LITERAL_SEARCH_DESCRIPTION,
            LiteralSearchRequest,
            LiteralSearchResult,
            literal,
        ),
        _tool(
            "knowledge_search_passages",
            "Search passages",
            _PASSAGE_SEARCH_DESCRIPTION,
            PassageSearchRequest,
            PassageSearchResult,
            ranked,
        ),
        _tool(
            "knowledge_read",
            "Read note",
            _READ_DESCRIPTION
            + (
                " Supply proposal to inspect an unreviewed branch. "
                "Otherwise read the checkout."
                if vault_remote is not None
                else ""
            ),
            ProposalReadRequest if vault_remote is not None else ReadRequest,
            ReadResult,
            read,
        ),
        _tool(
            "knowledge_list",
            "List directory",
            _LIST_DESCRIPTION,
            ListRequest,
            ListResult,
            list_,
        ),
    ]
    if vault_remote is not None:
        tools += [
            _tool(
                "knowledge_list_proposals",
                "List proposals",
                "List unreviewed branches and changed paths. Pass a branch name "
                "as proposal to knowledge_read or a write tool to inspect or "
                "revise it.",
                ListProposalsRequest,
                ListProposalsResult,
                proposals,
            ),
            _tool(
                "knowledge_propose_note",
                "Propose note",
                _PROPOSE_NOTE_DESCRIPTION,
                ProposeNoteRequest,
                ProposalResult,
                note,
                destructive=False,
            ),
            _tool(
                "knowledge_propose_edit",
                "Propose edit",
                _PROPOSE_EDIT_DESCRIPTION,
                ProposeEditRequest,
                ProposalResult,
                edit,
                destructive=True,
            ),
        ]
    return MCPServer(
        name="knowledge-server",
        version=importlib.metadata.version("knowledge-server"),
        tools=tools,
    )


class _RawArguments(ArgModelBase):
    """Pass a call's arguments to the tool function unchanged.

    The model declares no fields, so the SDK neither converts JSON strings
    nor validates anything; the request models do all validation.
    """

    model_config = ConfigDict(extra="allow")

    def model_dump_one_level(self) -> dict[str, Any]:
        """Return the arguments as the single `arguments` keyword argument.

        Returns:
            A mapping from `arguments` to the call's argument object.
        """
        return {"arguments": dict(self.model_extra or {})}


def _tool[RequestT: BaseModel, ResultT: BaseModel](
    name: str,
    title: str,
    description: str,
    request_model: type[RequestT],
    result_model: type[ResultT],
    operation: Callable[[RequestT], Awaitable[ResultT]],
    *,
    destructive: bool | None = None,
) -> Tool:
    """Build a tool that validates arguments and translates errors.

    Without `destructive`, the tool is annotated as read-only and idempotent.
    A write tool passes `destructive` and is annotated as neither.
    """

    async def run(arguments: dict[str, Any]) -> ResultT | CallToolResult:
        try:
            try:
                request = request_model.model_validate(arguments)
            except ValidationError as error:
                message = invalid_argument_message(request_model, error)
                return _error_result(
                    KnowledgeError(DomainErrorCode.INVALID_ARGUMENT, message)
                )
            return await operation(request)
        except KnowledgeError as error:
            return _error_result(error)
        # Every other failure becomes a safe INTERNAL_ERROR; otherwise the SDK
        # would log the exception's text. Catch Exception, not BaseException,
        # so that cancellation still propagates.
        except Exception as error:  # noqa: BLE001
            _log_unexpected(name, error)
            return _error_result(KnowledgeError(DomainErrorCode.INTERNAL_ERROR))

    return Tool(
        fn=run,
        name=name,
        title=title,
        description=description,
        parameters=_tool_schema(request_model),
        fn_metadata=FuncMetadata(
            arg_model=_RawArguments,
            output_model=result_model,
            output_schema=_tool_schema(result_model),
        ),
        is_async=True,
        context_kwarg=None,
        annotations=ToolAnnotations(
            title=title,
            read_only_hint=destructive is None,
            destructive_hint=bool(destructive),
            idempotent_hint=destructive is None,
            open_world_hint=False,
        ),
    )


def _tool_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Remove generated model labels while retaining field documentation."""
    schema = model.model_json_schema()

    def clean(value: Any, *, model_schema: bool = False) -> None:
        if isinstance(value, dict):
            value.pop("title", None)
            if model_schema:
                value.pop("description", None)
            for key, child in value.items():
                if key == "$defs":
                    for definition in child.values():
                        clean(definition, model_schema=True)
                else:
                    clean(child)
        elif isinstance(value, list):
            for child in value:
                clean(child)

    clean(schema, model_schema=True)
    return schema


def _error_result(error: KnowledgeError) -> CallToolResult:
    text = json.dumps({"code": error.code.value, "message": error.message})
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def _log_unexpected(tool: str, error: Exception) -> None:
    """Log where an unexpected exception was raised, without its message.

    Exception messages can contain note text, queries, or file paths, so the
    log names only the exception type and the source location.
    """
    frames = traceback.extract_tb(error.__traceback__)
    location = ""
    if frames:
        frame = frames[-1]
        location = f" at {Path(frame.filename).name}:{frame.lineno} in {frame.name}"
    _logger.error(TOOL_FAILURE_FORMAT, tool, type(error).__name__, location)
