# Architecture overview

This document explains what the parts of knowledge-server do and how they work
together. It is an introduction for developers who are new to the code. The
[tool contract](tool-contract.md) defines the exact behavior. Terms such as
"local vault checkout" are defined in the [glossary](../GLOSSARY.md).

## What the server does

knowledge-server lets an AI agent use a personal collection of Markdown notes.
The agent's host application (the MCP host) starts the server and calls its
tools. The agent can search for a phrase, find ranked passages,
read a range of lines from a note, and list a directory. Results name
notes and directories by their path in the vault, so the agent can cite its source.

The server reads notes from the local vault checkout. It never changes a
note, never searches Git history, and never runs code or follows links found
inside a note. Note text is data that the server returns, not instructions
for the server. Over HTTP, when its configuration enables them, three more
tools let an agent propose a new note or an edit, and list the pending
proposals. Each proposal is a Git branch of the vault remote, which the vault
owner reviews and merges into `main`.

## The big picture

A local MCP host starts the server as a subprocess and exchanges messages
over stdio. Web clients reach the [protected HTTP entry
point](#protected-http-entry-point) through a tunnel. Both routes use
the same MCP adapter and knowledge core. Only HTTP can enable proposals.

```mermaid
flowchart TD
    Local["Local MCP host"] -->|stdio| Stdio["__main__.py"]
    Web["Web client"] -->|HTTPS via tunnel| HTTP["HTTP gate on loopback"]
    Stdio --> Adapter["MCP adapter · adapter/server.py"]
    HTTP --> Adapter
    Adapter -->|Validated arguments| Core["Knowledge core"]
    Core -->|Read notes| Vault["Local vault checkout"]
    Core -->|Rank by meaning| Model["Local model and vector cache"]
    Core -->|Proposals over HTTP| Repo["Server's Git repository"]
    Repo -->|Fetch and push branches| Remote["Vault remote"]
```

`config.py` validates the configured root once at startup. The stdio entry
point reads the root from `KNOWLEDGE_ROOT`. The HTTP launcher reads it
from its configuration file and ignores the environment variable.

The layers are separate for these reasons:

- **The adapter knows MCP; the core does not.** The core never imports the MCP
  SDK. It uses ordinary Python functions and data models, so tests can call it
  directly without starting a server, and a second entry point can reuse it.
- **The core owns every decision about the vault.** Which files are visible,
  how much text is returned, and which error applies are decided in the core.
  The adapter only translates between MCP messages and core calls. Because of
  this, all tools follow the same rules.
- **The vault is only read.** For proposals, the server writes only in a
  Git repository of its own, from which it pushes proposal branches. A
  refresh writes only the vector cache. A host
  job synchronizes the local vault checkout with Git, and the vault owner
  merges proposals; both happen outside the server.

## Components

### Models, errors, and limits

`core/models.py` defines a request model and a result model for each tool,
for example `ReadRequest` and `ReadResult`. These Pydantic models reject
unknown fields and wrong types. The adapter builds the MCP tool schemas from
them, so their field descriptions are written for tool callers.

`LiteralSearchRequest` and `PassageSearchRequest` inherit the `path`
field and query validation from `_SearchRequest`. Each describes how
its tool interprets the queries. Only literal search accepts
`case_sensitive` and `max_results`.

Core operations raise one exception type for an expected failure,
`KnowledgeError`, with a code such as `NOT_FOUND` and a fixed message that
never contains the path, note text, or other request data. For
`INVALID_ARGUMENT`, the message is built from the request model's schema, so
it names each rejected argument and its accepted values and follows the
limits automatically.

`core/limits.py` holds every resource limit in `Limits`; `DEFAULT_LIMITS` has
the [contract values](tool-contract.md#initial-limits). Core operations
accept a `Limits` argument, so tests can use small limits instead of large
test files.

### Path and visibility policy: `core/paths.py`

This module is the most important one to understand first. `PathPolicy`
decides which paths a caller can see, and every tool uses it. `resolve()`
checks a root-relative path that a caller supplies, and `visible_child()`
checks an entry found by scanning a directory. Because `visible_child()` uses
`resolve()`, scanning and direct access always agree on which paths are
visible.

Only regular `.md` files in non-hidden directories are visible. Hidden names,
symlinks, special files such as FIFOs, and paths that could leave the root are
rejected; the [contract](tool-contract.md#configuration-and-common-policy)
lists the exact rules. Visibility is separate from readability: a listed note
can still be too large or not valid text.

### Read, list, and the shared loader: `core/reader.py`

`read_note()` and `list_directory()` implement two of the four read tools.

`load_note()` is the shared bounded loader. It opens each path component
relative to its parent without following symlinks, so a symlink or FIFO
swapped in after the policy check is rejected. It reads at most the file-size
limit plus one byte and checks that the text is valid UTF-8. Literal search
uses the same checks through `load_note_text()`. Both loaders can check
the deadline and charge each chunk against a search's byte budget.

`core/search_sources.py` shares directory traversal and scan limits
between literal search and passage selection. Each search counts all
entries it inspects, including hidden entries, and all bytes it loads,
including bytes from skipped notes.

### Write proposals: `core/writer.py` and `core/git.py`

`propose_note()` and `propose_edit()` implement the two write tools.
`ProposalBranches` in `core/git.py` does their Git work and also lists
proposals and reads notes from a branch. It works in the server's own bare
Git repository, `vault.git` under `STATE_DIRECTORY`,
which the launcher creates if it is missing. The server may only read the
local vault checkout and so cannot commit there. Instead, at startup and
before each new proposal, it copies the checkout's commits into its own
repository with a local `git fetch`. The repository holds a copy of every
object it uses, so garbage collection in the checkout cannot remove them.

Each write needs a commit to start from. A new proposal starts from the
commit that the local vault checkout has checked out (`HEAD`). A revision
starts from the newest commit of its proposal branch, which the server first
fetches from the vault remote. `ProposalBranches` checks the path with
`PathPolicy.parse()`, checks each entry on the path in that commit, and loads
a note with the size and encoding checks of the shared loader.

An edit applies exact text replacements to the note's text as the read tools
see it, and keeps the note's BOM and line endings. The writer then builds a
tree in a temporary index, creates the commit with the agent's summary in its
message, and pushes it with a lease: a new branch only if no branch of that
name exists, and a revision only if the branch tip has not moved. One lock
serializes all proposal operations of the process, including the fetches of
listing and reading, because they update the same refs. Git runs as a
subprocess with bounded output, deadlines, and no user or system
configuration. It reaches the vault remote by path, over SSH with the
server's key, or over HTTPS with the server's credential file, as the [HTTP
contract](http-contract.md#launch-modes) describes. The
[contract](tool-contract.md#write-proposals) gives the rules and their
order.

### Literal search: `core/search.py`

`search_literal()` implements `knowledge_search_literal`. It finds lines
that contain any of the requested phrases and returns them in path and
line order. The asynchronous search runs in two stages.

1. **Load.** A worker thread discovers notes with the path policy and loads
   each one with the shared loader. Notes that cannot be read are skipped and
   counted.
2. **Match.** The loaded text, converted to Unicode NFC like the queries,
   goes in sorted path order to one ripgrep process on standard input. Search
   maps each reported line back to a note and line, and checks that it equals
   the text sent.

ripgrep never opens a vault file. A note replaced by a symlink after the
policy check therefore cannot make ripgrep read outside the vault, and a note
edited during the search cannot make a result disagree with the text that was
checked. ripgrep's own ignore-file handling never applies either. Because the
input is in result order, ripgrep stops as soon as one more hit than requested
is found.

Search enforces a deadline and budgets for visited entries, loaded bytes, and
ripgrep output. On a timeout, a cancellation, or an exceeded budget, it kills
and reaps the ripgrep process. A filesystem call that is already blocked
cannot be interrupted, so the loading thread can outlive a search that has
returned. The [contract](tool-contract.md#knowledge_search_literal) gives the
details.

### Ranked search

`search_passages()` in `core/ranked.py` implements
[`knowledge_search_passages`](tool-contract.md#knowledge_search_passages).
A worker thread builds an in-memory SQLite FTS5 index for the requested
scope. `core/terms.py` supplies the same words and character pairs for
indexing, queries and excerpt selection. BM25 ranks sections by keywords
for each phrasing. `core/semantic.py` ranks the same sections by meaning.
The search takes turns across the ranked lists so that neither one query
nor one method can fill the result first. If vector ranking cannot cover
the whole request in time, the search drops it and reports a BM25
fallback.

A ranked search can wait up to 25 seconds for the model. Two threads of
its own keep these waits away from the threads that serve other tools.

`core/passages.py` divides a note into [Markdown
sections](v2/design.md#markdown-passages). Each passage identifies a
path, a hash of the raw bytes and an inclusive line range. It also
locates the title, metadata, ancestor headings and nearby context
so callers can tell which context lies outside the section.

`core/passage_scan.py` scans the requested file or directory and lets
the caller select passages. It checks the whole scope again, even for
an empty selection. A new note could change the answer. If paths,
hashes or skipped sources change, it discards the selection and tries
once more within the same limits. A second change yields incomplete
coverage and no passages. Verified lines come from the load that
confirmed the hash. A follow-up read can check the same hash before
returning lines from the checkout or a proposal.

`core/excerpts.py` groups verified passages by note and fits numbered
source ranges and context into the ranked result's JSON byte limit.

### Local embeddings and the vector cache

An embedding is a vector that represents the meaning of a text. Passages
and queries with similar meanings have vectors with a high dot product.
Both launchers read the optional
[model and cache directories](tool-contract.md#local-embeddings) and pass
them to ranked search as `LocalEmbeddings`.

- `core/embedding_inputs.py` splits a section into pieces that fit the
  model, using the same Markdown blocks as excerpt selection. It records
  the source span of each piece separately from repeated heading context.
  Line numbers start at one. Character offsets start at zero and exclude
  the end position.
- `core/embeddings.py` verifies the pinned files, runs Granite on the CPU
  and scores normalized vectors with NumPy. An input key identifies the
  model configuration and the exact input text.
- `core/inference.py` owns the process's only model session. One thread
  runs one inference at a time. Callers wait outside that thread, so a
  search can fall back while a native call is still running. Refresh
  waits for searches between passages.
- `core/vector_cache.py` reads and refreshes the SQLite file that maps
  input keys to passage vectors. A refresh writes a new file and replaces
  the old one, so a search never sees a partial cache.
- `core/semantic.py` ranks one request. It looks up the inputs derived
  from the live scan, embeds missing ones in memory and keeps them for
  the request's retry.

Only the live source scan can supply a path, version and line range for a
citation. A vector left in the cache for a hidden or deleted note has no
input to match, so it cannot produce a hit.

The `knowledge-server-refresh` command in `refresh.py` refreshes the cache
of a stdio installation. The HTTP server refreshes its own cache on a
background thread in `adapter/http.py`.

### MCP adapter

`__main__.py` is the entry point for the `knowledge-server` command and for
`python -m knowledge_server`. It loads the configuration, creates the
`PathPolicy`, and finds `rg` on `PATH`. If any of these fails, it logs a short
message to stderr and exits with status 1; otherwise it serves the tools over
stdio until the host closes stdin. Logs go to stderr, so stdout carries only
MCP messages.

`create_server()` in `adapter/server.py` registers the four read tools on an
SDK `MCPServer`, and the three proposal tools when its caller passes the vault
remote; only the HTTP launcher does. The request and result models' schemas
become the input and output schemas. For each call, the request model validates
the raw arguments, and the tool calls one core function. Read, list, and the
proposal tools run in a worker thread. The adapter awaits both searches.
Cancellation stops ranked work at a checkpoint and kills any active
literal search subprocess. A `KnowledgeError` becomes a tool error
with the code and message
([format](tool-contract.md#error-and-change-behavior)). Any other exception
becomes `INTERNAL_ERROR`, and the log names only the exception type and source
location, because the exception's message can contain note text or paths.

The SDK's usual tool decorator builds its own lenient argument model, which
would convert `"5"` to `5` and ignore unknown fields. The contract requires
`INVALID_ARGUMENT` for such arguments, so the adapter builds the SDK's `Tool`
objects directly, with an argument model that passes the raw arguments
through to the request model. These SDK classes are not in its public exports,
so check the adapter when upgrading the SDK.

### Protected HTTP entry point

The `knowledge-server-http` command is a second way to reach the same tools:
over HTTP instead of stdio. Only this entry point can serve the write tools. It
listens on `127.0.0.1` (loopback), so only programs in the same network
namespace, such as others on the same machine, can connect. The [HTTP
contract](http-contract.md) specifies its exact checks, and the [design
decisions](design-decisions.md#why-this-remote-route) explain the remote route
through Cloudflare and the VM services.

The HTTP gate checks each request before the MCP SDK receives it.
The SDK serves stateless requests at `/mcp` and returns JSON responses.
The [HTTP contract](http-contract.md#listener-and-request-gate) defines
the limits and rejection responses.

```mermaid
flowchart TD
    Request["HTTP request"] --> Host["Check Host"]
    Host --> Origin["Check Origin if present"]
    Origin --> Auth["Verify the Access assertion"]
    Auth --> Capacity["Reserve a request slot"]
    Capacity --> Body["Limit body size and read time"]
    Body --> SDK["MCP SDK · Streamable HTTP"]
```

The launcher reads one private TOML file, named on the command line, that
holds the launch mode, the root, and the Access settings; it ignores
`KNOWLEDGE_ROOT` and `.env` files. **Synthetic mode** serves only an exact
copy of the invented sample notes, and **vault mode** serves a local vault
checkout or a subtree of it, and refuses to start if it can write to the
root. The HTTP contract's [launch modes](http-contract.md#launch-modes)
give the rules.

The code is in `adapter/`:

- `http_main.py` starts the server. It loads the configuration with
  `http_config.py`, runs the mode's root check (in synthetic mode, the one in
  `synthetic.py`), and starts Uvicorn, the web server, on `127.0.0.1` without
  proxy-header interpretation, so a request cannot change its apparent
  client address or scheme.
- `http.py` creates the SDK's ASGI application (ASGI is Python's standard
  interface between web servers and applications) and wraps all of it, on
  every path, in `HTTPApplication`, the gate. The gate also applies the
  request bounds and adds `Cache-Control: no-store` to its responses.
- `http_auth.py` holds the bounded, rate-limited signing-key cache
  (`CachedKeys`) and the assertion check (`AssertionVerifier`, built on
  PyJWT), which returns only yes or no.
- `http_logging.py` restricts the HTTP process's log to fixed startup and
  event categories and each request's method, status, and latency. It drops
  all other diagnostics, which could contain tokens, headers, queries, or
  note text.

[Compose](v2/maintenance.md) runs the locked HTTP image. The application
can rebuild its temporary Git repository from the read-only checkout
and remote branches. The vector cache survives replacement in a named
volume. The host timer runs `deploy/sync-vault` as the checkout owner.
It records the time of the last verified pull independently of application
health. The [tunnel connector](v2/maintenance.md#connect-the-tunnel) runs
outside this Compose project and can serve other services.

## Trust boundaries

A remote read must pass four checks. Cloudflare Access authenticates the
client at the edge. The server independently verifies the assertion,
validates the arguments and limits access to the requested files.

```mermaid
flowchart TD
    Client["Web client"] --> Access["Cloudflare Access"]
    Access -->|Owner sign-in and Access assertion| Gate["HTTPApplication"]
    Gate -->|Verified assertion| Adapter["MCP SDK and adapter"]
    Adapter -->|Validated request| Core["Knowledge core"]
    Core -->|PathPolicy and resource limits| Files["Visible notes under the root"]
```

1. **Cloudflare Access.** At the edge, Access
   authenticates the web client with OAuth and lets a request through only
   if the owner-only policy allows it. It then adds the Access assertion
   to the request.
2. **Assertion verification.** Cloudflare Tunnel and cloudflared carry
   the request to the VM. Other programs in the same network namespace
   can connect directly to the loopback listener. The gate checks that
   Cloudflare signed the assertion for the configured Access application
   and the pinned [owner subject](http-contract.md#owner-identity),
   the vault owner's identifier. Only then does the SDK see the request.
3. **Arguments.** Authentication shows who is calling, not that the
   arguments are safe. The adapter validates the raw arguments with the
   tool's request model, so the core receives a typed request and never sees
   HTTP headers, tokens, or raw MCP arguments.
4. **Files.** A valid request still gets no general file access. The core
   offers only the four read operations and the proposal operations.
   `PathPolicy` decides which paths are visible, also in proposal commits,
   and the core modules enforce the content and resource limits. The deployment
   restricts application writes to private state and temporary storage.

On the stdio route, the vault owner's MCP host starts the server, so there is
no authentication; argument validation and the file limits are the same as
for HTTP. The [request gate](http-contract.md#listener-and-request-gate) and
[assertion validation](http-contract.md#assertion-validation) rules give the
exact Host, Origin, claim, signing-key, and request-limit checks.
