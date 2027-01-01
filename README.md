# Knowledge Server

Knowledge Server exposes a personal collection of Markdown notes to AI agents
through the Model Context Protocol (MCP). Keeping the notes in one local
Git-backed folder (a "vault", as in Obsidian) avoids scattering personal
knowledge across separate commercial providers: every connected agent searches
the same collection, reads the relevant lines, and cites the source path and
line number.

Web clients such as ChatGPT, Claude.ai, and Gemini connect over HTTPS, and
local coding agents such as Claude Code and Codex connect over stdio. Both
routes read from the same vault. Over HTTPS, web clients can also propose new
notes and edits on dedicated Git branches, which take effect only after the
vault owner reviews and merges them (local agents can already edit files
directly with their own tools).

## Features

- **Hybrid and exact search.** Ranked search scores Markdown sections by
  keywords (BM25) and meaning (local Granite embeddings on CPU), returning
  numbered excerpts with their enclosing headings. Literal search finds exact
  phrases with `ripgrep`.
- **Verifiable citations.** Reads return line numbers and a content hash so
  agents can cite exact lines and detect concurrent edits before reading
  further or proposing changes.
- **Reviewable write proposals.** Web clients save proposed notes and edits to
  dedicated branches on the vault remote, leaving the local vault checkout
  untouched until the vault owner reviews and merges them.
- **Single-owner HTTPS access.** The HTTP service runs behind Cloudflare Tunnel
  and Cloudflare Access and verifies Cloudflare's signed identity assertions so
  only the vault owner can call its tools.

| Tool | Transport | Purpose |
| --- | --- | --- |
| `knowledge_search_passages` | stdio, HTTP | Rank Markdown sections by keywords and meaning. |
| `knowledge_search_literal` | stdio, HTTP | Match exact substrings (up to five phrases per call). |
| `knowledge_read` | stdio, HTTP | Read numbered line ranges from a note or, over HTTP only, from a proposal branch. |
| `knowledge_list` | stdio, HTTP | List visible Markdown notes and subdirectories. |
| `knowledge_propose_note` | HTTP | Propose a new note on a proposal branch. |
| `knowledge_propose_edit` | HTTP | Propose exact text replacements against a verified content hash. |
| `knowledge_list_proposals` | HTTP | List pending proposal branches and their changed paths. |

## Quick start

### Web clients

ChatGPT, Claude.ai, and Gemini connect over HTTPS to a Linux host running the
HTTP service behind Cloudflare Tunnel and Cloudflare Access:

1. Prepare Cloudflare Access with
   [Use with web clients](docs/use-with-web-clients.md#prepare-cloudflare) and
   download the Granite embedding model with
   [Set up hybrid search](docs/local-embeddings.md).
2. Build and start the container and vault sync timer with
   [Deploy with Docker Compose](docs/deploy-with-compose.md).
3. Publish the tunnel route and connect clients with
   [Use with web clients](docs/use-with-web-clients.md#configure-the-tunnel-route).

### Local agents

Local stdio use needs [uv](https://docs.astral.sh/uv/), ripgrep (`rg`) on
`PATH`, a clone of this repository, and a local vault checkout. Register the
server with the MCP host, replacing the example paths with absolute paths:

Claude Code:

```sh
claude mcp add --scope user knowledge \
  -e KNOWLEDGE_ROOT=/path/to/knowledge-vault \
  -- uv run --project /path/to/knowledge-server --locked knowledge-server
```

Codex:

```sh
codex mcp add knowledge \
  --env KNOWLEDGE_ROOT=/path/to/knowledge-vault \
  -- uv run --project /path/to/knowledge-server --locked knowledge-server
```

The host starts the server on demand. Set up the Granite embedding model and
vector cache with [Set up hybrid search](docs/local-embeddings.md), and see
[Use with local MCP hosts](docs/use-with-local-hosts.md) for configuration
details and troubleshooting.

## Development

For codebase structure and component boundaries, start with the
[architecture overview](docs/architecture.md) and
[design decisions](docs/design-decisions.md). Changes follow a spec-first
workflow governed by the [tool](docs/tool-contract.md) and
[HTTP](docs/http-contract.md) contracts,
[engineering principles](docs/development/engineering-principles.md), and
[repository guide](AGENTS.md).

Local development requires Python 3.14 or later with SQLite FTS5, uv, `make`,
and ripgrep (`rg`). Run the full check suite from the repository root:

```sh
make check
```

`make check` syncs the locked dependencies and runs formatting, lint, type,
test, and whitespace checks. Run `make fix` to apply Ruff's automatic fixes, or
see the [Makefile](Makefile) for individual commands. GitHub Actions runs
`make check` on pushes to `main` and on other branches on request.

## Documentation

### Guides

| Document | Contents |
| --- | --- |
| [Deploy with Docker Compose](docs/deploy-with-compose.md) | Building, installing, updating, and rolling back the Linux HTTP service. |
| [Use with web clients](docs/use-with-web-clients.md) | Configuring Cloudflare Access, connecting web clients, and reviewing proposals. |
| [Use with local MCP hosts](docs/use-with-local-hosts.md) | Registering with Claude Code or Codex and how the tools behave. |
| [Set up hybrid search](docs/local-embeddings.md) | Downloading the Granite embedding model and managing the vector cache. |

### Design and specifications

| Document | Contents |
| --- | --- |
| [Architecture overview](docs/architecture.md) | Components, responsibilities, and trust boundaries. |
| [Design decisions](docs/design-decisions.md) | Architectural rationale, proposal workflow, and accepted risks. |
| [Tool contract](docs/tool-contract.md) | Exact behavior, schemas, limits, and errors for each tool. |
| [HTTP contract](docs/http-contract.md) | HTTP configuration, launch modes, request gate, JWT checks, and logging. |
| [Glossary](GLOSSARY.md) | Definitions of project terms such as "knowledge vault" and "vault owner". |

### Retrieval

| Document | Contents |
| --- | --- |
| [Retrieval design](docs/retrieval/design.md) | Why search uses Markdown sections, hybrid ranking, and a text-free cache. |
| [Retrieval evaluation](docs/retrieval/evaluation.md) | Experiments, model comparisons, and host benchmarks. |
| [Alternatives considered](docs/retrieval/research.md) | Search tools, storage options, and embedding models compared. |
| [Sample notes and retrieval questions](docs/sample-notes.md) | Synthetic test vault, benchmark questions, and evaluation protocol. |

### Project maintenance

| Document | Contents |
| --- | --- |
| [Repository guide](AGENTS.md) | Development workflow and rules for coding agents. |
| [Engineering principles](docs/development/engineering-principles.md) | Guidelines for designing and reviewing code changes. |
| [Writing guidance](docs/development/writing.md) | Conventions for documentation, docstrings, and comments. |
| [Roadmap](docs/roadmap.md) | Active tasks, deferred candidates, and retrieval constraints. |
