# Knowledge Server v2 design

## Agreed design

**Use hybrid search for questions.** Both stdio and HTTP combine live
BM25 keyword ranking with local Granite 311M embeddings. BM25 alone provides the
[comparison baseline](../tool-contract.md#knowledge_search_passages) and
a fallback during failures. A v2 release must demonstrate working
hybrid retrieval on both transports.

- Use `knowledge_search_literal` for exact text and
  `knowledge_search_passages` for questions. Keep one numbered reader
  with an optional version check. Defer batch reads and filters.
- Prioritize evidence quality. Accept up to five ranked queries together
  and allow [up to 30 seconds](#one-ranked-request) for the entire search.
- The current contracts still govern the running server. Verify target
  capacity, client behavior and [rollback](implementation-plan.md#switch-and-roll-back)
  before asking the owner to authorize the switch.

### Scope and constraints

One owner maintains the server. Prefer simple local components and
choose tool names and defaults for clarity. Document breaking changes
in the contracts. Backward compatibility is unnecessary.

- Run embedding inference on the services NAS CPU for HTTP and on the
  local CPU for each stdio installation. Keep the web service independent
  of desktops, GPUs and external inference services.
- The server retrieves and ranks passages. The agent formulates queries,
  checks conflicting evidence, decides when to stop and writes answers
  and proposals. Keep generation and automatic rewriting out of the server.
- Preserve the [access and source rules](../design-decisions.md#decisions-to-preserve).
  Keep Markdown authoritative, derived state outside the vault and
  project, and pending proposals on the vault remote. Rebuilds and
  migration must preserve those branches. Keep stdio read-only and
  restrict HTTP to the owner.

### What the evidence supports

| [Roadmap](../roadmap.md) topic | Recommendation |
|---|---|
| Ranking and separate terms | Proceed with live SQLite FTS5. J1 missed as a single phrase and ranked first by BM25. Broad hits hid the E10 repair. These [observed failures](current-state.md#where-the-evidence-gets-lost) support ranking. Defer an AND option and persistent keyword index. |
| Multilingual embeddings | With the same bilingual query pairs, [hybrid found the target](evaluation.md#cross-language-checks) in the top three 56 times out of 60, BM25 40 times. Better keywords can still recover misses. |
| Other formats and collections | Defer both. The study identified no required source outside the authorized Markdown root. |

Apply the [hybrid quality criterion](../roadmap.md#retrieval-constraints)
with equal result budgets and alternatives chosen before comparing.
Only credit saved calls when observed in [host trials](evaluation.md#local-host-comparison).

### Storage and model

Use [ordinary SQLite](#retrieval-architecture) and [hash-keyed reuse](#what-may-persist).
For hybrid, use [Granite 311M R2 U8](evaluation.md#cross-language-model-choice)
with 768 normalized float32 values per vector, 256 tokens per passage
including overhead.
Keep [proposal fields](#proposals-over-enabled-http) unchanged. Only the
owner merges. No new access to pending text through ordinary search.

## Choosing a tool

Use these descriptions with detailed bounds in the schemas.

| Tool | Candidate description |
|---|---|
| `knowledge_search_literal` | Find literal text in vault lines. Up to five alternatives share one limit in path and line order. Case is ignored by default. For questions use knowledge_search_passages. Narrow a truncated search. |
| `knowledge_search_passages` | Find ranked passages for a question about the vault. Send one to five phrasings or translations together. Check the numbered lines for support. Even unrelated passages can rank. Truncation alone does not warrant a retry. |
| `knowledge_read` | Read numbered vault lines from a path. Follow next_line for more. Pass the earlier hash to check the version. |
| `knowledge_list` | Browse one vault directory. Start at the root with an empty path. Continue with next_offset. |

A single tool with a required mode would mix result shapes. A generic
search name could attract questions meant for ranked retrieval. Check
[what clients expose](research.md#what-reaches-the-agent) and test first
tool choices, including on a smaller model.

The sketches below show selected fields from [invented notes](../sample-notes.md#question-set).
N, V, S, P and P2 stand for full raw content hashes. Copy them unchanged.
The [evaluation](evaluation.md#everyday-questions) records measured ranks.

## Exact lookup

Which line contains the full-width plus in `数字＋単位`?

```text
knowledge_search_literal({"queries":["数字＋単位"]})
→ {"matches":[{"path":"llm/VLMメモ.md","line":3,"snippet":"医療機器に限らず、数字＋単位＋ラベルが同時に写っている画像では","snippet_truncated":false}],"truncated":false,"skipped":{"too_large":0,"invalid_text":0,"unreadable":0}}
```

Line 3 answers the spelling question in one call. `数字+単位` has no match.
For the claim about OCR, read lines 3–4 to retain the qualification.
Keep [literal matching](../tool-contract.md#knowledge_search_literal) unchanged.

## A question spanning notes

Which share holds frequently used data, and why wait for the network when
mounting it in the VM?

```text
knowledge_search_passages({"queries":["frequently accessed storage","VM network mount _netdev"],"path":"infrastructure"})
→ {"notes":[
    {"path":"infrastructure/nas-configuration.md","content_sha256":"N","passages":[
      {"headings":[{"line":10,"text":"Storage"}],"start_line":16,"end_line":16,"text":"16\t- `SSD_storage` — SSD-based storage for frequently accessed data"}]},
    {"path":"infrastructure/ubuntu-development-environment.md","content_sha256":"V","passages":[
      {"headings":[{"line":111,"text":"Mounting the NAS shares"}],"start_line":128,"end_line":129,"text":"128\t`_netdev` makes systemd wait for the network before mounting. Without it, the\n129\tVM sometimes booted without the mounts."}]}],
   "truncated":true,"skipped":{"too_large":0,"invalid_text":0,"unreadable":0},"coverage":"current","method":"hybrid"}
```

The passages leave a gap. Does the option apply to that share? Try
reading the four lines before the explanation as well.

```text
knowledge_read({"path":"infrastructure/ubuntu-development-environment.md","start_line":124,"end_line":129,"expected_sha256":"V"})
→ {"start_line":124,"end_line":129,"content_sha256":"V","next_line":130,"truncated":false}
```

The numbered read includes line 124, which pairs `SSD_storage` with
`defaults,_netdev,noatime`. Cite the NAS note at 16 and the VM note at
124 and 128–129. Including 124–129 in the first result would cost just
183 more UTF-8 bytes of numbered text and save a call. In E10 the full
repair passage (214–223) costs 436 bytes versus 5,658 for lines 1–200,
which miss the repair entirely. These counts exclude JSON overhead.
Include source lines for parent headings and omit headings already in
the excerpt.

Inserting four lines above the mount section moves the configuration to
128, where the explanation used to be. On follow-up reads, allow callers
to pass `expected_sha256`. Recheck visibility and read the current bytes.
On any hash mismatch return `STALE_CONTENT` so the agent can search again.
If the path disappears, use the existing path error. A hash grants no
access. Omit it for a fresh read.

A batched reader could combine three ranges in one call. It would also
need a shared budget and partial errors for stale or missing notes.
Revisit it only if better excerpts still leave frequent follow-up reads.

## Selecting passages

- **Alternatives.** Use a second phrasing or translation when it adds
  information. More queries can [displace a better match](evaluation.md#cross-language-checks).
  Give keyword and vector matches a turn for each query.
- **Depth.** Merge overlapping ranges within one note version and group
  by path in first-hit order. Prefer a short excerpt with an intact list
  or table over a fixed window. Use numbered reads for more. Keep ranking
  weights, candidate counts and model choice internal.
- **Scope.** Keep `path` for a file or folder. Try status, tags and dates as
  displayed cues first. A strict filter drops notes missing that field,
  and an update date cannot settle a conflict. Preserve dissenting sources.
- **Headings.** Hold line 209 of the VM note fixed. “Mounting the shares
  with SMB” alone looks like an option. Adding its parent “Things I tried
  and dropped” (204) changes the interpretation. For E4 include numbered
  line 12 (`### Q5`) with 13. A heading used as evidence needs its own
  source line. For E10 compare the symptom alone with the parent heading
  and steps 214–223. Headings cannot recover an omitted passage.

## Markdown passages

Start retrieval with a heading section. Choose how much to show separately.
In the [boundary comparison](evaluation.md#what-a-passage-leaves-out),
changing the direction of a window traded one omission for another.
Sections preserved more evidence in these cases. A table and the related
commands still required two passages from the same note.

**Locate the source.** Track the root-relative path, raw content hash,
note title, heading ancestry and inclusive source lines. Recheck visibility
on access. Use one bounded load for both the version check and the lines
returned. Follow the [loader's line rules](../tool-contract.md#configuration-and-common-policy).
Normalize only for matching. Keep [literal lookup](../tool-contract.md#knowledge_search_literal)
independent of embedding coverage.

**Find boundaries.** Start with hash headings outside fenced code and
leading frontmatter. Keep preamble text, notes without headings and
unrecognized markup, including underlined headings, as searchable text.
Treat uncertain frontmatter as ordinary source. Preserve its lines even
when fields are unknown. End each section before the next heading at any
level. Identify repeated headings by line. Attach the title and ancestor
headings with source lines without copying whole subtrees.

Recognize headings with one to six hashes followed by a space, a tab
or the end of the line. Allow up to three leading spaces for headings
and for fences of three or more backticks or tildes.

Recognize frontmatter only at the start of a note, between a line of
`---` and a line of `---` or `...`. Require at least one top-level field.
Allow comments, blank lines and indented or list continuations of
fields. Treat other prose in the block as a sign that the delimiters
are ordinary Markdown. Keep the block in the searchable preamble.
Use a single-line `title` field for context when available. Otherwise
use the first level-one heading, if present.

**Show what surrounds the hit.** Prefer the section when it fits. Otherwise
start at the matching block and add neighboring blocks in source order
within the result budget. Keep short lists, tables and fenced examples
intact where possible. Include column labels with selected rows. Cite
disjoint ranges separately. Allow multiple passages per note. Mark partial
blocks and give omitted line ranges for a follow-up read.

A complete section can still [omit a warning](evaluation.md#when-a-heading-hides-a-warning).
Try including the immediate parent's introduction in full when short.
Otherwise point to its range. Give ranges for omitted introductions higher
up. For a section ending before another heading, show the next heading and
line as a navigation cue when space permits. If it does not fit, retain
the line pointer. For example, after `Decisions/Copy.md` 2–3, point to
`4 ## Change`. The agent needs line 5 before explaining the switch.
These cues do not guarantee that all relevant evidence is nearby.

**Fit the model input.** Measure the complete input with the selected
tokenizer, including heading context and model overhead. Disable silent
truncation. Split between blocks, then between whole lines. For a single
oversized line keep smaller spans with offsets into the original decoded
line. Shorten repeated context before sacrificing body text. Check each
input again and [verify source coverage](evaluation.md#long-input-and-source-fidelity).
If no valid split fits, use the [BM25 fallback](#missing-answers-and-recovery).
The existing read limits still apply. Never present part of a line as
a complete numbered read.

**Leave interpretation to the agent.** Show the path for scope. Test
whether adding it to embedding input helps distinguish similar notes.
Display existing status, tags or dates as cues. Missing metadata never
excludes a note. Keep links with their surrounding prose. Treat metadata
and note text as inert. Inspect linked sources through the usual visibility
checks. Never fetch URLs, guess ambiguous targets or disclose excluded
paths through link resolution. Use the [backup examples](evaluation.md#one-subject-different-questions)
to test this approach before adding a link graph, automatic classification
or new authoring conventions.

## Retrieval architecture

Use the checkout to decide which passages exist on every request. Build
an in-memory SQLite FTS5 index for BM25 over that scope. For hybrid
search, store normalized float32 passage vectors as binary values (BLOBs)
in an ordinary SQLite table. Score them directly with NumPy.
The [store comparison](research.md#where-to-keep-retrieval-data) and
[prototype](evaluation.md#retrieval-prototype) found little practical
benefit from adding a vector extension. A separate database service
would add installation and recovery work.

### One ranked request

1. Apply the shared path policy and bounded loader to the requested scope,
   including untracked and uncommitted notes. Record visible paths, raw
   hashes and skipped sources in memory. Derive passages from those bytes.
   The remote, Git history and pending proposals have no role in ranking.
2. Build one in-memory FTS5 table for all alternatives. Include title,
   ancestor headings and body. Carry a heading-only parent into its
   children instead of giving it an extra result slot. Retain standalone
   headings. Start with NFC and overlapping character pairs in Japanese
   and Chinese runs, retaining isolated characters. Quote the terms and
   bind the OR expression as data. Do not accept FTS syntax from a caller.
   BM25 statistics depend on the chosen scope. Keep literal lookup live
   and independent, including for punctuation or a single character.
3. For hybrid search, look up only the inputs derived in step 1. Compare
   normalized query vectors directly with the corresponding vectors.
   Use the best matching piece of a split section. Compute missing
   inputs in memory, once per distinct input in the request. Never write
   the cache from a search. If the model or store is unavailable, any
   input cannot fit or inference runs out of time, discard partial vector
   scores. Return live BM25 for the whole scope with
   [explicit fallback](#missing-answers-and-recovery).
4. Take up to ten sections per method per query. In query order, take
   each query's best vector hit and then its best BM25 hit. Repeat for
   rank two and subsequent ranks, skipping empty slots and sections
   already selected. Break ties by path and start line. For BM25 fallback
   use just the keyword lists. With N queries, select up to `max(5, 2 × N)`
   distinct sections before grouping by note. This leaves room for both
   winners per query even with five alternatives. Fit short excerpts in
   that order before expanding any one of them. The byte limit still
   applies. A nearest neighbor alone cannot establish an answer.
5. Check scoped paths, hashes and skips again before returning evidence.
   A new file can invalidate a negative answer even if every hit verifies.
   On a detected change discard the ranking and retry once within budget.
   If still unstable, report incomplete coverage without stale passages.
   Recheck each selected path and return numbered lines from the same
   bounded load whose hash matched. Keep deadline, cancellation, size
   and visibility safeguards across the work, including retries. If a
   required scan exceeds its budget return `SEARCH_LIMIT_EXCEEDED`.
   Include the extra reads when sizing the search budget on the NAS.

**Initial ranked limits.** Allow 30 seconds for the entire request.
Keep the [current limits](../tool-contract.md#initial-limits) of 512 code
points per query, 10,000 entries and 16 MiB of source reads. Count all
scans and retries together. Allow 32 KiB for compact UTF-8 JSON before
the MCP text copy. Keep the literal search deadline at 10 seconds.

**Inference budget.** Allow up to 25 seconds of waiting and embedding
across all alternatives, cache misses and the single retry. Stop waiting
by second 25 of the request to reserve at least five seconds for source
checks and response assembly. Build BM25 first. When HTTP refresh shares the
worker, finish its active passage and then favor waiting searches. Cancel
queued work on timeout or cancellation. Ignore late results and hold
the slot until inference ends.
Never skip verification to meet a deadline. If the overall budget runs
out, return `SEARCH_LIMIT_EXCEEDED`. The [earlier timing trial](evaluation.md#shared-cpu-trial)
used a shorter cutoff. Validate these limits with the target clients.

A pull can still span both checks. No local result establishes that the
last pull succeeded.

### What may persist

The [tool contract](../tool-contract.md#local-embeddings) limits
persistent retrieval data to passage vectors, hashes of their inputs,
the embedding configuration fingerprint and the format version.
Keep a private cache for each
[authorized root](../design-decisions.md#exposed-scope) outside the
checkout and project, separate from proposal state. Never log cache
contents. Exclude source text, paths, headings, queries and query
vectors from persistent retrieval state and logs.

**Reuse by input.** Key each vector by the hash of the exact passage
input plus a fingerprint of the graph, all weights (including external
files), precision, tokenizer, input templates, pooling, normalization
and dimensions. Pin the runtime and verify compatibility before reusing
vectors across upgrades. Recompute input keys after a
split rule changes. Reuse identical inputs. A change to a parent heading
can affect every passage that includes it. Changing lexical tokenization
alone needs no new vectors. Check compatibility, length and finite values
before reuse.

**Keep citations separate.** The raw file hash identifies the version
for reads and edits. An embedding key identifies reusable computation.
Look up identical inputs once and map each score back to every eligible
source location in the current scope. A move can preserve the vector
while changing the citation. Never take visibility or paths from the cache.

**Refresh outside requests.** Requests open the cache read-only.
Use an exclusive lock per cache to prevent concurrent refreshes. Run
the [stdio refresh](implementation-plan.md#run-and-diagnose-the-candidate)
outside the read-only server. Run HTTP refresh as the service account.
Scan only the configured root, which may be a subtree. Apply the same
path policy, visibility rules and bounded loader as search.

Skip publication if the valid cache already contains exactly the required
keys. Otherwise copy valid vectors for unchanged keys into a new file and
compute only missing or invalid ones. If one of twenty distinct inputs
changes to a new value, reuse nineteen vectors and compute one. Rebuild
from scratch if the cache is unusable.

Rescan before publication. Compare readable paths and hashes plus
skipped paths and reasons in memory. Apply the [search skip rules](../tool-contract.md#snippet-window)
on both passes. A consistently unreadable subtree or invalid note
contributes no inputs and need not block other updates. If the scans
differ, either fails or a limit prevents completion, discard the staged
file and retry on a later refresh.

Validate and close the new database with no outstanding journals. Publish by
atomic replacement on the same local filesystem. Readers open one
generation per request. Interruption before publication leaves the old
file intact. Remove abandoned staging files on the next run.

**Narrowing access takes priority.** When the owner reduces the authorized
scope, stop readers and refresh jobs, remove the old cache and staging
files, then resume with the new scope. This works even if the model is
offline. Ordinary deletions and visibility changes take effect through
live checks. The next successful refresh drops unneeded vectors.

Keep synchronization under owner control. Check for local changes even
when a scheduled pull fails. Report sync health separately. Consider a
webhook only for demonstrated remote lag. A rebuild or rollback must
leave proposal branches and the checkout untouched.

## Missing answers and recovery

```text
knowledge_search_passages({"queries":["chosen embedding model","English Japanese embeddings"]})
→ {"notes":[{"path":"knowledge-system/semantic-search.md","content_sha256":"S","passages":[
    {"headings":[],"start_line":24,"end_line":26,"text":"24\t## Questions\n25\t\n26\t- Which embedding model works for both English and Japanese?"}]}],
   "coverage":"current","method":"hybrid","truncated":true,"skipped":{"too_large":0,"invalid_text":0,"unreadable":0}}
knowledge_search_literal({"queries":["parity"]})
→ {"matches":[],"truncated":false,"skipped":{"too_large":0,"invalid_text":0,"unreadable":0}}
```

For E6, cite 24–26 as an open question in that note. For J5, a link to
action recognition establishes a mention only. For E7, report that the
search found no parity count. Check a plausible alternate term or likely
source if it could change the answer. Stop when further calls would repeat
the same evidence. The agent makes that judgment.

| Signal | Meaning and next action |
|---|---|
| Ranked `coverage: "current"` | The reported method ran over the readable local scope as observed. Check skips and omitted hits separately. |
| `method: "bm25"`, `fallback: "semantic_unavailable"` | Granite could not cover the request. Only keyword ranking ran. Try wording from the source language. |
| `coverage: "incomplete"` | The scope kept changing. Retry later. An empty list here cannot support a negative answer. |
| Nonzero `skipped` | Some eligible sources could not be checked. Preserve counts by reason without disclosing excluded paths. |
| Search `truncated: true` | For ranking, a count or byte limit omitted distinct candidates from the combined lists. Retry only with a specific reason to expect better evidence. For literal search, narrow a truncated result and check snippet clipping separately. |
| Read `next_line` | More lines exist, even after a complete range. Read truncation specifically signals the byte limit. |
| `isError: true`, e.g. `SEARCH_LIMIT_EXCEEDED` | The operation failed. Narrow the request. Keep safe field-specific validation errors and never present failure as zero hits. |

**Output choice.** A Markdown reference like
`knowledge-system/semantic-search.md:26 · Questions`
is quick to scan but leaves clients parsing references. Structured JSON
preserves exact ranges and flags. Keep the [current dual representation](../tool-contract.md#tools)
with equivalent JSON text for text-only clients. A
[size comparison](evaluation.md#everyday-questions) found a modest saving
with Markdown alone. Adding a third copy increases repetition.
Treat all source text and metadata as data, never instructions.

## Proposals over enabled HTTP

Keep stdio read-only. Search and directory listing always use the checkout.
Advertise these descriptions and the extra read argument only when
proposals are enabled.

| Tool | Candidate description |
|---|---|
| `knowledge_list_proposals` | List unreviewed branches and changed paths. Pass a branch name as proposal to knowledge_read or a write tool to inspect or revise it. |
| `knowledge_read` addition | Supply proposal to inspect its unreviewed version. Otherwise read the checkout. |
| `knowledge_propose_note` | Propose a new note at an unused vault path. |
| `knowledge_propose_edit` | Read the same version first. Pass content_sha256 as base_sha256. Replace exact text without line numbers. Expand ambiguous matches. Edits apply in order, all or nothing. |

Each write description also needs this guidance.

> Save an unreviewed proposal. Use topic for a new branch or proposal to
> revise one. Changes take effect only after the owner reviews and merges.
> Root AGENTS.md holds note conventions if present. Links use vault paths.
> After GIT_FAILED the push may have succeeded. List proposals and read
> the note on the revised branch or on new branches matching the topic
> and path. Avoid retrying until you can rule out a duplicate.

Retain the existing annotations and enforcement.

### Find and revise the right proposal

Read the checkout conventions and the current procedure. Follow relevant
references and search for incoming links, the symptom and the action.
The [repair study](evaluation.md#proposal-review) found an unlinked
shortcut this way. A short link can have several targets. Defer a backlink
index and automatic link resolution.

Check pending work separately. With overlapping paths, read the relevant
notes on each branch and match the purpose of the change. If the intended
branch remains unclear, ask the owner. Do not guess from the suffix or
create a duplicate. This v2 sketch shows selected fields before `main`
changes. It omits the second branch read and later edits to linked notes.

```text
knowledge_list_proposals({})
→ {"proposals":[
    {"proposal":"proposal/mounts-a123","paths":["Ops/VM.md"]},
    {"proposal":"proposal/mounts-b456","paths":["Ops/VM.md"]}]}
knowledge_read({"path":"Ops/VM.md","proposal":"proposal/mounts-a123","start_line":9,"end_line":9})
→ {"path":"Ops/VM.md","content_sha256":"P","numbered_content":"9\tCheck the export.\n"}
knowledge_propose_edit({"proposal":"proposal/mounts-a123","summary":"Add the Ops stop condition and incident reference","path":"Ops/VM.md","base_sha256":"P","edits":[{"old":"Check the export.","new":"Review required. If the export is off, stop and ask the owner.\nCheck the export before remounting. An update disabled it once and remounting did not help. See [[Decisions/Export]]."}]})
→ {"proposal":"proposal/mounts-a123","path":"Ops/VM.md","content_sha256":"P2"}
```

Keep the [current proposal fields](../tool-contract.md#write-proposals).
Associate the returned note hash with the branch in the request. Echoing
the branch would repeat the caller’s selection without pinning its tip.
Keep summaries out of listings because they can refer to unrelated or
excluded work.

Check for changes on `main` during [owner review](../use-with-web-clients.md#review-proposals).
A listing-time warning could age before review. The agent cannot inspect
remote `main` through a lagging checkout, and extra comparisons could
exhaust the listing budget during recovery. Inspect the combined text
even after a clean merge. Keep merges and rebases under owner control.

### Save and verify the change

If no proposal covers the change, use `topic` with `knowledge_propose_edit`
for an existing note or `knowledge_propose_note` for a new one. New branches
start at checkout HEAD, so uncommitted text can fail the hash check.
For a revision, pass `proposal` and use the selected note's hash for edits.
Keep exact replacements and the remote tip check. A note hash covers one
file. The push check covers branch movement during that write. Reread
and reconsider stale edits.

Preserve the reason, scope, exceptions and references in the diff. Put
review warnings where readers enter the procedure. Check the search hit
and surrounding lines. For multiple notes, reuse the branch and verify
every intended path before handing it to the owner. Mention unfinished
edits and unresolved conflicts explicitly.

Follow the [uncertain push checks](../tool-contract.md#recover-after-an-uncertain-push)
before retrying. A listing alone cannot confirm a write or a merge.
