# Retrieval design

This document explains why agents search the vault the way they do: the choice
of tools, why notes are divided into sections, why ranked search combines
keywords with meaning, and what the vector cache may hold. Read it before
changing any of these, to see which problem a choice solves and what it costs.

The [tool contract](../tool-contract.md) specifies the exact behavior and
limits, so look there for rules. The [evaluation](evaluation.md) holds the
measurements behind the design, and the [alternatives](research.md) explain
what else we considered. Examples such as E10 refer to the
[sample questions](../sample-notes.md#question-set).

## The problem

Even in a small vault, a literal search can find the right note without
showing the lines that answer the question. Three sample questions show how:

- **Too many hits (E10).** `share is not mounted` finds only the heading of the
  repair steps. With `NAS` added as an alternative, broad matches fill the
  result limit before it reaches the repair.
- **Different wording (J1).** `一人称視点 三人称視点 利点` finds nothing, because
  no line contains the whole string. Searching for each word separately gets 12
  matching lines, but the benefits are above the match.
- **Missing context (E4).** The only hit for `middle ground` leaves out the
  answer, Q5, which is in the heading just above it. Better ranking of single
  lines would not help.

Ranked search addresses the first two by ranking whole sections by keywords
and meaning. Returning the section with its headings addresses the third.

## Main choices

- **Use hybrid search for questions.** Both stdio and HTTP combine live BM25
  keyword ranking with local Granite 311M embeddings. With the same bilingual
  query pairs, [hybrid found the target](evaluation.md#cross-language-checks)
  in the top three 56 times out of 60 and BM25 alone 40 times. BM25 remains the
  comparison baseline and the fallback during failures.
- **Keep literal search.** Agents still need exact text, such as an error
  message or a spelling.
- **Prefer evidence quality to speed.** A ranked search accepts up to five
  queries together and may take up to 30 seconds.
- **Let the agent interpret.** The server retrieves and ranks passages. The
  agent writes the queries, checks conflicting evidence, decides when to stop
  and writes answers and proposals. Keep text generation and automatic
  rewriting of queries out of the server.
- **Run inference locally.** The HTTP service uses its host's CPU, and each
  stdio installation uses its own. Neither depends on a desktop, a GPU or an
  external inference service.

The [decisions to preserve](../design-decisions.md#decisions-to-preserve)
apply throughout, and the [roadmap](../roadmap.md#candidates) lists deferred
extensions and the
[criteria for judging retrieval changes](../roadmap.md#retrieval-constraints).

## Choosing a tool

Agents choose a tool from its name and description. A single search tool with
a required mode would mix two result shapes, and a generic search name could
attract questions meant for ranked retrieval. The descriptions therefore say
which tool suits questions and what to do with a truncated result. Before changing tool names or descriptions, check
[what clients expose](research.md#what-reaches-the-agent) and verify which
tool agents select first, including on smaller models.

Literal search also answers what ranked search cannot. For example, it shows
that `数字＋単位` occurs with a full-width plus on line 3 of `llm/VLMメモ.md`, and
that `数字+単位` does not occur. To support the claim made on that line, an agent
still needs to read lines 3–4 for the qualification.

## A question spanning notes

Which share holds frequently used data, and why wait for the network when
mounting it in the VM? One ranked search with a query for each part returns a
line from the NAS note and an explanation of `_netdev` from the VM note. A gap
remains: does the option apply to that share? The answer is four lines above
the explanation, on line 124.

This example led to three choices:

- **Show more context when there is room.** Including lines 124–129 in the first
  result would cost just 183 more UTF-8 bytes of numbered text and save a call.
  In E10 the full repair passage costs 436 bytes, versus 5,658 for lines 1–200,
  which miss the repair entirely. These counts exclude JSON overhead.
- **Let a read check the version.** Inserting four lines above the mount section
  moves the configuration to line 128, where the explanation used to be. An
  agent that passes the earlier hash gets `STALE_CONTENT` and searches again
  instead of citing the wrong line. A hash grants no access.
- **Defer batch reads.** A batched reader could combine three ranges in one call,
  but it would need a shared budget and partial errors for stale or missing
  notes. Revisit it only if better excerpts still leave frequent follow-up
  reads.

## Selecting passages

- **Alternatives.** A second phrasing or translation helps when it adds
  information, but more queries can
  [displace a better match](evaluation.md#cross-language-checks). Each query
  therefore gets a turn for its keyword and vector matches.
- **Depth.** A short excerpt with an intact list or table is more useful than a
  fixed window. Agents use numbered reads for more. Keep ranking weights,
  candidate counts and the model choice internal.
- **Scope.** Callers can narrow a search to a file or folder. Status, tags and
  dates are only displayed. A strict filter would drop notes that lack the
  field, and an update date cannot settle a conflict. Preserve dissenting
  sources.
- **Headings.** A parent heading can change what a passage means. “Mounting the
  shares with SMB” alone looks like an option, but its parent is “Things I tried
  and dropped”. A heading can also be the evidence, as in E4, so it needs its
  own source line. Headings cannot recover an omitted passage.

## Markdown passages

The [contract](../tool-contract.md#markdown-sections) defines the sections.

**Why sections.** In the [boundary comparison](evaluation.md#what-a-passage-leaves-out),
changing the direction of a fixed window traded one omission for another.
Sections preserved more evidence. A table and the related commands still
required two passages from the same note.

**Why show what surrounds a hit.** A complete section can still
[omit a warning](evaluation.md#when-a-heading-hides-a-warning) in its parent's
introduction or in the section that follows. Results therefore include a short
introduction from the immediate parent, give line ranges for longer or higher
ones and point to the next heading. For example, after lines 2–3 of the invented
note `Decisions/Copy.md`, the result points to `4 ## Change`, because the agent
needs line 5 before explaining the change. These cues do not guarantee that all
relevant evidence is nearby.

**Why split long sections.** The model input must fit without truncation, or the
end of a section could never be found. Splitting at blocks and lines keeps lists
and tables together, and each piece keeps its
[source position](../tool-contract.md#local-embeddings). Repeated
headings give way before body text does.

**Why leave interpretation to the agent.** Existing status, tags and dates are
cues, and missing metadata never excludes a note. Links stay with their
surrounding prose, and the server never guesses an ambiguous target. Any
proposed link graph, automatic classification, or authoring convention should
be tested against the
[backup examples](evaluation.md#one-subject-different-questions) first.

## Retrieval architecture

The checkout decides which passages exist on every request. Ranked search
builds its keyword index in memory each time and stores only vectors, as binary
values in an ordinary SQLite table that NumPy scores directly. The
[store comparison](research.md#where-to-keep-retrieval-data) and
[vector store benchmark](evaluation.md#vector-store-benchmark) found little
practical benefit from a vector extension. A separate database service would
add installation and recovery work.

### One ranked request

The [contract](../tool-contract.md#knowledge_search_passages) lists the steps.
These are the reasons behind them:

- **Build the keyword index live.** A new or edited note is searchable at once,
  and nothing from a hidden or deleted note can remain. BM25 scores depend on
  the chosen scope.
- **Take turns between methods and queries.** Adding reciprocal ranks favored
  any passage found by both methods over the best hit of either one.
  [Alternating](evaluation.md#cross-language-checks) kept both routes useful.
  With N queries, a result holds up to `max(5, 2 × N)` sections, which leaves
  room for the best hit of each method for every query.
- **Fall back completely.** If some passages still have no vector when time runs
  out, a vector ranking would favor the others. The search then drops all vector
  scores and reports the fallback.
- **Check the sources again before answering.** A new file can invalidate a
  negative answer even if every hit is still correct. The search retries once.
  If the notes keep changing, it reports incomplete coverage instead of stale
  passages.
- **Stop inference at second 25.** This reserves at least five seconds for the
  source checks and the response. Never skip verification to meet a deadline.
  See the [host measurements](evaluation.md#performance-and-resource-use) for
  observed latency under load.

A nearest neighbor alone cannot establish an answer. A pull can span both
checks, and no local result establishes that the last pull succeeded.

### What may persist

The [contract](../tool-contract.md#local-embeddings) limits the cache to
vectors, input hashes, a configuration fingerprint and a format version.

- **Keep text and paths out.** Vectors and hashes are all that a search needs to
  reuse. Anything else would create a second copy of private notes.
- **Reuse by input.** Vectors are keyed by the exact input, so editing one
  passage recomputes only that passage. Changing a parent heading affects every
  passage that includes it. A change to the keyword tokenization needs no new
  vectors, and a change to the splitting rules needs new ones only for inputs
  that differ.
- **Keep citations separate.** The hash of a note's bytes identifies the version
  for reads and edits. A vector's key identifies a reusable computation. Moving
  a note keeps the vector while changing the citation.
- **Refresh outside requests.** A search only reads the cache. A refresh writes a
  new file and replaces the old one, so an interruption leaves the previous
  cache intact and a search never sees a partial one.
- **Narrowing access takes priority.** Before serving a smaller part of the
  vault, [remove the old cache](../local-embeddings.md#narrow-the-root). This
  works even if the model is unavailable.

## Missing answers and recovery

An answer can be wrong when supporting evidence is absent or provisional, so
results preserve cues that let the agent qualify its reply:

- **E6, an open question.** Searching `chosen embedding model` matches a
  question about which model to choose, supporting a reply that the choice
  remains open rather than settled.
- **J5, a mention.** A link to action recognition shows only that a note
  mentions the topic, not which model is planned.
- **E7, no answer.** Zero literal hits for `parity` show only that the
  spelling was absent from the searched text, not that the parity count is
  zero.

Agents decide when to try an alternate term and when further calls would
repeat the same evidence, guided by these response signals:

| Signal | What it tells the agent |
|---|---|
| `coverage: "current"` | The reported method ran over the readable scope; skipped files and `truncated` still require checking. |
| `coverage: "incomplete"` | Files in scope kept changing, so the agent should retry later and cannot treat an empty result as a negative answer. |
| `fallback: "semantic_unavailable"` | Only keyword ranking ran, so queries need wording in the language of the notes. |
| Nonzero `skipped` | Some eligible notes could not be checked. |
| `truncated: true` in ranked search | A count or byte limit dropped distinct candidates; retrying helps when a change in scope, query wording, or query order gives a specific reason to expect better evidence. |
| An error, such as `SEARCH_LIMIT_EXCEEDED` | The search failed rather than returning zero hits. |

**Why structured results.** A Markdown reference such as
`knowledge-system/semantic-search.md:26 · Questions` is quick to scan but leaves
clients parsing references. JSON preserves exact ranges and flags. A
[size comparison](evaluation.md#everyday-questions) found only a modest saving
with Markdown.
