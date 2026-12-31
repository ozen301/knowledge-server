# Agent interfaces and retrieval options

These comparisons informed the [tool choices](design.md#choosing-a-tool),
[storage design](design.md#retrieval-architecture) and
[model trial](evaluation.md#embedding-model-comparison).

## Alternatives and result budgets

[Perplexity search](https://github.com/perplexityai/modelcontextprotocol#perplexity_search)
accepts up to five alternatives. Its [API](https://docs.perplexity.ai/api-reference/search-post)
bounds text per page. A single list is easy to scan but a broad query can
crowd out a precise match.

[Octen](https://github.com/Octen-Team/octen-mcp) offers several search
tools. Broad search generates subqueries and groups results by them.
Groups expose gaps but can repeat a source. Its [search API](https://docs.octen.ai/api-reference/search)
also illustrates returning separate excerpts from one page.

V2 leaves query choice to the agent and [interleaves results](design.md#one-ranked-request)
before grouping by note. Disjoint excerpts retain their own source lines.

## Smaller choices from other tools

| Question | Example | What to try and what it costs |
|---|---|---|
| How much of each source? | [Exa](https://tpc-search.exa.ai/getting-short-excerpts-from-exa-within-a-token-budget) targets a highlight length per URL with `maxCharacters`. [Tavily](https://docs.tavily.com/documentation/api-reference/endpoint/search) separates `search_depth` from `chunks_per_source` and can join adjacent excerpts. | Try a short numbered passage per section under a hard total byte limit. Count repeated headings too. A per-note cap improves variety but could hide the second half of an answer. |
| How does an agent continue? | [Brave](https://api-dashboard.search.brave.com/documentation/services/web-search) supports freshness filters, a page offset and `more_results_available`. [SerpApi](https://serpapi.com/pagination) supplies the next request when available. | Prefer an explicit next step over guessing offsets. Start with folder narrowing and existing read continuation. Test whether agents need another ranked page. Results can move after a sync. A note's edit date alone cannot establish current guidance. |
| Does the caller know the source? | [Context7](https://github.com/upstash/context7) resolves a library ID before querying unless supplied. [QMD](https://github.com/tobi/qmd) accepts paths or document IDs, supports line ranges and offers `multi_get` with per-file limits. | A known path already saves a lookup. Try path, range and version together. Compare two explicit ranges in one call with two reads. A batch needs a total bound and a way to report individual failures. |
| How do coding agents explore? | [Codex guidance](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-5.3-codex) favors ripgrep for file and text search. [Claude Code](https://code.claude.com/docs/en/hooks) exposes Glob, Grep and Read with line offsets and limits for reading. | Keep browse, exact lookup and targeted reading recognizable. Say which collection each tool reaches. A familiar name may help discovery but cannot force an agent to leave its local shell. |

## What reaches the agent

- **Discovery.** The [MCP tools specification](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)
  defines `tools/list`, input and output schemas and optional annotations.
  Hints cannot enforce access. With Python MCP 2.4.1, the three read tool
  definitions totaled 7,056 bytes as compact UTF-8 JSON, using aliases and
  omitting nulls and the list envelope. In Codex the six connected tool
  descriptions included repeated plugin guidance and typed signatures.
  Definitions can be loaded on demand. Neither observation measures the
  tokens a model pays on every turn. Shorten repeated guidance only after
  checking [what clients retain](../design-decisions.md#decisions-to-preserve).
- **Invocation.** The [adapter](../../src/knowledge_server/adapter/server.py)
  passes raw arguments through SDK internals for strict validation.
  Sending an empty query array through the SDK returned a tool error
  naming `queries`, the count and length limits. Keep these recoverable
  errors distinct from protocol failures such as an unknown tool.
- **Results.** The [SDK client tests](../../tests/test_adapter.py) check
  matching JSON text and structured data on success, and text with
  `isError` on failure. MCP recommends serialized text alongside structured
  output for compatibility. Compare what a client actually displays before
  adding another rendering. Hosted Perplexity and Octen calls and end-to-end
  rendering across the target hosts, including a smaller model through
  Hermes, remain unverified.
- **Interaction.** Count calls through verification or a qualified stop.
  Saving one read is useful only if the agent can cite all the supporting
  lines. A skipped source, a result limit and a completed search with no
  hits each call for a different response.

## Where to keep retrieval data

The [prototype measurements](evaluation.md#retrieval-prototype) favor
building the keyword index on demand and keeping reusable vectors in
ordinary SQLite rows. The [design](design.md#retrieval-architecture)
describes freshness and recovery.

| Option | Installation and operation | Recovery and reason to reconsider |
|---|---|---|
| Python SQLite and direct scoring | Verify [FTS5](https://www.sqlite.org/fts5.html) on the target Python build. Use a private [in-memory database](https://www.sqlite.org/inmemorydb.html) for each request. The prototype uses NumPy from the ONNX environment for dot products. | Rebuild vectors from Markdown. Persist FTS only if scanning and building take too long on the NAS and missing sources can still be detected. |
| SQLite with sqlite-vec | The [Python wheel](https://alexgarcia.xyz/sqlite-vec/python.html) needs a SQLite build with extension loading. [Scalar distance functions](https://alexgarcia.xyz/sqlite-vec/features/knn.html) work on ordinary blobs. A separate `vec0` table is optional. | Rebuild locally. Loading native code adds packaging and upgrade checks. Consider it if scoring in SQL would remove measured transfer or filtering costs. |
| PostgreSQL with pgvector | [Install the extension and enable it in a database](https://github.com/pgvector/pgvector). Exact search is available. Built-in [text ranking](https://www.postgresql.org/docs/current/textsearch-controls.html#TEXTSEARCH-RANKING) offers frequency and cover density. Matching the FTS5 BM25 baseline would take additional work. | Even with an existing PostgreSQL installation, maintain a client, credentials, grants and extension upgrades. Recreate the database objects and reindex on loss. Reconsider if independent writers or concurrent clients outgrow local files. |

FTS5 assigns better matches lower BM25 values. Its [trigram tokenizer](https://www.sqlite.org/fts5.html#the_trigram_tokenizer)
cannot match a two-character full-text term. In SQLite 3.55.0 neither
trigram nor default `unicode61` found `利点` inside `利点について`.
Overlapping pairs help with substrings but can reward irrelevant shared
fragments. Adding every single character moved the J1 target from first
to second in the keyword results. Keep this preprocessing confined to
ranked search and revisit it with more Japanese and Chinese examples.

## Local embedding models

Compare text retrieval on the [same sections](evaluation.md#embedding-model-comparison).
A large context window lets the splitter keep more text together. It says
little about the time to embed a missing passage or how precisely a result
points to the answer.

| Multilingual model | License | Input tokens | CPU option |
|---|---|---:|---|
| [Multilingual E5 Small](https://huggingface.co/intfloat/multilingual-e5-small) | MIT | 512 | The prototype baseline. The published quantized file targets AVX512 VNNI. It ran on this AVX2 VM. |
| [EmbeddingGemma 2](https://huggingface.co/google/embeddinggemma-2) | Apache 2.0 | 8,192 | The community ONNX export lets us load just the text model. The trial compared Q8 and Q4 with all 768 dimensions. |
| Granite Embedding Multilingual R2 [97M](https://huggingface.co/ibm-granite/granite-embedding-97m-multilingual-r2) and [311M](https://huggingface.co/ibm-granite/granite-embedding-311m-multilingual-r2) | Apache 2.0 | 32,768 | IBM publishes unsigned 8-bit ONNX files for AVX2. English, Japanese and Chinese are among the 52 languages with additional training. |
| [Qwen3 Embedding 0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) | Apache 2.0 | 32K | [Q8 GGUF with llama.cpp](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) offers a separate CPU route. Defer the larger model and another runtime until a specific miss warrants testing them. |

For the trial, install ONNX Runtime, tokenizers and NumPy in an isolated
Python environment. Fetch the pinned tokenizer and graph files once,
including any external weights. Load local files directly without remote
code or a model service. Keep the previous files until a replacement
passes the same checks. On upgrade, check the [cache fingerprint](design.md#what-may-persist)
before reusing vectors.
