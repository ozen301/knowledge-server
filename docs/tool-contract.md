# Tool contract

This document specifies the four read tools, the three
[proposal tools](#write-proposals), their limits, and their errors. Changes
should update this document and the corresponding tests together. The
protected [HTTP entry point](http-contract.md) serves the read tools with the
same behavior and, when its configuration enables them, the proposal tools.
Stdio serves only the read tools.

## Configuration and common policy

- The root is the directory the tools expose: the local vault checkout or
  one subtree of it. For stdio, `KNOWLEDGE_ROOT` is required and names it;
  for HTTP, the [launch configuration](http-contract.md#launch-configuration)
  does. The root must be an explicit absolute path to an existing directory
  that is readable and searchable. It is resolved once on startup, and a root
  symlink may resolve at that point. Never default to the process working
  directory, home directory, or the vault remote. The read tools read files
  directly and do not inspect Git metadata, except `knowledge_read` with
  `proposal`. Only the [proposal tools](#write-proposals) and that read run
  Git, in a repository of the server's own.
- Root visibility is all non-hidden Markdown notes. Tool arguments cannot
  expand access beyond the configured root and common policy.
- API paths use `/`, relative to the configured root. Empty string means the
  root for list/search only. Accept spaces and Unicode. Preserve case and
  Unicode spelling; do not URL-decode paths.
- Reject absolute paths, Windows drive/UNC paths, backslashes, NUL/control
  characters in Unicode category `Cc`, and `.` or `..` path components. Reject
  repeated or empty internal components and multiple trailing slashes. A single
  trailing slash is accepted only for directory-capable inputs and requires the
  final target to be a directory; a trailing slash on a file-only input is
  invalid. Empty path is accepted only for directory-capable inputs. Do not use
  string-prefix tests for containment; inspect components with `lstat` before
  following anything and check resolved ancestry.
- Reject every symlink below the configured root, including links targeting
  another in-root file. Reject special files such as FIFOs and devices. Only
  regular files and real, non-symlink directories are eligible.
- Reject any hidden component (starting with `.`), including `.git` and
  `.obsidian`. Files must have a case-insensitive `.md` suffix. Do not expose
  other file names through listing.
- `.gitignore`, `.ignore`, global Git ignores, and ripgrep user configuration
  must not silently change visibility. An eligible ignored Markdown note
  remains accessible through every tool.
- A listing may show visible ordinary subdirectories even when they contain no
  eligible notes. It must not recurse into them automatically.
- File contents: strict UTF-8, no NUL bytes. A leading UTF-8 byte order mark
  (BOM) is accepted and is not part of the text, so a file that contains only
  a BOM is empty. A U+FEFF character elsewhere is ordinary text.
- Normalize CRLF to LF. After that, LF is the only line boundary: a lone CR
  and Unicode separators such as U+2028, U+2029, and U+0085 are characters
  within a line. This keeps line numbers consistent with ripgrep. A final
  newline does not create an extra empty line: `a\nb` and `a\nb\n` both have
  two lines, `\n` has one empty line, and an empty file has zero lines.
- Enforce the readable/searchable file-size limit below on the raw bytes,
  before BOM removal and CRLF normalization. Read at most that amount plus one
  sentinel byte rather than trusting a prior stat alone. Larger files may be
  listed but are not read or searched.
- Tool results and tool errors contain no host absolute paths, command lines,
  or raw subprocess stderr. This applies to server-generated metadata; do not
  rewrite path-like text authored inside a note.
- Logs go to stderr and exclude secrets, note contents, and query text,
  including values embedded in exception messages. Stdout carries only protocol
  output.

The shared policy determines path visibility; content/size checks determine
readability. A listing can show a visible file that is too large to read,
but hidden or disallowed paths are never exposed.

Validate a relative API path's lexical form before checking hidden components
or filesystem existence. The [error mappings](#error-and-change-behavior)
define the resulting codes and the remaining order of checks.

## Local embeddings

Stdio accepts optional `KNOWLEDGE_MODEL_DIR` and `KNOWLEDGE_CACHE_DIR`
settings. HTTP uses the [launch configuration](http-contract.md#launch-configuration).
Configure both directories or neither. Use absolute paths to separate
directories outside the project, vault checkout and proposal repository.
Resolve symlinks before checking for overlap. Reserve a private cache
directory for each authorized root. Literal search never uses these
files. Ranked search [falls back to BM25](#knowledge_search_passages)
without them. The server never downloads models. Only a
[cache refresh](#cache-refresh) writes the cache.

Local inference uses the [pinned Granite 311M R2 U8 files](retrieval/evaluation.md#repeat-the-model-trial)
on CPU. Verify the model and tokenizer before loading. Use the first
token of the last hidden layer without a prompt prefix. Normalize each
768-dimensional float32 vector to unit length and score by dot product.
Reject invalid shapes, nonfinite values and zero norms. Never expose
runtime diagnostics, paths, queries or note text in errors or logs.

Measure complete inputs including special tokens without padding or
truncation. A passage input holds one [Markdown section](#markdown-sections),
with the note title and the section's own and enclosing headings repeated as
context where they fit. Limit it to 256 tokens. If a section is too long,
split it between Markdown blocks (such as paragraphs, lists, tables and
fenced code), then between whole lines, then within a single line. Preserve
decoded body text in order with exact line and character offsets. Shorten
repeated context before splitting the body. Reject an input that cannot fit.
Keep a query intact within the model's 32,768-token limit.

Each process loads the model on first use and shares one session between
ranked searches and any background refresh. Run one inference at a time.
A refresh submits one passage at a time and waits while any search is
using the model. A search queues at most one inference. On cancellation
or timeout, remove it from the queue. An inference that has already
started keeps the model busy until it ends, and its result is dropped.
If loading fails, the next request tries again.

Only passage vectors, hashes of exact inputs, the embedding configuration
fingerprint and cache format version may persist in a retrieval cache.
Keep paths, headings, source text, queries and query vectors out of
persistent state, and never log cache contents. The checkout determines
visibility and citations. No tool writes this cache.

Key each vector by a hash of the configuration fingerprint and the exact
input text. The fingerprint covers the model file, precision, tokenizer,
input and context templates, pooling, normalization, dimensions and the
versions of the inference libraries. A change to any of them makes every
stored vector unusable. Identical inputs share one vector, whatever their
location in the vault.

### Cache refresh

A refresh makes the cache hold one vector for each distinct passage input
under the root. `knowledge-server-refresh` runs one refresh with the stdio
settings and requires both embedding directories. It exits with status 0
after a refresh, or 1 with a fixed message on failure. It reports only the
number of vectors computed and reused. The HTTP server
[refreshes in the background](http-contract.md#background-cache-refresh).

- Hold an exclusive lock on the cache directory. A second refresh of the
  same cache fails without changing anything.
- Create the cache directory with mode 0700 if it is missing and its files
  with mode 0600. Remove staging files left by an interrupted refresh.
- Scan the root with the path policy, loader, skip rules and scan budget
  of ranked search. There is no deadline.
- Reuse a stored vector only if the format version, configuration
  fingerprint and input hash match and it is a finite unit vector of the
  right length. Compute the others. Rebuild an unusable cache from scratch.
- If the cache already holds exactly the required valid vectors, leave the
  file unchanged.
- Otherwise write a staging file and scan again. If the readable paths,
  hashes or skipped sources differ, or any step fails, discard the staging
  file and keep the previous cache.
- Validate the closed staging file and publish it by atomic replacement.
  A search reads one published file for its whole request, including the
  retry.

## Limits

These values are enforced. Tests may inject smaller limits to exercise
boundaries without large or slow fixtures.

| Setting | Value |
|---|---|
| Maximum readable/searchable file size | 1 MiB |
| Maximum queries per search | 5 |
| Maximum query length | 512 Unicode code points, for each query |
| Literal search results: default / maximum | 20 / 50 |
| Maximum snippet length | 300 Unicode code points |
| Read range: default / maximum | 200 / 200 lines |
| Maximum returned read content | 32 KiB of UTF-8 line text, without line-number prefixes |
| Directory page: default / maximum | 100 / 200 entries |
| Literal / ranked search deadline | 10 / 30 seconds |
| Waiting and embedding in a ranked search | Until second 25 of the request |
| Ranked searches running at once per process | 2 |
| Maximum ranked result (compact UTF-8 JSON) | 32 KiB |
| Maximum filesystem entries visited per search | 10,000 |
| Maximum source bytes per search | 16 MiB |
| Maximum subprocess output per search | 4 MiB |
| Maximum immediate entries scanned per directory listing | 10,000 |
| Maximum text per write request | 256 KiB of UTF-8 |
| Maximum edits per edit request | 100 |
| Maximum branches and changed paths scanned per proposal listing | 10,000 |
| Maximum output per Git command | 4 MiB |
| Git deadline: local command / fetch or push | 10 / 30 seconds |

The filesystem-entry budgets count every directory entry inspected before
visibility filtering, but excluded directories are not traversed. The
source-byte budget counts raw bytes actually loaded while validating candidate
files, including sentinel bytes and bytes from files later skipped, even when
a later read of the file fails. The subprocess-output budget and the Git
output limit count stdout and stderr together. The listing limit counts
branches and changed paths before filtering.

The write-text limit counts the UTF-8 bytes of `content`, or of all `old` and
`new` texts of an edit request together. JSON escaping can enlarge the text in
the request. Ordinary Markdown grows little, and non-ASCII characters at most
triple when written as `\uXXXX`. A text at the limit can exceed the HTTP entry
point's 1 MiB request body only if the client writes most characters as
`\uXXXX`; the entry point then returns 413, and nothing is written. The edit
limit bounds the work of one request, because each edit searches the whole
note.

## Tools

All numbers are strict integers (booleans and numeric strings are invalid).
Reject invalid bounds rather than silently widening requests. Return
object-shaped typed results. Use the SDK's typed-output support to produce
successful structured content and its equivalent JSON text representation. Map
domain failures to MCP tool errors with `isError=true`; let the SDK handle
malformed protocol requests. Arguments that do not match a tool's input schema
or its bounds, including unknown, missing, or wrongly typed fields, are a
domain failure with `INVALID_ARGUMENT`, not an SDK validation message. Every
read tool is annotated as read-only, non-destructive, idempotent, and
closed-world; [write proposals](#write-proposals) gives the proposal tools'
annotations. Annotations describe the tools but do not enforce the policy.
[Official tool
specification](https://modelcontextprotocol.io/specification/2026-07-28/server/tools),
[SDK structured
output](https://py.sdk.modelcontextprotocol.io/servers/structured-output/).

### knowledge_search_literal

```text
knowledge_search_literal(
    queries: list[str],
    path: str = "",
    max_results: int = 20,
    case_sensitive: bool = false
)
```

- `path` may name an eligible file or visible directory; directory search is
  recursive.
- `queries` holds 1 to the query-count maximum queries. A line matches when
  it contains at least one of them (OR), so one call can try alternative
  wordings. Duplicate queries are allowed and have no effect.
- Each query is a literal substring within one line. Preserve spaces; reject
  whitespace-only queries, newlines, NULs, and queries exceeding the
  query-length limit. No regex, query language, stemming, or implicit word
  splitting.
- Search compares the notes and the queries in Unicode Normalization Form C
  (NFC), so canonically equivalent text matches: `é` stored as one code point
  or as `e` followed by a combining accent (U+0301), and `が` stored as one
  code point or as `か` followed by a combining voiced mark (U+3099). The
  query limits apply to the queries as sent, before normalization. A query
  matches whole NFC characters only, so `Herve` does not match `Hervé` in
  either form. Compatibility forms remain distinct, because search does not
  apply NFKC: full-width `＋` does not match half-width `+`.
- Case behavior follows ripgrep's Unicode-aware case-insensitive matching on
  the NFC text unless `case_sensitive=true`; include non-ASCII cases in
  fixtures. A few equivalent forms do not match ignoring case, because NFC
  composes one case but not the other: `j` followed by U+030C becomes `ǰ`
  (U+01F0), while `J` followed by U+030C has no composed form.
- One hit per matching line, even with multiple occurrences on that line or
  matches of several queries. A hit does not say which query matched. Sort
  paths case-sensitively by Unicode code-point order, then by line number. No
  relevance score.
- `max_results` must be at least 1 and at most the search-result maximum. It
  limits the hits of all queries together, so a query with many hits in
  early paths can leave no room for the others. Fetch one additional hit to
  determine result-limit truncation.
- Snippet: a window of the NFC form of the matching line around the first
  match of any query on that line, as [defined below](#snippet-window). Paths
  and line numbers refer to the original note and allow a full read.
- Search does not paginate: narrow the path or the queries when truncated.
- Missing/disallowed explicit targets are errors. During recursive search,
  unreadable, invalid-encoding, oversized, or concurrently removed files are
  skipped and counted by reason, without exposing hidden filenames.

Result shape:

```json
{
  "matches": [
    {"path": "Hardware/NAS.md", "line": 12, "snippet": "ECC memory", "snippet_truncated": false}
  ],
  "truncated": false,
  "skipped": {"too_large": 0, "invalid_text": 0, "unreadable": 0}
}
```

`truncated` means more matches were found than returned. `skipped` counts,
by reason, the eligible files that could not be searched; a nonzero count
means that the result may miss matches, independently of `truncated`.
Ordinary policy exclusions do not count as skipped. Do not claim an exact
total hit count.

#### Snippet window

The snippet is an exact substring of the NFC form of the matching line, with
no ellipsis or other marker added. The line is the reader's version of it:
without a leading BOM or the line ending, and without whitespace trimming.
Where the note stores decomposed text, the snippet looks the same as the note
but contains different code points. Build the `old` text of an edit from
`knowledge_read`, not from a snippet: a snippet's text can fail to match the
note, or match a different line. The first match is the first occurrence of
any query that ripgrep reports on the line. Its start and end are code point
positions derived from ripgrep's reported byte offsets, not from the query
length, because a case-insensitive match can differ in length from the
query. With `L` as the snippet-length limit, a line of at most `L` code points
is the whole snippet. For a longer line, the snippet is exactly `L` code
points; a match that fits is centered, with an odd extra code point after it,
and the window slides to stay inside the line.
With `start` and `length` measured in code points:

```text
if length <= L: start = clamp(match_start - (L - length) // 2, 0, len(line) - L)
else:           start = match_start
snippet = line[start : start + L]
```

`snippet_truncated` is true when the snippet is shorter than the whole line.
It does not show whether the match itself was cut; that happens only for a
match longer than `L`, and the caller can read the whole line. Because the
window counts code points, a cut can split a character made of several code
points, such as a letter with a combining accent or an emoji sequence.

For example, with `L = 10`, the line `abcdefghijklmnop` and the query `h`
give `defghijklm`; the query `b` gives `abcdefghij`; the query `o` gives
`ghijklmnop`.

#### Execution and budgets

Count a discovered file that disappears or becomes inaccessible before it can
be read as `unreadable`. A subdirectory that cannot be scanned also counts as
one `unreadable` item, because the notes in it could not be searched. An
explicit target follows the [error mappings](#error-and-change-behavior)
instead. If a directory is replaced by a symlink after it was checked, its
entries are rejected when they are checked from the root, so its notes are
missing from the result without being counted; no name from outside the root
is exposed.

Search loads each candidate note with the reader's bounded loader, which
opens every path component without following symlinks, and counts skipped
notes by reason. It then sends the loaded text, in result order, to one
ripgrep process on standard input. The text is the reader's version,
without a BOM, with CRLF normalized to LF, and with every line ending in LF,
converted to NFC. NFC does not add or remove line breaks, so the line numbers
are those of the original note. ripgrep never opens a vault file, so a file
changed or replaced after loading cannot affect the matches. Its
`--max-count` of `max_results + 1` stops the search once the result is known
to be truncated. ripgrep requirements:

- Fixed-string JSON output, `--encoding none` so that byte offsets refer to
  the bytes sent, and an explicit case option.
- An argument-list call (`shell=False`) with each query passed as the value
  of its own `-e`, explicit options, and a minimal environment, so user
  configuration cannot change behavior.
- Each reported line must equal the sent line at the reported position;
  otherwise the result is `SEARCH_FAILED`.
- Standard input is written while standard output and error are read,
  concurrently and in bounded chunks, and the output budget is checked before
  more output is kept. ripgrep may stop reading its input
  early after `--max-count`; that is not a failure.
- Exit status 0 means matches, 1 means no matches, and any other status or a
  signal is `SEARCH_FAILED`.
- On timeout, cancellation, or an exceeded budget, the process is killed and
  reaped. A further cancellation during the reap takes effect after it.

The deadline starts with the request. Discovery and loading run outside the
event loop and stop at the next entry, file, or read chunk after the deadline
or a cancellation. A filesystem call that is already blocked cannot be
interrupted: the search still returns at the deadline, and the background
work stops when that call returns.

Exceeding the deadline or the visited-entry, source-byte, or subprocess-output
budget is a `SEARCH_LIMIT_EXCEEDED` error, without partial results. Only the
caller's `max_results` limit produces a successful truncated response.
ripgrep's JSON output contains each matching line in full, so a few matches on
very long lines can exceed the output budget.

### knowledge_search_passages

```text
knowledge_search_passages(queries: list[str], path: str = "")
```

Use ranked search for questions. The path, query count, length, character
restrictions, skip counts and explicit target errors are the same as for
[literal search](#knowledge_search_literal). There is no query syntax.
Use literal search for exact punctuation or spelling.

- Build one in-memory SQLite FTS5 index per attempt over the current
  [Markdown sections](#markdown-sections), including titles
  and ancestor headings. Index a frontmatter title by its value. Keep
  the field name in the preamble only. Normalize to NFC for matching. Use overlapping
  character pairs in Japanese and Chinese runs and retain isolated
  characters. Bind quoted terms as alternatives. A query with no terms
  contributes no BM25 hits.
- Rank the sections for each query with BM25 and by the dot product of
  [Granite vectors](#local-embeddings). The best piece of a split section
  gives its vector score. Take up to ten sections per method, breaking
  ties by path and then starting line.
- In request order, take each query's best vector hit and then its best
  BM25 hit. Repeat for each following rank. Skip empty places and
  repeated sections. Select at most the larger of five and twice the
  query count. Group by path in first-hit order.
- Read vectors from the cache by input hash. Embed the queries and any
  missing passages in memory, once per distinct input in the request.
- Use BM25 alone for all queries if the model or cache is missing,
  unusable or not configured, an input cannot fit, inference fails, or
  embedding is incomplete at second 25 of the request. The retry
  below shares this limit. Never combine partial vector scores with BM25.
- Recheck all paths, raw hashes and skipped sources, including for an
  empty selection. On change, discard the result and retry once from
  discovery. Return no notes and incomplete coverage on further change.
  Use lines from the same bounded load that verified their hash.
- Count all scans and retries against one entry, byte and time budget.
  Stop work on cancellation. Exceeding a scan budget or the deadline
  returns `SEARCH_LIMIT_EXCEEDED`. An unavailable or failed FTS5 search
  returns `SEARCH_FAILED` without SQLite diagnostics.
- Run at most two ranked searches at once in each process. Others wait,
  and the wait counts against their deadlines. Reads, listings and literal
  searches do not wait for ranked searches.

Return `method`, `fallback`, `coverage` (`current` or `incomplete`),
`skipped`, `truncated` and `notes`. `method` is `hybrid` when both
rankings covered every query, with a null `fallback`. Otherwise it is
`bm25` and `fallback` is `semantic_unavailable`. Visibility, verification
and citations are the same for both methods.

Each note has a root-relative `path`, raw `content_sha256`, `metadata`
and `passages`. When space permits, include frontmatter fields `status`,
`tags`, `date`, `created` and `updated` as original `line` and `text`
pairs in `metadata`. These are context only. They never filter results or
resolve conflicts.

Each passage contains inclusive `start_line` and `end_line`, original
numbered `text` (one-based number, tab and text, separated by LF), and
`headings` with source `line` and `text` outside the excerpt.
Attribute introductions to their enclosing headings, excluding child
headings. Give omitted ranges as `omitted` entries
with `start_line` and `end_line`. Mark split blocks with `partial`.
Include `next_heading_line` and `next_heading` text when available.
Use null for absent navigation cues.

Fit short excerpts in rank order before expanding them within the JSON
limit, before the MCP text copy. Prefer complete sections. For long
sections start near a matching line. If a vector hit selected the section,
look for that line within its best piece, otherwise start at the first
line of the piece, and show the rest of the piece before other context.
Prefer a body line over a heading on a tie. Keep neighboring blocks
together where possible. Retain table labels with rows and cite disjoint
ranges separately. Merge overlapping ranges in a note. Include immediate
parent introductions of up to 1 KiB of UTF-8 line text with LF when space
permits and point to omitted introductions.
Keep a line pointer when the next heading text cannot fit. Preserve whole
lines. Set `truncated` if a count or byte limit drops distinct candidates
from the combined lists of up to ten hits per method and query. Omitted
context alone does not imply truncation.

#### Markdown sections

Ranked search and the embedding cache divide each note into sections at its
headings. The [line rules](#configuration-and-common-policy) of the read
tools apply.

- **Headings.** A heading is one to six `#` characters followed by a space, a
  tab or the end of the line. Ignore `#` lines inside frontmatter and fenced
  code. A fence is three or more backticks or tildes. Headings and fences may
  have up to three leading spaces. Other markup, including underlined
  headings, is ordinary text.
- **Sections.** A section starts at its heading and ends before the next
  heading at any level. Any nonblank text before the first heading forms a
  section of its own, the preamble. A note without headings is all preamble.
  A heading with child headings but no text of its own is not a section and
  appears only as an ancestor of its children. A heading without children is a
  section even if it has no text. Identify repeated headings by line.
- **Frontmatter.** Recognize it only at the start of a note, between a line of
  `---` and a line of `---` or `...`. It must contain at least one top-level
  field. Comments, blank lines and indented or list continuations of fields
  may also appear. With any other text in the block, treat the block as
  ordinary Markdown. Frontmatter is part of the preamble and stays searchable.
- **Title.** Use a single-line `title` field in the frontmatter. Otherwise use
  the first level-one heading, if there is one.

### knowledge_read

```text
knowledge_read(path: str, start_line: int = 1, end_line: int | null = null,
               expected_sha256: str | null = null)
```

When the HTTP entry point serves the [proposal tools](#write-proposals),
`knowledge_read` also takes `proposal: str | null = null`, the name of a
proposal branch. The tool then fetches the branch from the vault remote and
reads the note from its tip, with the same results, limits, and errors as a
read from the root and the path policy of proposals. Without `proposal`, it
reads from the root.

- Optionally pass `expected_sha256` as 64 lowercase hexadecimal digits.
  After path, size and encoding checks, compare it with the SHA-256 of
  the raw bytes used for this read, including on a proposal branch.
  A mismatch returns `STALE_CONTENT` before formatting any lines, even
  beyond EOF. Omit the hash or pass null for a fresh read.
- Line numbers are one-based and inclusive. `end_line=null` requests the
  default read range from `start_line`. Explicit ranges must fit the maximum
  read range.
- Negative/zero line numbers, reversed ranges, and oversized requested ranges
  are invalid. Clamp the actual end to EOF.
- Starting after EOF succeeds with empty `numbered_content` and null actual
  line bounds.
  Return `total_lines` so the caller can recover.
- Return whole lines in `numbered_content`. Each line is its line number in
  decimal without padding, a tab, the line text, and LF, for example
  `7\t- **CPU:** AMD Ryzen 5 2600X\n`. Blank lines are included. Every
  returned line ends with LF, including a last line that has no final newline
  in the file, so consecutive pages join by concatenation. Removing the number
  and tab from each line gives the note text. When no lines are returned,
  `numbered_content` is empty. The numbers let a caller cite a line without
  counting lines.
- The returned-content limit counts the UTF-8 bytes of the line text, without
  the number prefixes: after BOM removal and CRLF normalization, and including
  each line's LF. The prefixes do not change where a read stops. If the next
  line would exceed the limit, stop before it and provide continuation. If the
  first requested line alone exceeds the limit, return `LINE_TOO_LONG` rather
  than silently slicing it. With the 32 KiB limit, a line of 32,767 bytes plus
  its LF fits; a line of 32,768 bytes does not.
- `next_line` points to the next unread line whenever the file has more lines,
  even when the requested range was fully returned. It is null at EOF.
  `truncated` is true only when the byte limit prevented fulfilling the
  requested range; selecting a small range is not itself truncation. Clamp the
  requested end to EOF before deciding truncation.
- Include SHA-256 of the loaded raw bytes as `content_sha256`. This identifies
  the bytes used for this response, including uncommitted edits; it does not
  guarantee a filesystem snapshot.

Result fields: `path`, `numbered_content`, `start_line` and `end_line` (actual
bounds or null), `total_lines`, `next_line`, `truncated`, `content_sha256`.

Examples for a file of ten short lines, unless stated otherwise:

| Request | `start_line`, `end_line` | `next_line` | `truncated` |
|---|---|---|---|
| lines 1-5 | 1, 5 | 6 | false |
| lines 6-10, or `start_line=6` with the default range | 6, 10 | null | false |
| lines 8-20 | 8, 10 | null | false |
| `start_line=11` | null, null (`numbered_content` is empty) | null | false |
| lines 1-10, where the byte limit is reached after line 4 | 1, 4 | 5 | true |
| `start_line=5` in that file, where line 5 alone exceeds the limit | `LINE_TOO_LONG` error | | |

`total_lines` is 10 in each successful case.

### knowledge_list

```text
knowledge_list(path: str = "", offset: int = 0, limit: int = 100)
```

- Immediate children only, ordered case-sensitively by root-relative path in
  Unicode code-point order. Return root-relative paths and `kind` (`file` or
  `directory`). Apply visibility rules before pagination.
- `offset >= 0`; `limit` must be at least 1 and at most the directory-page
  maximum. Offset beyond the list gives an empty result. This is best-effort
  pagination of the live directory; edits between calls may shift entries.
- Result fields: `path`, `entries`, and `next_offset`, which is null on the
  last page.
- Enforce the immediate-entry scan limit; beyond that return
  `DIRECTORY_LIMIT_EXCEEDED`. Do not build an unbounded directory listing.
- Known limitation: if the listed directory is replaced by a symlink between
  the policy check and the scan, the listing can return an empty page instead
  of `ACCESS_DENIED`. Each entry is still checked from the root, so no names
  from outside the root are exposed.

### Write proposals

When its [configuration](http-contract.md#launch-configuration) sets
`vault_remote`, the vault remote's URL or path, the HTTP entry point serves
three proposal tools: `knowledge_propose_note` and `knowledge_propose_edit` save
proposals, and `knowledge_list_proposals` lists them. A proposal is a branch of
the vault remote, named `proposal/<topic>-<suffix>`, that holds unreviewed
changes to one or more notes. It takes effect only when the vault owner merges
it into `main`. The server never changes the local vault checkout: it creates
the commits in a bare repository of its own and pushes them to the vault remote.

- **New proposals.** A write without `proposal` needs `topic`, a short name
  for the change such as `sleep-notes-cleanup`: 1 to 40 lowercase letters
  and digits, in groups joined by single hyphens. The tool starts a branch
  from the commit that the local vault checkout has checked out (`HEAD`) and
  names it `proposal/<topic>-<suffix>`, where the suffix is 4 random
  lowercase hexadecimal digits. Uncommitted changes in the checkout are not
  part of that commit.
- **Revisions.** A write with `proposal`, the name of an existing proposal
  branch, fetches the branch from the vault remote and adds a commit on its
  tip. A missing branch returns `NOT_FOUND`. A request with both or neither
  of `topic` and `proposal`, or with a `proposal` that does not match the
  branch name pattern, returns `INVALID_ARGUMENT` before any Git command
  runs. Below, the *selected commit* is the checkout's `HEAD` for a new
  proposal and the fetched branch tip for a revision.
- **Summary.** Both write tools require `summary`, one line that explains
  the change to the reviewer: 1 to 200 Unicode code points, not only
  whitespace, and without control characters (category `Cc`) or the line
  and paragraph separators U+2028 and U+2029. Any other value returns
  `INVALID_ARGUMENT`. The commit message is `Unreviewed proposal: <summary>`.
- **Path policy.** Tool paths are relative to the root. When the root is a
  subtree of the checkout, commit paths also contain the subtree's path. A
  path argument follows the common policy for a file: the lexical rules,
  hidden components, and the `.md` suffix, with the same order of checks and
  the same error codes. In the selected commit, an entry on the path that is
  a symlink or anything other than a regular file or directory returns
  `ACCESS_DENIED`, and a file where a directory is needed returns
  `NOT_A_DIRECTORY`.
- **Text.** No text argument may contain NUL, CR, or U+FEFF; LF is the only
  line break, and a new note can never start with BOM bytes. Text beyond the
  [write-text limit](#limits) or containing these characters returns
  `INVALID_ARGUMENT`.
- **Size.** The bytes written, including a BOM, must fit the readable file
  size limit, so that every proposal stays within the limit of the read
  tools. A larger result returns `FILE_TOO_LARGE`.
- **Writes.** One lock serializes all proposal operations of the process, from
  loading to the push, so a check and the write that depends on it cannot
  interleave with another write. A push never overwrites a branch: a new branch
  is pushed only if no branch of that name exists, and a revision only if the
  branch tip is still the one that it started from. Otherwise the result is
  `ALREADY_EXISTS` for a new branch and `STALE_CONTENT` for a revision. Any
  other failure of Git or the vault remote, including the [Git
  limits](#limits), returns `GIT_FAILED`. A tool returns its result only
  after the push succeeds. If the connection fails during a push, the remote may
  still have accepted it. Follow the [recovery checks](#recover-after-an-uncertain-push)
  before retrying.
- **Results.** Both write tools return `proposal`, the branch name; `path`,
  the root-relative note path; and `content_sha256`, the SHA-256 of the
  bytes written. That is the hash `knowledge_read` reports for the note on
  that branch, so a following edit with the same `proposal` can pass it as
  `base_sha256` without reading again.
- **Annotations.** Both write tools are annotated as not read-only, not
  idempotent, and closed-world. `knowledge_propose_note` is non-destructive,
  because it only adds a note. `knowledge_propose_edit` is destructive,
  because it replaces text. `knowledge_list_proposals` has the read tools'
  annotations.
- **Descriptions.** When proposals are enabled, `knowledge_read` explains
  that `proposal` selects an unreviewed branch and omitting it reads the
  checkout. `knowledge_list_proposals` explains how to use a listed branch
  to inspect or revise a proposal.
- Both write descriptions explain that `topic` starts a new branch and
  `proposal` revises one. Changes take effect only after owner review and
  merge. Root `AGENTS.md` holds note conventions if present. Links use
  vault paths. Client permission rules stay outside the tool descriptions.
- `knowledge_propose_note` specifies an unused path. `knowledge_propose_edit`
  explains how to read the same version, pass `content_sha256` as
  `base_sha256` and replace exact text without line numbers. Include
  surrounding lines to make matches unique. Edits apply in order, all or
  nothing.
- Both write descriptions warn that a push may succeed despite
  `GIT_FAILED` or a lost reply. They direct callers to list proposals
  and read the note on the revised branch or on each branch
  matching the topic and path. [Rule out a duplicate](#recover-after-an-uncertain-push)
  before retrying.

#### knowledge_propose_note

```text
knowledge_propose_note(summary: str, path: str, content: str,
                       topic: str | null = null, proposal: str | null = null)
```

- `path` is the vault path that the new note should have, such as
  `Projects/Plan.md`. An entry at `path` in the selected commit returns
  `ALREADY_EXISTS`. Its parent directories need not exist, but those that
  exist must be directories.
- `content` is written as UTF-8 with LF line endings and no BOM. It may be
  empty.

Checks run in this order: arguments, the path policy except existence, the
selected commit, the entries on the path, the result size, and the push.

#### knowledge_propose_edit

```text
knowledge_propose_edit(summary: str, path: str, base_sha256: str,
                       edits: list[Edit],
                       topic: str | null = null, proposal: str | null = null)
Edit = {old: str, new: str}
```

- `path` names a note in the selected commit.
- `base_sha256` is 64 lowercase hexadecimal characters. It must equal the
  SHA-256 of the note's raw bytes in the selected commit, for example the
  `content_sha256` of an earlier read; otherwise the result is
  `STALE_CONTENT`. The tool loads the note with the size and encoding checks
  of a read, so an oversized or invalid note returns `FILE_TOO_LARGE` or
  `INVALID_ENCODING`.
- `edits` holds 1 to the [edit limit](#limits) of edits. Each `old`
  is non-empty; `new` may be empty, which deletes `old`.
- The edits apply in order to the note's decoded text, as the read tools see
  it: without a BOM and with CRLF normalized to LF. A note without a final
  newline has none in this text, although `knowledge_read` ends every
  returned line with LF; an edit can add one. Each `old` must occur
  exactly once, counting overlapping occurrences, in the text that the
  earlier edits produced. No occurrence returns `TEXT_NOT_FOUND`, and more
  than one returns `TEXT_NOT_UNIQUE`; both messages give the edit's position
  in `edits`, counted from 1. If any edit fails, nothing is written.
- The proposal keeps the note's encoding details and file mode. It starts
  with a BOM if the loaded bytes do. If the loaded bytes contain CRLF, every
  LF of the result is written as CRLF; otherwise LF stays. Bytes that contain
  both CRLF and an LF without a preceding CR return `MIXED_LINE_ENDINGS`,
  because either choice would change lines that the edits did not touch.

Checks run in this order: arguments, the path policy except existence, the
selected commit, the entries on the path and the load, `STALE_CONTENT`,
`MIXED_LINE_ENDINGS`, the edits, the result size, and the push.

#### knowledge_list_proposals

```text
knowledge_list_proposals()
```

The tool fetches `main` and all proposal branches from the vault remote and
returns `proposals`, ordered by branch name. Each entry has `proposal`, the
branch name, and `paths`, the notes that the branch changes, relative to the
root and sorted. These are the notes that differ between the branch tip and
its merge base with `main`. If the tip is an ancestor of `main`, the branch
remains listed with empty `paths` until deletion. A squash merge leaves
the tip outside that ancestry, so the original paths can still appear.
Exclude paths outside the root, entries hidden by the path policy
(including symlinks and non-Markdown files) and branches whose names do
not match the pattern. A listing that scans more branches and changed paths than the
[listing limit](#limits) returns `DIRECTORY_LIMIT_EXCEEDED`.

#### Recover after an uncertain push

After a write returns `GIT_FAILED` or loses its reply, list proposals
before retrying. A push may have reached the remote.

- For a revision, read the intended path on the known branch with
  `knowledge_read` and `proposal`. A revision can leave the listing
  unchanged.
- For a new proposal, look for branches matching the topic and path.
  Read each candidate explicitly. Repeating a write with `topic`
  generates a fresh suffix and can create a duplicate.

Compare the intended change with the branch text. If present, report
what you found and avoid repeating the write. If absent, check for
intervening changes and use the current note hash for an edit. If the
push may still be in flight, a known branch disappeared, or the evidence
is ambiguous, wait or ask the owner to check before retrying.

## Error and change behavior

Domain errors have `code` and a short safe `message`. A tool returns a domain
error as a result with `isError=true` and one text content item that holds
the JSON object `{"code": "NOT_FOUND", "message": "..."}`; the error result
has no structured content. Each code has one fixed message, with two
exceptions. The message of `INVALID_ARGUMENT` names each rejected argument and
the values that argument accepts, for example `max_results must be an integer
from 1 to 50.` The accepted values come from the request models, so the
message follows the limits. An unknown argument is not named; the message
lists the valid arguments instead. The messages of `TEXT_NOT_FOUND` and
`TEXT_NOT_UNIQUE` give the position of the failing edit. No message repeats a
value from the request. Codes: `INVALID_ARGUMENT`, `INVALID_PATH`,
`NOT_FOUND`, `ACCESS_DENIED`, `UNSUPPORTED_TYPE`, `NOT_A_FILE`,
`NOT_A_DIRECTORY`, `FILE_TOO_LARGE`, `INVALID_ENCODING`, `LINE_TOO_LONG`,
`SEARCH_LIMIT_EXCEEDED`, `DIRECTORY_LIMIT_EXCEEDED`, `SEARCH_FAILED`,
`ALREADY_EXISTS`, `GIT_FAILED`, `STALE_CONTENT`, `TEXT_NOT_FOUND`,
`TEXT_NOT_UNIQUE`, `MIXED_LINE_ENDINGS`, `INTERNAL_ERROR`. The [write
tools](#write-proposals) define the codes that only they return.

Check path policy before reporting existence so hidden/disallowed paths do not
become existence probes. Apply these mappings consistently:

- Malformed paths return `INVALID_PATH`.
- Hidden components and symlinks return `ACCESS_DENIED`.
- When an operation requires a file, a final path component without a
  case-insensitive `.md` suffix returns `UNSUPPORTED_TYPE`, checked before
  existence. A request that accepts either a file or directory, such as search,
  accepts visible directories regardless of suffix and returns
  `UNSUPPORTED_TYPE` for an identified non-Markdown regular file.
- Special files such as FIFOs and devices return `ACCESS_DENIED`.
- Missing eligible targets return `NOT_FOUND`, including when a file
  disappears before opening.
- A regular file supplied where a directory is required returns
  `NOT_A_DIRECTORY`, including a non-Markdown file; a directory supplied where
  a file is required returns `NOT_A_FILE`.
- Permission failures return `ACCESS_DENIED`.
- Explicit oversized read/search targets return `FILE_TOO_LARGE`.
- Explicit invalid UTF-8 or NUL-containing read/search targets return
  `INVALID_ENCODING`.

Failure to configure the root or locate ripgrep is a startup error with a
nonzero exit status, not a live half-working server. Startup looks for the
`rg` executable on the server process's `PATH`.

An unexpected exception in any tool becomes a generic `INTERNAL_ERROR`, never
raw exception text, and its log entry follows the content restrictions above.
Cancellation still propagates to active work.

Each operation on the root reads the local vault checkout on a best-effort
basis.
Concurrent edits may affect a read, and search locations can become stale
before a subsequent call. Read derives its content, line count, and hash
from the bounded bytes it loads. The checkout can still change after
verification. Reads can check `expected_sha256` and edit proposals require
`base_sha256`. Only the [embedding cache](#local-embeddings) may retain
derived retrieval data between requests. Repeat the search or read if a
note changes.

## Required behavioral examples

Fixtures must exercise ordinary notes, empty files, CRLF/BOM, Unicode content
and filenames, spaces/leading dashes in names, duplicate line matches, lines
that match several queries, ignored Markdown, hidden files, traversal,
symlinks inside/outside the root, root-prefix collisions, wrong types, invalid
UTF-8/NULs, oversized files/lines, output truncation, and missing files.

Tests use a temporary synthetic vault and an outside sentinel file, and check
that no tool reveals hidden or symlinked content. Cover subprocess arguments,
exit codes, timeout cleanup, and bounded output as well as ordinary search
success.

Proposal tests use temporary local Git repositories with invented notes and need
no network. They cover a new note, an edit, a revision, refused pushes, a
missing branch, a failed push, an invalid summary, a subtree root, listing,
reads from a branch, the path policy for branch contents, text, edit, and result
limits, exact replacements, and BOM and CRLF preservation. They check that the
local vault checkout does not change.
