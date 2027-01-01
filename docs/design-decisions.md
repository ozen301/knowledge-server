# Design decisions

This document explains why Knowledge Server works as it does: its goal, the
decisions to preserve, the remote route for web clients, and its trust
boundary. The [architecture overview](architecture.md) describes the
components, the [tool contract](tool-contract.md) and the [HTTP
contract](http-contract.md) specify exact behavior, and the
[roadmap](roadmap.md) lists active tasks and candidates for later work.

## Goal

Give AI agents bounded, citable access to a personal Markdown vault, and let
remote clients propose changes on Git branches without modifying canonical
notes directly. Markdown files in the vault remain authoritative; every
derived index and cache can be rebuilt from them.

## Scope and context

This is a personal project. The vault owner is its only user and maintains it
by hand, and availability is best effort: if the service stops, the vault
owner restarts it. These assumptions keep operations simple. They do not weaken
the note-access boundaries, which stay strict for every transport.

The remote route needs one Linux host with systemd, here called the VM, that
runs the server and cloudflared.

The server is one Python package that runs as a single process: an MCP
adapter over an MCP-free knowledge core of typed functions and data models,
without plugin frameworks, dependency-injection containers, or generic backend
abstractions.

## Decisions to preserve

1. **Read the local vault checkout.** Uncommitted and untracked eligible notes
   are visible. Git history is not searched, and synchronization remains a task
   for the vault owner, outside request handling.
2. **Use one visibility policy for every tool.** Hidden paths, symlinks, and
   unsupported types cannot become visible through another tool. Every
   symlink is rejected, even one to another note, because a symlink can point
   outside the vault and can change after a check. Git ignore rules are not
   an authorization system.
3. **Keep literal and ranked search separate.** Literal search finds the
   exact phrase `ECC Ryzen`. Ranked search can return a passage containing
   either word or one with a similar meaning. Separate tools let agents choose the matching rule and
   result format. A literal search can try several alternative phrases in
   one call to save round trips.
   Hits do not say which query matched, because ripgrep does not report it
   and adding it would need more passes or a matcher of our own.
4. **Make responses bounded and citable.** Return logical paths, line numbers,
   explicit truncation, and useful errors. Never expose server paths through
   raw exceptions. Read results number every line, because hosts cited wrong
   lines when a read returned only the first and last line numbers.
5. **Keep stored text inert.** Notes are retrieved data, never executable
   instructions. The service does not execute embedded code or
   automatically fetch Markdown URLs. Write-tool descriptions do point
   remote clients to note conventions in `AGENTS.md` at the root if
   present; [proposal workflow](#proposal-workflow) explains why that
   exception is safe.
6. **Keep operational state separate.** Operational state, such as the
   vector cache and the server's Git repository for proposals, lives
   outside both the vault and the source repository and can be rebuilt.
   Proposals are not operational state but pending note content, which
   cannot be rebuilt. They live on branches of the vault remote, so
   that the vault owner can review them in any clone.
7. **Use ripgrep for literal search.** Its integration must use the
   shared file policy, bounded subprocess output, deadlines, and cancellation.
   ripgrep is the current implementation choice, not a permanent requirement;
   [existing implementation choices](#existing-implementation-choices) states
   when to reconsider it.
8. **Writes are proposals that the vault owner reviews.** The service
   never changes a canonical note. Over HTTP, an agent can save new notes
   and edits as a [proposal](tool-contract.md#write-proposals), a branch of
   the vault remote; it takes effect only when the vault owner merges it
   into `main`. A new proposal starts from the commit of the local vault
   checkout, so that the vault owner can merge it like any other branch.
   Local hosts can edit the vault directly, so stdio stays read-only. The
   deployment also keeps the local vault checkout read-only.

The server needs write access to the vault remote: an SSH key or an HTTPS
access token of the service account, or, for a vault remote on a network share
mounted on the VM, write access to the repository's directory. None of these
limits that access to some branches, so a compromised server could change
`main`. Unreviewed text also stays in the history of the vault remote, its
backups, and every clone that fetched a proposal branch, even after the branch
is deleted. The vault owner accepts both risks, so that proposals can be
reviewed in any clone with Git alone. The synchronization uses the same
access outside the HTTP process, so the first risk covers the sync job too.

The design assumes that the vault owner controls the local vault checkout and
that concurrent edits are trusted. Path checks and symlink rejection protect
the tool boundary, but they do not isolate the service from a hostile local
process running as the same OS user. Stronger isolation requires a restricted
process with appropriately restricted filesystem permissions.

### Proposal workflow

Because only the vault owner merges into `main`, the proposal workflow keeps
pending text isolated and gives the reviewer complete, readable diffs:

- **Pending text stays separate.** Search and `knowledge_list` always read
  the local vault checkout. An agent reads a proposal only by naming its
  branch in `knowledge_read`.
- **Agents search for related notes themselves.** Short links such as `[[VM]]`
  can match more than one note, so the server does not maintain a backlink
  index or guess link targets. Agents search for incoming links, symptoms,
  and pending proposals directly, and ask the vault owner when the intended
  branch is unclear.
- **Listings omit summaries and conflict warnings.** A commit summary can
  refer to unrelated or excluded work, and a "`main` changed" warning can go
  stale before review while adding comparisons that risk exhausting the
  listing budget. Even a clean Git merge can combine two edits into
  contradictory instructions, so the vault owner always reads the combined
  note text during [review](use-with-web-clients.md#review-proposals).
- **Writes rely on hashes and leases.** `knowledge_read` returns
  `content_sha256` without echoing the branch name, which could imply the
  branch has not moved. Pushes use `--force-with-lease` so concurrent writes
  cannot overwrite a branch tip. Because a listing alone cannot confirm a
  write or merge, callers follow the
  [uncertain-push recovery checks](tool-contract.md#recover-after-an-uncertain-push)
  after `GIT_FAILED` or a lost reply.
- **Note conventions stay in root `AGENTS.md`.** Web clients do not see
  vault files unless they read them, and Claude.ai does not pass MCP
  server `instructions` to the model, whereas both ChatGPT and Claude.ai
  expose tool descriptions. The write-tool descriptions therefore point
  clients to `AGENTS.md` at the root (if present) without prescribing when
  to call a tool, which ChatGPT flags as suspicious instructions;
  `AGENTS.md` itself states which steps apply to remote clients. Because
  only the vault owner merges into `main`, an unreviewed proposal for
  `AGENTS.md` stays on its branch unless explicitly read there.

## Existing implementation choices

Two implementation choices carry trade-offs worth revisiting only when a
specific trigger occurs:

- **ripgrep matching.** Search loads and checks every note in its scope in
  Python and uses ripgrep only to match the loaded text. Consider an
  in-process matcher only when performance work or a matching requirement
  that ripgrep cannot meet justifies changing the match stage. A replacement
  must keep the agreed case behavior, citations, budgets, cancellation, and
  skipped counts. It is not known whether Python
  matching can reproduce ripgrep's case-insensitive behavior exactly.
- **Internal SDK classes.** To keep strict argument validation, the adapter
  builds tools from SDK classes that the SDK does not export, as the
  [architecture overview](architecture.md#mcp-adapter) explains. Revisit the
  public registration APIs at the next related adapter change or SDK upgrade,
  without weakening validation.

The synthetic HTTP mode and its manifest guard remain beside the real-vault
mode. They serve as a troubleshooting and regression check with invented
notes.


## Why this remote route

ChatGPT, Claude.ai, and Gemini connect to a public HTTPS endpoint on a
Cloudflare-managed domain. Cloudflare Access, with Managed OAuth and an
owner-only policy, signs the vault owner in; Cloudflare Tunnel then forwards
each request, with a signed assertion, to an HTTP entry point in the adapter
layer. The core stays MCP-free, and stdio and the tool contracts stay
unchanged. The [HTTP contract](http-contract.md) specifies the entry point.

Reasons for this route:

- One vendor-neutral HTTPS endpoint serves ChatGPT, Claude.ai, and Gemini
  without relying on provider-specific tunnel features.
- Cloudflare acts as the OAuth authorization server, so the project
  implements no OAuth server. It also serves OAuth discovery and dynamic
  client registration at the edge, so the origin serves only the MCP
  endpoint.
- cloudflared connects outbound, so no inbound router port forwarding is
  needed, and administration stays on a private network.
- The origin also validates Cloudflare's signed assertion and the pinned
  owner identity, so a request that reaches it without passing Access cannot
  use the tools.

Accepted limitations: Cloudflare handles decrypted traffic and keeps
provider-side logs, the client's provider receives the tool results, and a
policy change does not revoke issued tokens at once, so the route relies on
the [emergency stop](#shutdown-and-revocation) instead. Replacing Managed
OAuth, for example with WorkOS AuthKit, changes the trust boundary and needs
a new design review.

## Trust boundary and data handling

TLS ends at the Cloudflare edge, and the tunnel encrypts traffic between
Cloudflare and cloudflared. The last hop is plain HTTP on loopback, with
cloudflared and the server running in the same VM. Cloudflare therefore
handles decrypted requests and responses, including queries and note
excerpts, and keeps its own operational logs. Each web client's provider
(OpenAI, Anthropic, or Google) receives the tool results, just as each local
host's provider does. The [log policy](http-contract.md#logging) covers only
the application's logs. Cloudflare and the providers manage their own logs.

Text that a client writes is untrusted, like note text. A proposal can hold
anything the conversation produced, including instructions that a note or a
web page injected. It reaches the knowledge vault only through the vault
owner's review of the diff, and the read tools return proposal text only
when the agent names a proposal branch. Proposal text crosses Cloudflare and
the provider like excerpts do.

Because these parties see note text, real notes are served only after the
vault owner has reviewed them and the client account's training, retention,
and admin access, and has authorized the [exposed scope](#exposed-scope).

## Edge configuration

The edge admits only the vault owner and nothing else reaches the origin:

- One dedicated Access application covers the whole MCP hostname, no other
  service shares the hostname, and the tunnel routes only this hostname to
  the origin. Another route or policy on the hostname could otherwise expose
  the tools.
- The allow policy admits only the vault owner's identity, with no bypass for
  tool routes.
- No Cache Rule or Page Rule covers the MCP hostname, so the edge never
  serves a stored response, which could contain note text, to another
  request.
- If Cloudflare blocks legitimate requests, narrow only the specific
  incompatible setting so that other protections stay in place. Do not
  disable protections in bulk.

## Runtime isolation

The single-owner, best-effort assumptions in [scope and
context](#scope-and-context) keep the runtime simple. They do not relax the
authentication, path, key-cache, resource, or logging protections, which are
part of remote exposure, not later cleanup. Investigate capacity or
performance only if ordinary use reveals errors or unacceptable delays.

Each write request and proposal listing is bounded, but nothing bounds the
total size or number of proposals. Only the vault owner can call the tools,
and the vault owner deletes merged and rejected branches. Objects that
accumulate in the server's repository can fill temporary storage or disk.
They cannot change a canonical note. Client-side write confirmation cannot
be relied on: once asked to draft or update a note, a client such as ChatGPT
may call a proposal tool immediately without a separate confirmation prompt.

### VM services and network

Build the HTTP image on the service host and run it with Compose. One vault
owner maintains one HTTP installation, so publishing through a registry
would add a workflow, credentials and package access without a second
consumer. Python and uv stay inside the image build. The host needs network
access and spare CPU and disk space during a build. Keep the previous image
for rollback, because rebuilding an old commit can pick up newer base image
packages. Reconsider a registry if several hosts need the same image.

Route the MCP hostname through the cloudflared instance that already serves
the host's other services. The server verifies the Access assertion on every
request, whichever connector delivers it. A separate connector could be
stopped on its own, but it would add a second process, token and update path
for one route. The cost is that a connector failure affects every service, and
moving the route between hosts requires edits in the Cloudflare dashboard.

Host networking keeps the listener on loopback and preserves access to
other host loopback services. Use only a trusted shared host.

- **Synchronization.** A host systemd timer updates a dedicated
  checkout using the same scoped HTTPS credential as the server. Short
  polling keeps the read path independent of the network without adding
  a webhook listener. Consider a webhook only if the sync delay causes real
  problems. The sync job follows force-pushes because the vault owner
  sometimes amends a pushed commit. An accidental force-push therefore also
  reaches the checkout. The container sees a read-only mount even though
  the sync account owns the checkout.
- **Merging proposals.** The server only reads the local vault checkout, so
  it creates proposal commits in a bare Git repository of its own and pushes
  them to the vault remote. It copies the checkout's history into that
  repository instead of borrowing the checkout's objects through a Git
  object alternate, because garbage collection in the checkout could delete
  borrowed objects that the server still needs. Compose uses a bounded tmpfs for
  this copy to avoid permanent duplicate history. The repository holds
  nothing that exists only there once a push succeeds, so it can be deleted
  while the server is stopped, and the next start rebuilds it. The vault owner
  merges or deletes proposal branches in any clone, and the next pull brings
  the merged notes to the local vault checkout. The review needs no session on
  the VM and no server stop.

### Exposed scope

The root is explicit configuration. It can be the whole checkout or one
subtree, with read-only access for the server; tool paths and citations are
relative to that root. A selection spread across several directories needs
its own design. Only `vault` mode serves real notes, and only for a scope
that the vault owner has authorized; a change of scope needs a new
authorization.

## Shutdown and revocation

Stopping the origin is the local shutdown: it removes access without
interrupting other services that share cloudflared, and access returns after
the origin restarts. The [emergency stop](deploy-with-compose.md#emergency-stop)
removes the container, so a reboot does not start it again. It depends on
management access to the VM, which the vault owner accepted.
Cloudflare does not document how deleting a published route affects active
connections, so a stop from the Cloudflare side is not relied on; test it,
with Access protection in place, before relying on it.

Never disable or delete Access protection as a kill switch, because removing
the gate does not stop routing. A policy change alone is not a verified stop.
A dedicated, tested deny-all policy may add protection, but do not assume it
acts at once. Managed OAuth reevaluates policy when a token is refreshed, so
assume that issued tokens stay valid until they expire.
