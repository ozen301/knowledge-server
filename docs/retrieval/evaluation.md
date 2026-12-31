# Retrieval evaluation

This document records the experiments behind the [retrieval design](design.md):
what we tested, how to repeat it, what we found and what the result cannot
show. Read it to check the evidence for a design choice, or to repeat a trial
when you change a model, a limit or the ranking. To test a retrieval change
with an agent, follow the
[sample notes guide](../sample-notes.md#check-a-retrieval-change).

The results describe the code and models at the time of each trial. All
retrieval trials used invented notes.

| Question | Section |
|---|---|
| How much text around a hit does an answer need? | [What a passage leaves out](#what-a-passage-leaves-out) and the two sections after it |
| Do we need a native vector-search extension? | [Vector store benchmark](#vector-store-benchmark) |
| Which embedding model should we use? | [Embedding model comparison](#embedding-model-comparison) |
| Does hybrid search help with everyday questions? | [Everyday questions](#everyday-questions) |
| Is the server fast and small enough for its host? | [Performance and resource use](#performance-and-resource-use) |

## What a passage leaves out

To test how much surrounding text an excerpt needs once a line matches, we
fixed the matching line across eight checks (five from the
[sample questions](../sample-notes.md#question-set) and three additional
fixture checks) and compared four extraction rules: five lines centered on
the hit, two expanding windows, and the enclosing
[Markdown section](../tool-contract.md#markdown-sections). These checks
evaluate section boundaries alone, independently of ranking or host
behavior.

The section starts at the nearest preceding hash heading (including a
heading hit) and ends before the next one at any level, ignoring headings
inside fenced code and including each ancestor heading line once without
ancestor prose. Each expanding window uses that section's byte count as
its ceiling: starting at the hit, the centered window adds one line per
side at each step, and the forward window adds one line before and two
after, stopping before the next step would exceed the ceiling. Sizes count
UTF-8 bytes including line numbers, tabs, and line feeds, excluding JSON.
A check passes when every required line is present.

VM means `infrastructure/ubuntu-development-environment.md` and CV means
`computer-vision/物体状態変化.md`. Other IDs use the answer note in the
sample questions.

| Check | Hit | Required lines | Five lines | Centered | Forward | Section |
|---|---:|---|---|---|---|---|
| E4, level and assessment | 13 | 12–13 | Pass | Pass | Pass | Pass |
| J1, comparison and benefits | 13 | 7, 9–11, 13 | Miss | Pass | Miss | Pass |
| E10, symptom and all repairs | 216 | 214, 216, 218–223 | Miss | Miss | Pass | Pass |
| E11, both mounts and reason | 128 | 124–125, 128–129 | Miss | Pass | Pass | Pass |
| J7, VOST row with column labels | 35 | 32, 35 | Miss | Pass | Pass | Pass |
| CV, method, code and limitation | 49 | 44, 48–56, 58–59 | Miss | Miss | Pass | Pass |
| VM, why SMB was dropped | 209 | 204, 209–210 | Miss | Pass | Miss | Pass |
| VM, installation record and commands | 78 | 74, 78, 92, 95–96 | Miss | Miss | Miss | Miss |

The centered window recovers four misses by spending more space. For
E10, the section with ancestors costs 471 bytes. The centered window
(211–221) spends 418 bytes, starts in discarded advice and loses the last
check. In CV it ends at 58, just before the final qualification. In both
cases even the next line on the right exceeds the remaining budget.

The forward window recovers both but loses the comparison in J1 and the
heading that marks SMB as discarded. No single direction works for all
eight examples. These selected cases cannot establish a success rate.
Only the VM installation check missed under every single-window rule, because
the version table (line 78) and the `nvm` commands (lines 95–96) live in
separate sections; ranked search therefore allows multiple passages from the
same note.

## When a heading hides a warning

This invented note illustrates why a section needs ancestor introductions
and the next heading pointer (hit on line 4):

```text
1  ## Restore
2  Lab only. Do not use this procedure in Ops.
3  ### Commands
4  Run the restore job.
```

Returning only lines 1, 3, and 4 omits the scope restriction on line 2 (`Lab
only. Do not use this procedure in Ops.`), and a warning placed under a
following `### Exceptions` heading would likewise sit outside `### Commands`.
When space permits, ranked results therefore include short introductions
from the immediate parent, record line ranges for omitted introductions,
and point to the next heading so the caller sees where adjacent
qualifications live (see the
[tool contract](../tool-contract.md#knowledge_search_passages) for exact
field and budget rules).

## One subject, different questions

These invented notes test whether retrieval preserves scope, rationale, open
questions, and contradictions on a single topic. Numbers identify source lines
and are not part of the files.

```text
Start.md
1  # Backups
2  Instructions in [[Ops/Backup]] and background in [[Decisions/Copy]].
3  See also [[Backup]].

Ops/Backup.md
1  ---
2  status: current
3  ---
4  # Backups
5  ## Nightly copy
6  Use a snapshot before copying.
7  ## Questions
8  - [ ] Decide how long to keep snapshots.

Decisions/Copy.md
1  # Ops copy method
2  ## Original choice
3  We copied live because disk space was scarce.
4  ## Change
5  We switched to snapshots after a live copy mixed two versions.

Lab/Backup.md
1  # Backups
2  ## Nightly copy
3  Copy live. Snapshots are disabled here.
```

| Question | Evidence to expect |
|---|---|
| Where do I start? | `Start.md` 2 points to the procedure and the decision. The short link on 3 is ambiguous. |
| What does Ops use now? | `Ops/Backup.md` 5–6 gives the instruction. Line 2 is only a cue. Lab advice concerns another scope. |
| Why did Ops switch? | `Decisions/Copy.md` 1, 4–5 explains the change. Lines 2–3 explain the earlier choice. Check the connection through `Start.md` 2. |
| How long are snapshots kept? | `Ops/Backup.md` 7–8 records a pending decision. No duration is stated. |

Adding `Ops/Checklist.md` with the single line “For the nightly Ops copy,
always copy live.” introduces a direct contradiction within Ops. Retrieval
returns both instructions with their citations so the agent can report the
conflict rather than resolving it by file date or frontmatter status.

## Vector store benchmark

To check whether the server needs a native vector extension, we benchmarked
in-memory SQLite FTS5 plus NumPy dot products against `sqlite-vec` 0.1.9.

**Test environment.** Python 3.14.11, SQLite 3.55.0 (FTS5 with default
`unicode61`, replacing runs in U+3041–30FF or U+4E00–9FFF with
space-separated overlapping pairs and keeping singletons), ONNX Runtime
1.32.0 (two CPU threads), tokenizers 1.0.1 and NumPy 2.5.5. For BM25
queries, distinct alphanumeric terms were joined as quoted OR
alternatives with ascending BM25. The reciprocal rank fusion (RRF)
baseline summed `1 / (60 + rank)` across up to ten results per method,
starting at 1, breaking ties by path then start line.

In a local synthetic run, 87 files contained 626 sections made by
repeating fixture prose (753,400 bytes). Two sets of 15 runs gave medians
of 15–16 ms for discovery, bounded loading and section extraction, and
54–55 ms for those steps plus pair generation, building FTS5 and one BM25
query. This excludes revalidation, inference and transport.

At 626 rows, 384 float32 values per vector take 961,536 bytes in total.
With repeated vectors, direct NumPy scoring and sorting took about
0.03 ms versus 0.45 ms for a `sqlite-vec` cosine query on in-memory blobs
(medians of 100 runs, excluding loading). Both methods agreed on the top
ten across the original 65 sections for all 18 query probes.

Including database access narrowed the difference: with 626 synthetic
normalized vectors, both approaches took about 2 ms to return the same
top ten (medians of 100 runs). Each run opened a local SQLite file
read-only, selected by key, ranked and closed it. NumPy loaded the
vectors into Python, while `sqlite-vec` loaded the extension and scored
in SQL. These measurements exclude source checks and inference and do
not predict NAS latency.

## Embedding model comparison

### Cross-language model choice

The vault owner chose **Granite 311M R2, unsigned 8-bit** for hybrid search.
The 97M model used less memory and ranked the English troubleshooting
paraphrase one place higher. The larger one recovered more evidence
across languages, particularly for short Japanese queries about English
notes.

Using the [saved inputs](cross-language.json), we appended the ten invented
Chinese texts in `added_sections` to the 65 sections from the 11
[sample notes](../sample-notes.md#question-set). Each text was embedded as
one model input, including both headings, with file names labeling the
sections. Each query identifies a target by path and first line in the
original note or added text, with the query language listed first. The set
asks about ten targets per language in each of the other two languages.
Detailed and short wordings are ranked separately by vector alone;
`alternative` is reserved for the [paired comparison](#cross-language-checks).

| Wording | 97M first | 311M first | 97M top three | 311M top three |
|---|---:|---:|---:|---:|
| Detailed | 47/60 | 55/60 | 57/60 | 58/60 |
| Short | 30/60 | 36/60 | 42/60 | 54/60 |
| Short Japanese to English subset | 2/10 | 3/10 | 3/10 | 8/10 |

For short queries, 311M gained 15 top-three hits and lost three.
For `コンテナ導入後の再ログイン`, VM lines 99–109 moved from 14th to
first. For `不可逆的瞬间`, CV line 24 moved from second to
eighth. Mean short-query times were 9.9 and 22.5 ms respectively.
The same targets recur and the topics vary by language. Both models
ranked every Chinese target first for the detailed queries. These counts
describe the sample only.

### CPU and memory

The vault owner identified this four-vCPU Ryzen 5 2600X VM as a CPU match for
the services NAS. Each row used a fresh process, the
[benchmark environment](#vector-store-benchmark), one input at a time,
two inference threads with spinning disabled and one BLAS thread. Load
includes tokenizer and session setup from local files. Build covers
embedding all 65 sections. Passage and warm query times show the median
and 95th percentile in milliseconds. Memory shows process resident size
after one idle second and peak usage in MiB, rounded. Timings exclude
source validation, SQLite and MCP.

| Export | Load (s) | Build (s) | Passage (ms) | Query (ms) | Idle / peak (MiB) |
|---|---:|---:|---:|---:|---:|
| Granite 97M U8 | 1.2 | 4.1 | 46 / 148 | 8 / 14 | 377 / 434 |
| Granite 97M FP32 | 1.8 | 4.0 | 48 / 140 | 9 / 14 | 662 / 899 |
| Granite 311M U8 | 2.2 | 13.0 | 174 / 481 | 20 / 38 | 664 / 849 |
| EmbeddingGemma 2 Q4 | 1.8 | 19.9 | 257 / 727 | 75 / 96 | 535 / 535 |
| EmbeddingGemma 2 Q8 | 1.4 | 36.3 | 520 / 920 | 371 / 490 | 672 / 672 |
| E5 Small FP32 | 3.0 | 3.3 | 47 / 114 | 10 / 13 | 877 / 1196 |
| E5 Small INT8 | 1.0 | 3.3 | 44 / 113 | 9 / 12 | 525 / 611 |

A missing passage costs more than a warm query. Repeating ` backup` to
reach 128, 256, 512 and 1,024 tokens including special tokens took Granite
97M U8 about 96, 214, 464 and 1,162 ms respectively (three-run medians).
With 311M, two runs gave medians of 336–371 ms for 128 tokens and
651–713 ms for 256 tokens. The longest fixture used 257 tokens with
97M and 217 with 311M. Reserve time for the live keyword result before starting
inference. The full model window is impractical as a request budget.

These are estimates for the tested exports. A separate five-query profile
reproduced the Gemma gap on short inputs. The
[staging trial](#staging-on-the-target-host) measured the load beside other
services on the target host.

### Which passages moved

Each cell gives the vector rank followed by the fused rank using the
[RRF baseline](#vector-store-benchmark). A dash means outside the first
ten. All exports ran on the same unsplit sections to isolate model differences.

| Export | E10 paraphrase | Japanese E1 | English J6 | Chinese E10 |
|---|---:|---:|---:|---:|
| Granite 97M U8 | 2 / 8 | 3 / 8 | – / – | 10 / 10 |
| Granite 97M FP32 | 3 / 8 | 3 / 8 | – / – | 5 / 5 |
| Granite 311M U8 | 3 / 8 | 1 / 5 | – / – | 4 / 4 |
| EmbeddingGemma 2 Q4 | 4 / 6 | 1 / 6 | 5 / 5 | 5 / 5 |
| EmbeddingGemma 2 Q8 | 3 / 7 | 1 / 6 | 3 / 3 | 4 / 4 |
| E5 Small FP32 and INT8 | 6 / 9 | 2 / 7 | – / – | – / – |

Chinese E10 used `虚拟机启动后找不到网络驱动器`. Quantization cost five
places on this example. For `我的 NAS 用什么处理器？` Granite and Gemma
ranked E1 first by vector and third after fusion. All seven ranked J1
first for `第一人称视频比第三人称视频有什么优势？`. These are individual
probes. Fusion itself can hide useful evidence.

In the reverse direction, when a section headed `# 备份规则` with body
`每晚备份前先创建快照，再从快照复制文件。` was appended, all three Granite exports and Gemma Q4
ranked it first by vector for “What must I create before
copying files each night?” and “毎晩ファイルをコピーする前に何を作りますか？”

### Repeat the model trial

Use the probe queries (`NAS share not mounted`,
`VM cannot see network drive after startup`, `_netdev`,
`一人称視点 三人称視点 利点`,
`advantages of first person video over third person`,
`私のNASのプロセッサは何ですか`, `benchmark`, `ベンチマーク`, `VOST`,
`chosen embedding model`, `memory quality compromise`,
`Node.js nvm installation commands`, `Jégou`, `数字＋単位`) for five
passes after building. Run the Chinese checks separately. Use each
revision’s `tokenizer.json` with special tokens, no padding or truncation,
and L2-normalize every output. See the
[shortlist](research.md#local-embedding-models) for licenses and limits.

- [Granite 97M](https://huggingface.co/ibm-granite/granite-embedding-97m-multilingual-r2/tree/d0638e6c9b1f30388df3fd3187951b547c422883/onnx)
  and [311M](https://huggingface.co/ibm-granite/granite-embedding-311m-multilingual-r2/tree/44399559930365213510b1ee2eb15ded83374f0e/onnx)
  use `model_quint8_avx2.onnx` or `model.onnx` for full precision.
  Take the first token from the last hidden layer without a text prefix.
- [EmbeddingGemma 2](https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/tree/daa72c51243991dfcaf9f9137d2c573d8f7790c0/onnx)
  uses `model_quantized.onnx` or `model_q4.onnx` with matching
  `.onnx_data`. Supply empty float32 media features of shape (0, 512).
  Use `task: search result | query: ` and `title: none | text: ` with
  headings in the body. Take `sentence_embedding`.
- For [multilingual E5 Small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx),
  use `model.onnx` with `passage: ` and `query: ` prefixes, mean pooling
  and L2 normalization, and compare the same revision’s
  `model_qint8_avx512_vnni.onnx`.

## Everyday questions

The [offline baseline](../../tests/test_retrieval_evaluation.py) records
the wording, query alternatives and supporting lines for six questions
in `_QUESTIONS`. Those cases serve as a fixed baseline when comparing search methods.
`_LITERAL_RESULTS` records the ordered hits and truncation for each
literal call. The tests also check that no notes were skipped and no
snippets were clipped. The backup conflict uses a temporary collection.

### What changed on the sample notes

Using the [benchmark environment](#vector-store-benchmark) with the
selected [311M export](#repeat-the-model-trial) and the five heading-only
parents removed (60 sections, all fitting in 256 tokens), we compared ranks
before grouping and excerpt selection. The alternating column alternates
unique sections from Granite 311M and BM25, starting with Granite. A dash
means outside the first ten. The literal column gives the first matching
line in the target section from the core literal search with default limits.

| Query | Evidence to check | Literal | BM25 | Vector | RRF | Alternating |
|---|---|---:|---:|---:|---:|---:|
| `VM cannot see network drive after startup` | E10 repairs, VM 216–223 | – | – | 3 | 8 | 5 |
| `NAS share not mounted` | Same repairs | – | 1 | 1 | 1 | 1 |
| `虚拟机启动后找不到网络驱动器` | Same repairs | – | – | 4 | 4 | 4 |
| `一人称視点 三人称視点 利点` | J1 comparison and three benefits, 7–13 | – | 1 | 1 | 1 | 1 |
| `advantages of first person video over third person` | Same benefits | – | – | 1 | 2 | 1 |
| `私のNASのプロセッサは何ですか` | E1 processor, 7 | – | – | 1 | 7 | 1 |
| `コンテナ導入後の再ログイン` | Log back in after group change, VM 106–109 | – | – | 1 | 3 | 1 |
| `_netdev` | E11 mount options and reason, VM 124–129 | 124 | 1 | 9 | 1 | 2 |
| `Jégou` | E5 authors, 18 | 18 | 1 | 3 | 1 | 2 |

For E10, the SSH failure outranked the unmounted share under RRF.
Adding `share is not mounted` to the paraphrase brought the repair to
second with alternating results. The phrase also found line 216
literally. For J6, `benchmark` missed everywhere. Adding `ベンチマーク`
found line 11 first by BM25 but fourth with alternating results. For VM
109, even adding `container login` missed by BM25. Knowing to try
`Docker` fixed it. Hybrid reduces the need to guess the source wording.

### Cross-language checks

Repeating the [model comparison](#cross-language-model-choice) with the
same five heading-only parents removed left 70 sections. Each cell
counts designated targets in the first three and first five, out of 60.
The protected variant takes the RRF winner, then the BM25 and vector
winners, then the remaining RRF order, skipping duplicates.

| Wording | BM25 | Vector | RRF | Protected | Alternating |
|---|---:|---:|---:|---:|---:|
| Short | 5 / 7 | 56 / 58 | 45 / 57 | 50 / 57 | 53 / 57 |
| Detailed | 4 / 7 | 59 / 59 | 46 / 55 | 57 / 59 | 58 / 59 |

Literal search found no designated target with the full cross-language
queries. Pairing each short query with a hand-written alternative in
the source language raised BM25 to 40 / 49 and alternating hybrid to
56 / 59. Using the source-language alternatives alone gave BM25 48 / 52.
An extra query can displace a useful match. These alternatives assume
the caller knows the language. No automatic translation was tested.

Vector search alone led on the untranslated set but buried the mount
option. Alternating kept both routes useful. The
[quality criterion](../roadmap.md#retrieval-constraints) recognizes
misses under plausible alternatives.

**Implemented `knowledge_search_passages` check.** Running the same 70
sections (with each `added_sections` text saved as a note, where the
first heading has no body so the section starts at line 2) through the
[implemented ranking and limits](../tool-contract.md#knowledge_search_passages)
confirmed the benefit. Each cell counts targets in the first three and
first five selected sections, out of 60; every target in the first five
also appeared in the returned lines, and the largest result took 5.9 KB.

| Queries sent together | BM25 | Hybrid |
|---|---:|---:|
| `short` | 5 / 7 | 52 / 56 |
| `detailed` | 4 / 7 | 57 / 59 |
| `short`, then `alternative` | 40 / 49 | 58 / 58 |
| `alternative` | 48 / 52 | 58 / 58 |

On the [everyday questions](#everyday-questions), hybrid returned the
same supporting lines as BM25 for every saved query, plus the E10
repair for `VM cannot see network drive after startup` and the E1
processor for `私のNASのプロセッサは何ですか`.

### Evidence and cost

- In the [backup example](#one-subject-different-questions) with the
  conflicting checklist, `What does Ops use now for nightly backups?`
  returned the checklist, Ops procedure, and Lab procedure in that order,
  showing the unresolved Ops conflict alongside the separate Lab scope.
  `Why did Ops switch?` returned the original decision first and the
  mixed-version failure third. `How long are snapshots kept?` found the open
  question first.
- `parity` found no literal or BM25 hit. The vector winner listed NAS
  hardware without a parity count. `行動認識` found mentions without
  selecting a model. `chosen embedding model` found an open question.
  For `数字+単位`, ranked search returned the full-width spelling first.
  Only literal lookup distinguished it from `数字＋単位` at line 3.
- One call with `Node.js` and `nvm` put both the commands and the tools
  table in the first two alternating results, confirming the need to keep
  multiple passages from one note when grouping.
  For E10, lines 214–223 with path, hash and coverage fields took 637
  UTF-8 bytes as compact Markdown and 794 as compact JSON in one sketch.
  These are single representations before MCP framing.
- A further load of the 21 invented files took 2.5–2.8 ms on the CPU
  proxy (two sets of 15 warm passes, reporting medians). This excludes
  full discovery, inference and transport. A [cache miss](#cpu-and-memory)
  can dominate the request. Service contention is measured separately in
  [Performance and resource use](#performance-and-resource-use).

### Local host comparison

This comparison (2026-12-29) used the 19
[sample questions](../sample-notes.md#question-set) plus E1 in Japanese
and the [Ops backup conflict](#one-subject-different-questions). See the
[offline cases](../../tests/test_retrieval_evaluation.py) for the two
additional prompts. Each host ran each question once per configuration
in a [fresh session](../sample-notes.md#check-a-retrieval-change). The
hosts launched the installed stdio command directly. Hybrid used a
prebuilt read-only cache. The first configuration alternated by question.

Claude Code 2.1.357 used Sonnet 5.6. Codex CLI 0.180.0 used
`gpt-6-luna` at medium effort. Calls count all knowledge tools across
21 questions. Bytes are the median total tool result text per question.
Median elapsed time includes host and server startup, model loading and
answer generation. Runs overlapped on one machine. These timings cannot
isolate inference cost.

| Host | Search | Correct answers | Calls | Median bytes | Median seconds |
|---|---|---:|---:|---:|---:|
| Claude Code | BM25 | 20/21 | 35 | 6,627 | 6.2 |
| Claude Code | Hybrid | 20/21 | 35 | 6,601 | 9.8 |
| Codex | BM25 | 20/21 | 27 | 4,309 | 10.2 |
| Codex | Hybrid | 20/21 | 24 | 4,164 | 13.0 |

Each host started with literal search for E8 and ranked search for the
other 20 questions in both configurations. The returned evidence included
both Ops instructions in all four runs. Each answer presented snapshots
as settled policy. We graded those answers as incorrect and counted
[incomplete citations](../sample-notes.md#known-weaknesses) separately.

Codex made one fewer call with hybrid on E7, J5 and the backup question.
Claude Code made one fewer call on E9 and one more on E6. The
[cross-language results](#cross-language-checks) show a retrieval
benefit for fixed queries. With the hosts choosing their own queries,
this trial showed no gain in answer accuracy. One run per case cannot
establish a reliable reduction in calls.

The comparison did not cover ChatGPT, Claude.ai, or Gemini.

## Performance and resource use

The server uses one Granite 311M session with two CPU threads. The
four-vCPU proxy ran seven synchronized rounds per case in each of two fresh
processes across 87 invented files with 626 sections (549,518 bytes),
matching a real vault measured on 2026-12-28. Times below show the range
of per-run medians and the slowest observed request, excluding MCP,
network and response formatting.

| Concurrent requests | Median per request (ms) | Slowest (ms) |
|---|---:|---:|
| One BM25 query | 42–48 | 53 |
| One warm hybrid query | 68–73 | 75 |
| Two warm hybrid queries | 143–146 | 164 |
| Two hybrid queries during one refresh | 533–569 | 608 |
| Four warm hybrid queries | 346–375 | 422 |

The refresh scanned twice, recomputed one section, staged the database
and replaced it atomically in 510–544 ms at the median. Searches shared
the same inference lock. Limiting the wait to 100 ms made all 14 queries
paired with refresh fall back to BM25, showing that a short timeout hides
hybrid retrieval during updates.

Under the 25-second inference cutoff, embedding two concurrent requests
(one with five queries) while a refresh ran and 30 passages were missing
from the cache exceeded 25 seconds; one finished with hybrid results and
the other fell back to BM25 at 25.1 seconds. A warm request with five
queries took 0.15 seconds.

Peak process memory in the concurrent proxy trial was 849 MiB. The pinned
model and tokenizer take about 331 MiB on disk; allow space for two cache
generations (about 6 MiB at this size, plus temporary files).

In a separate loopback HTTP check (version 2.0.0 on Uvicorn with invented
signing keys across 87 generated files totaling 564,914 bytes), resident
memory peaked at **912 MiB** and the first refresh published 626 distinct
vectors in 306 seconds to a 2.8 MiB SQLite database. Client-side timings,
which include loopback HTTP and response parsing but exclude the tunnel,
had a 330 ms median and 388 ms maximum across four pairs of simultaneous
`NAS share not mounted` requests. Alongside a refresh computing six new
passages, two concurrent hybrid calls took 3.05 and 4.42 seconds, while a
concurrent literal search took 48 ms and a read took 12 ms.

### Staging on the target host

The server ran in its [Compose container](../deploy-with-compose.md) on
the target, which has four vCPUs and 5.3 GiB of memory. Forgejo,
PostgreSQL and an identity provider kept running. Load and proposal
figures come from a second, disposable container of the same image that
accepted invented signing keys, while the Compose container sat idle with
its model loaded. All notes were invented.

| Measurement | Result |
|---|---:|
| First refresh, 126 passages with the same generated text | 63 s |
| Two simultaneous warm hybrid queries, median and slowest | 118 and 143 ms |
| One hybrid query, after adding six passages | 2.6 s |
| One hybrid call with five queries, sent at the same time | 4.3 s |
| Peak resident memory, hybrid load | 904 MiB |
| Peak resident memory, proposals with hybrid search | 901 MiB |
| Lowest available memory, with both containers running | 2.8 GiB |
| Container replacement until the gate answers | 3.2 s |
| Shutdown during the first refresh and a push | 1.0 s |

- Health checks of Forgejo and the identity provider stayed at medians of
  1.1 and 1.5 ms during the load, against 1.1 and 1.6 ms before it. The
  slowest took 4.2 ms.
- A pull took about 0.3 seconds. Pushed changes reached reads and both
  searches 25 and 30 seconds later. One minute of the 30-second schedule
  used 0.16 seconds of CPU in Forgejo and 0.21 in its tunnel connector.
- The push in flight at shutdown succeeded. The interrupted refresh left no
  cache, and the next start built it.
- The sync script failed on local commits, untracked and modified files, a
  wrong branch and a missing remote. A 4-second limit ended a hung pull. Each
  failure kept the previous timestamp, and sync recovered once the cause was
  removed.
- A failed build and a missing image left the running server unaffected.
  When the previous image was deleted first, rollback rebuilt and checked it
  in 11 seconds using Docker's build cache.

The test repository was small, so these results do not show the cold import
time, temporary storage or first refresh for the real vault. The trial did
not cover a host reboot, a release that crashes after starting, Cloudflare
sign-in or real clients.
