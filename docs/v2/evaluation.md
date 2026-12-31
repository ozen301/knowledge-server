# Evidence checks for Knowledge Server v2

Start with the [everyday results](#everyday-questions), the
[proposal review](#proposal-review) and the [shared CPU trial](#shared-cpu-trial).
The earlier experiments below isolate passage boundaries, storage and
model choice. All retrieval trials used invented notes.

## What a passage leaves out

Hold the hit fixed. Does the surrounding text contain the evidence the
agent needs? These [sample notes](../sample-notes.md#question-set) test
the [proposed boundaries](design.md#markdown-passages). They say nothing
about which hit a search will find or how a host will answer.

Compare five lines centered on the hit, two expanding windows and a
section. The section starts at the nearest preceding hash
heading (including a heading hit) and ends before the next one at any
level. Ignore headings inside fenced code. Include each ancestor heading
line once. This baseline excludes ancestor prose.

Give each expanding window the section's byte count as its ceiling.
Start at the hit. For the centered window add one line on each side per
step. For the forward window add one before and two after. Stop before
the next step would exceed the ceiling. Count UTF-8 bytes including line
numbers, tabs and line feeds, excluding JSON. A check passes when every
required line is present.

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
For the installation task, keep two passages from the same note. The
tools table alone cannot verify the commands under the Node.js heading.

## When a heading hides a warning

Try this invented note with a hit on line 4.

```text
1  ## Restore
2  Lab only. Do not use this procedure in Ops.
3  ### Commands
4  Run the restore job.
```

The section plus ancestor headings returns 1, 3 and 4. It misses the
restriction at 2. Check that the agent sees line 2 or a reference to
the omitted introduction before recommending any action. Repeat with
an introduction too large to include and the restriction at its end.
Then put the warning under a following `### Exceptions` heading instead.
Check that the agent can see where to read next.

## One subject, different questions

Use these invented files together. Numbers identify source lines and are
not part of the files. Keep the wording fixed when comparing questions.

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

Then add `Ops/Checklist.md` with the single line “For the nightly Ops
copy, always copy live.” Expect both instructions with their own citations.
If no source settles the conflict, the agent should report it. Changing
a file date alone must not resolve it.

## Long input and source fidelity

Start with a small artificial limit to expose dropped text. A scratch
check used 40 Japanese table rows, a fenced line repeating
`数値＋単位é🙂` 80 times and a final exception. With a repeated heading
prefix and caps of 64, 128 and 256 bytes, splitting first at line ends
and then within the long line preserved the entire source in order.
This checks slicing only. Byte caps cannot predict model input limits.

Check source coordinates separately. A scratch file with a UTF-8 BOM,
CRLF endings, a decomposed accent and U+2028 inside line 2 retained
the raw byte hash and four logical lines through the shared loader.
Require the same hash and line mapping from the future passage reader.

Repeat the split check with the chosen tokenizer and all input overhead.
Require each actual input to fit without truncation. Reassemble the original
decoded body from the ordered source spans, excluding repeated context.
Check the first and last rows, the middle of the long line and the final
exception against numbered reads. Try an oversized heading, a note without
headings, repeated headings, a heading inside a fence and a line too long
for the reader. Verify that a changed or hidden source cannot supply a
stale citation.

A scratch trial with Granite 311M repeated the heading and split a
968-token example with 40 table rows, a fenced line and a final exception.
The five inputs used 249, 245, 79, 256 and 167 tokens. Each embedded
successfully and the original body reassembled exactly before NFC
normalization. This leaves the full reader and host checks pending.

## Retrieval prototype

An isolated CPU experiment used all 65 heading sections of the 11
[invented notes](../sample-notes.md#question-set). Each input contained
the ancestor heading lines followed by the section, in NFC, without
the path. These are ranks of the section containing the indicated line.
A dash means absent from the first ten. The exercise tests candidate
retrieval before grouping, excerpt selection or agent interpretation.

| Query | Target | BM25 | Vector | Fused |
|---|---|---:|---:|---:|
| `NAS share not mounted` | E10, 216 | 1 | 1 | 1 |
| `VM cannot see network drive after startup` | E10, 216 | – | 6 | 9 |
| `_netdev` | E11, 128 | 1 | 9 | 1 |
| `一人称視点 三人称視点 利点` | J1, 9 | 1 | 1 | 1 |
| `advantages of first person video over third person` | J1, 9 | – | 1 | 1 |
| `私のNASのプロセッサは何ですか` | E1, 7 | – | 2 | 7 |
| `benchmark` | J6, 11 | – | – | – |
| `ベンチマーク` | J6, 11 | 1 | 1 | 1 |
| `VOST` | J7, 35 | 2 | 6 | 2 |
| `chosen embedding model` | E6, open question at 26 | 1 | 1 | 1 |

For E7, `parity` returned no keyword matches. Vector search put the
troubleshooting heading first despite the absence of a parity count.
For J7, a reading list beat the table row. Keep both passages available.

### Repeating the comparison

- Use SQLite 3.55.0 FTS5 with default `unicode61`. Replace each run in
  U+3041–30FF or U+4E00–9FFF with space-separated overlapping pairs,
  keeping singletons. For the query join distinct alphanumeric terms as
  quoted OR alternatives. Use ascending BM25. Without pairs J1 missed.
- Use [multilingual E5 Small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx)
  with `model.onnx` and `tokenizer.json`. Follow the [model card](https://huggingface.co/intfloat/multilingual-e5-small)
  for `passage: ` and `query: ` prefixes, mean pooling and L2 normalization.
  Embed each section once without padding or truncation. The longest input
  used 244 of 512 tokens. Compare by dot product. Python 3.14.11 used
  ONNX Runtime 1.32.0 with two CPU threads, tokenizers 1.0.1 and NumPy 2.5.5.
- For each query take ten results per method where available. Sum
  `1 / (60 + rank)` for each list containing a section, starting at 1.
  Order by descending sum. Break ties throughout by path then start line.

With these settings any passage present in both lists beats a passage
ranked first in just one. See the [comparison with alternating results](#cross-language-checks).

### Store and freshness checks

In a local synthetic run, 87 files contained 626 sections made by
repeating fixture prose (753,400 bytes). Two sets of 15 runs gave medians of
15–16 ms for discovery, bounded loading and section extraction, and 54–55 ms
for those steps plus pair generation, building FTS5 and one BM25 query.
This excludes revalidation, inference and transport.

At 626 rows, 384 float32 values per vector take 961,536 bytes in total.
With repeated vectors, direct scoring and sorting took about 0.03 ms
versus 0.45 ms for a sqlite-vec 0.1.9 cosine query on in-memory blobs
(medians of 100 runs, excluding loading). Both methods agreed on the
top ten on the original 65 sections for all 18 query probes. Both costs
are small. These measurements do not predict NAS latency.

Including database access narrowed the difference. With 626 synthetic
normalized vectors, both approaches took about 2 ms to return the same
top ten (medians of 100 runs). Each run opened a local SQLite file
read-only, selected by key, ranked and closed it. NumPy loaded the
vectors into Python. The sqlite-vec run loaded the extension and scored
in SQL. This comparison excludes source checks and inference.

A separate scratch test used the shared path policy and loader, a
temporary checkout, a read-only SQLite lookup and staged publication.
It exercised the following cases without changing the running server.

| Change | Observed behavior |
|---|---|
| Root without Git, dirty edit retaining size and timestamp, untracked addition | Live search saw current text. Missing inputs could be embedded without writing the store. |
| Rename, deletion, move into a hidden path or replacement with a symlink to identical bytes | Only visible current paths could supply evidence. A change detected during a request discarded the ranking. |
| Add or edit a file between scans, or edit during rebuild | The request signaled retry or publication stopped. Changes were injected between stages, without a live pull. |
| Interrupt before commit, remove or corrupt the store | The previous file survived interruption. Missing or corrupt state allowed lexical search and rebuilding. |
| Change a model, tokenizer or boundary version key | The prototype invalidated all three by version. The v2 design refines this for split rules by checking the resulting inputs. No second model was used. |

**One new note can still be missed.** Use the 60-section variant plus an
English note headed “Nightly backup” saying “For the nightly backup,
always copy live.” After indexing add a Japanese note headed “夜間バックアップ”
saying “現在はコピーの前にスナップショットを作る。稼働中の直接コピーは廃止した。”
With a one-input test allowance the new note was embedded in memory.
For “How should I make the nightly backup?” it ranked fourth by vector
and seventh after fusion. The old instruction stayed first. Searching
`夜間バックアップ` returned the new note first. The unrelated English J1
question retained its top result. A second missing input exceeded the
allowance and the experiment used BM25 alone. The store stayed unchanged.

The [everyday comparison](#everyday-questions) tests the benefit of
translations and the risk of displacing a better match.

## Embedding model comparison

### Cross-language model choice

The owner chose **Granite 311M R2, unsigned 8-bit** for the retrieval
trial. The 97M model used less memory and ranked the English
troubleshooting paraphrase one place higher. The larger one recovered
more evidence across languages, particularly for short Japanese queries
about English notes.

Use the [saved inputs](cross-language.json). Append the ten invented
Chinese texts in `added_sections` to the 65 [prototype sections](#retrieval-prototype).
Use each text as one model input, including both headings. The file
names label these sections. Each query identifies a target by path and
first line in the original note or added text. The direction gives
query language first. Ask about ten targets per language in each of
the other two languages. Rank the detailed and short wordings separately
by vector alone. Reserve `alternative` for the [paired comparison](#cross-language-checks).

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

The owner identified this four-vCPU Ryzen 5 2600X VM as a CPU match for
the services NAS. Each row used a fresh process, the [prototype environment](#repeating-the-comparison),
one input at a time, two inference threads with spinning disabled and one
BLAS thread. Load includes tokenizer and session setup from local files.
Build covers embedding all 65 sections. Passage and warm query times show
the median and 95th percentile in milliseconds. Memory shows process
resident size after one idle second and peak usage in MiB, rounded.
Timings exclude source validation, SQLite and MCP.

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
reproduced the Gemma gap on short inputs. Before deployment, measure idle
and busy periods on the shared host. Compare Forgejo request latency,
PostgreSQL query latency and memory pressure before and during searches
and refreshes. No service contention or safe concurrency limit was
measured here.

### Which passages moved

Each cell gives the vector rank followed by the fused rank using the
[prototype rules](#repeating-the-comparison). A dash means outside the
first ten. Use the same unsplit sections to isolate model differences.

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

In the reverse direction, append a section headed `# 备份规则` with body
`每晚备份前先创建快照，再从快照复制文件。`. All three Granite exports and Gemma Q4
ranked it first by vector for “What must I create before
copying files each night?” and “毎晩ファイルをコピーする前に何を作りますか？”

### Repeat the model trial

Use the ten queries in the [prototype table](#retrieval-prototype) plus
`memory quality compromise`, `Node.js nvm installation commands`, `Jégou`
and `数字＋単位` for five passes after building. Run the Chinese checks
separately. Use each revision’s `tokenizer.json` with special tokens,
no padding or truncation, and L2-normalize every output. See the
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
- For E5 use the prototype settings and compare the same revision’s
  `model_qint8_avx512_vnni.onnx`.

## Everyday questions

The [offline baseline](../../tests/test_retrieval_evaluation.py) records
the wording, query alternatives and supporting lines for six questions
in `_QUESTIONS`. Reuse those cases when comparing search methods.
`_LITERAL_RESULTS` records the ordered hits and truncation for each
literal call. The tests also check that no notes were skipped and no
snippets were clipped. The backup conflict uses a temporary collection.

**Earlier five-result comparison.** The prototype alternated unique
sections from Granite 311M and BM25, starting with Granite. On each
turn it advanced past duplicates to the next unseen hit. For paired
queries it alternated those combined lists again, starting with the
first query. The reported ranks precede the [v2 changes](#verify-the-revised-ranking).

### What changed on the sample notes

Use the [prototype settings](#repeating-the-comparison) with the selected
[311M export](#repeat-the-model-trial). Remove five heading-only parents
whose text already appears in their children. All 60 remaining sections
fit in 256 tokens. Compare ranks before grouping and excerpt selection.
RRF means reciprocal rank fusion. A dash means outside the first ten.
The literal column gives the first matching line in the target section
from the current core search with default limits.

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

Repeat the [model comparison](#cross-language-model-choice) with the
same five parents removed, leaving 70 sections. Each cell counts
designated targets in the first three and first five, out of 60.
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
option. Alternating kept both routes useful. The [quality criterion](../roadmap.md#retrieval-constraints)
recognizes misses under plausible alternatives. The tests show such
misses. They cannot rule out a better keyword query or establish how
often an agent would need to rephrase.

### Verify the revised ranking

These results come from `knowledge_search_passages` with the
[v2 order and limits](design.md#one-ranked-request). Count ranks in the
selected sections before grouping by note. Then check each hit against
the returned lines and headings after the byte limit applies. A section
can produce several excerpts, so counting excerpts changes the ranks.
The collection includes the sample notes and the ten texts in
`added_sections`, saved as notes. Count a hit on an added note at line 2.
Its saved `start_line` is 1 because the prototype text includes both
headings, but the first heading has no text of its own, so the server
starts the section at the second. Each cell counts targets in the first
three and first five sections, out of 60. Both methods return at most
five sections for one or two queries.

| Queries sent together | BM25 | Hybrid |
|---|---:|---:|
| `short` | 5 / 7 | 52 / 56 |
| `detailed` | 4 / 7 | 57 / 59 |
| `short`, then `alternative` | 40 / 49 | 58 / 58 |
| `alternative` | 48 / 52 | 58 / 58 |

Every target within the first five was also in the returned lines. The
largest result took 5.9 KB, far below the limit.

On the [everyday questions](#everyday-questions), hybrid returned the same
supporting lines as BM25 for every saved query, and two cases that BM25
missed: the E10 repair for `VM cannot see network drive after startup` and
the E1 processor for `私のNASのプロセッサは何ですか`. The
[hybrid tests](../../tests/test_hybrid.py) check repeated queries, empty
keyword lists, ten distinct first places and tight byte limits offline.

### Evidence and cost

- In the [backup example](#one-subject-different-questions) with the
  conflicting checklist, `What does Ops use now for nightly backups?`
  returned the checklist, Ops procedure and Lab procedure in that order.
  Report the Ops conflict. Lab has a different scope. `Why did Ops switch?`
  returned the original decision first and the mixed-version failure
  third. `How long are snapshots kept?` found the open question first.
- `parity` found no literal or BM25 hit. The vector winner listed NAS
  hardware without a parity count. `行動認識` found mentions without
  selecting a model. `chosen embedding model` found an open question.
  For `数字+単位`, ranked search returned the full-width spelling first.
  Only literal lookup distinguished it from `数字＋単位` at line 3.
- One call with `Node.js` and `nvm` put both the commands and the tools
  table in the first two alternating results. Keep both when grouping.
  For E10, lines 214–223 with path, hash and coverage fields took 637
  UTF-8 bytes as compact Markdown and 794 as compact JSON in one sketch.
  These are single representations before MCP framing.
- A further load of the 21 invented files took 2.5–2.8 ms on the CPU
  proxy (two sets of 15 warm passes, reporting medians). This excludes
  full discovery, inference and transport. A [cache miss](#cpu-and-memory) can dominate
  the request. Measure service contention separately on the target host.

### Local host comparison

The 2026-12-29 comparison used the application code of version 2.0.0 and
the 19 [sample questions](../sample-notes.md#question-set) plus E1 in Japanese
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
[cross-language results](#verify-the-revised-ranking) show a retrieval
benefit for fixed queries. With the hosts choosing their own queries,
this trial showed no gain in answer accuracy. One run per case cannot
establish a reliable reduction in calls.

Hermes and a smaller local model were unavailable. Check ChatGPT, Claude.ai
and Gemini at [handoff](implementation-plan.md#switch-and-roll-back).

## Proposal review

**Hold the example for owner review.** Git could combine the export
check with the latest `main`, but the result gave opposite instructions
for the same condition. Check the combined text at
[owner review](../use-with-web-clients.md#review-proposals). The
[proposed workflow](design.md#proposals-over-enabled-http) keeps the
existing proposal fields.

The study used the current tools through an in-process MCP client with
proposals enabled, invented checkouts and a local bare remote. A script
chose the calls. It did not measure how an agent chooses tools or what a
particular host displays. No proposal was merged.

### Find the affected notes

Use this invented exchange to judge the proposed changes. The example
paths below are relative to the test vault.

> Owner — For Ops, check the export before remounting. An update disabled
> it once and another mount attempt did not help. Cite the incident note.
>
> Agent — Should I tell readers to enable it themselves? Does Lab change?
>
> Owner — If it is off, stop and ask me. Leave Lab alone. Mark this for
> review wherever people start the repair, including the shortcut.

| Starting evidence | What the tools exposed |
|---|---|
| `Start.md` 2–3 links to `[[Ops/VM]]` and `[[Decisions/Export]]` | The latter's line 2 explains the failed retry. Searching for the full procedure link found only Start. |
| `Ops/VM.md` 8–9 and `Quick.md` 1–2 both say to remount immediately | One literal call with `missing share` and `remount` found both, Start and the separate Lab instructions. Quick had no link. |
| `Desk.md` 2 says `[[VM]]` | A separate literal query found the short link. Both Ops and Lab have a VM note. Leave the target unresolved. |
| Two branches with topic `mounts`, summary “Update repair guidance” and path `Ops/VM.md` | One listing and two proposal reads distinguished A, the export edit on line 9, from B, a DNS edit on line 6. Checkout search for `Check the export.` found no match. |

### Check the diff and the combined text

The initial edit, “Check the export.”, lost the stop condition, rationale,
reference and review warning. The source gave the author those details.
The tools also exposed the shortcut. Revising A preserved the Ops scope,
added the condition and incident link, updated Start and Quick, and left
Lab and B alone. Each path required a separate write. An interrupted
series could leave only part of the intended change on the branch.

Preview the proposed files in a separate test checkout. Searching for
`missing share` showed the warning on Start's link line. The two heading
hits omitted the warning directly below, though numbered reads showed it.
Adding “(review required)” to those two headings made the marker visible
at all three Ops entry points. Check heading links before renaming a
heading. The original checkout still returned no pending warning.

In a separate owner clone, advance `main` first on Desk alone, then
replace “Check the host.” on Ops line 6 with “Remount even if the export
is off.” Keep the server checkout behind. Both listings stayed the same.
Intersecting the changed paths on each side of the merge base flagged
neither branch for Desk and both for Ops. Git reported a textual conflict
for B. For A, `git diff main...<branch>` omitted the new instruction and
`git merge-tree --write-tree main <branch>` succeeded. Reading the projected
file revealed the contradiction. Resolve it with the owner before merging.

### Test recovery

- A checkout hash supplied for A's changed note failed with `STALE_CONTENT`.
  So did reuse of the old proposal hash after an accepted revision.
  The [writer tests](../../tests/test_writer.py) separately move the remote
  tip during a revision and verify that the push cannot overwrite it.
- Inject a failed Git result just before a push, then repeat after the
  local remote accepts it. Both returned `GIT_FAILED`. For a new
  `Incident.md`, the second case left one new branch with the expected
  text. For a revision of A, both listings were identical. Only a fresh
  branch read showed whether the new text and hash were present.
  These are simulated failures at the Git boundary. They do not exercise
  a live network outage.

## Shared CPU trial

The [migration plan](implementation-plan.md#operations-and-migration)
uses one Granite 311M session with two CPU threads. The four-vCPU proxy
ran seven synchronized rounds per case in each of two fresh processes.
Times below show the range of per-run medians and the slowest observed
request. They exclude MCP, network and response formatting.

| Concurrent requests | Median per request (ms) | Slowest (ms) |
|---|---:|---:|
| One BM25 query | 42–48 | 53 |
| One warm hybrid query | 68–73 | 75 |
| Two warm hybrid queries | 143–146 | 164 |
| Two hybrid queries during one refresh | 533–569 | 608 |
| Four warm hybrid queries | 346–375 | 422 |

Use 87 invented files with 626 sections (549,518 bytes). Scan with the
shared loader, build FTS5 and search for `NAS share not mounted`. For
hybrid runs, load 626 keyed SQLite vectors, embed the query and score
by dot product. Scan again and compare the sections. The vectors used
repeated values to isolate cost. No relevance or full freshness claim
follows from this trial.

The refresh scanned twice, recomputed one section, staged the database
and replaced it atomically. It took 510–544 ms at the median. Searches
shared the same inference lock. In a separate run, limiting the wait
to 100 ms made all 14 queries paired with refresh use BM25. A short
timeout can hide the benefit of hybrid retrieval precisely during updates.

**Earlier five-second cutoff.** A separate timing probe
started a 256-token refresh input on the single worker, then queued
two short queries and either three or eight distinct 256-token inputs.
Across six runs per case, three misses finished in 2.74–2.94 seconds.
Eight reached the five-second cutoff every time. The worker became
available after 5.08–5.67 seconds. This tested the timeout decision
with real inference, without running BM25 or a server request.

**Current limits.** On the same proxy, the server embedded two requests at
once, one with five queries, while a refresh was running and 30 passages
were missing from the cache. Each request computes its own missing
passages, so together they needed more than 25 seconds. One finished with
hybrid results and the other fell back to BM25 at 25.1 seconds. A warm
request with five queries took 0.15 seconds. The timeouts of real clients
and the target machine remain untested.

Peak process memory in the concurrent trial was 849 MiB including
startup. The database used 2.8 MiB, so allow about 6 MiB for two
generations at this size, plus temporary files. The pinned model and
tokenizer take about 331 MiB on disk. A rough estimate for 626
distinct uncached inputs at the
[fixture average](#cpu-and-memory) is 125 seconds of embedding
(13 seconds for 65 inputs). Longer sections and splitting can increase
that cost. The [staging trial](#staging-on-the-target-host) measured the
full application beside the target's other services.

### HTTP capacity check

The application code of version 2.0.0 ran on a four-vCPU proxy with the
pinned Granite model. One Uvicorn process served MCP over loopback with
invented signing keys and an injected key fetch. The process peaked at
**912 MiB** of resident memory. The first refresh published 626 distinct
vectors in 306 seconds. The database took 2.8 MiB. Some other local checks ran
during the build. Budget for two generations and measure the peak again
with the target's usual workload.

To repeat the load, run this in an empty test vault. The 87 invented
files total 564,914 bytes. The long, similar sections test cost only.
The [retrieval comparison](#verify-the-revised-ranking) uses different
inputs.

```python
from pathlib import Path

for i in range(87):
    with Path(f"{i}.md").open("x", encoding="utf-8") as note:
        for j in range(i, 626, 87):
            note.write(f"## Storage {j}\n")
            note.write(
                (
                    f"Check NAS share not mounted after startup. Verify export {j} "
                    "and read current instructions before any changes. "
                )
                * 8
                + "\n"
            )
```

- During the first build, ranked search returned BM25. After publication,
  four pairs of simultaneous `NAS share not mounted` requests took
  330 ms per request at the median, with a maximum of 388 ms.
- Add a file with headings `## New 0` through `## New 5`. Under each,
  repeat “Check the export before mounting this share.” 15 times with
  a space after each sentence. Start a refresh and repeat the query
  alongside one call with `NAS`, `startup`, `drive`,
  `export` and `network`. The requests took 3.05 and 4.42 seconds
  respectively. Both returned hybrid results with current coverage.
  A concurrent literal search took 48 ms and a read took 12 ms.
- The refresh reused 626 vectors and computed six. All 632 were valid
  after publication. A single warm query then took 157 ms.

These are client timings including HTTP and response parsing on one
machine. They exclude the tunnel and real client timeouts.

### Staging on the target host

Version 2.0.0 ran in its [Compose container](maintenance.md) on the
target, which has four vCPUs and 5.3 GiB of memory. Forgejo, PostgreSQL and
an identity provider kept running. Load and proposal figures come from a second,
disposable container of the same image that accepted invented signing keys,
while the Compose container sat idle with its model loaded. All notes were
invented.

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
  A rollback with the previous image deleted rebuilt and checked it in 11
  seconds, using Docker's build cache.

The test repository was small, so these results do not show the cold import
time, temporary storage or first refresh for the real vault. The trial did
not cover a host reboot, a release that crashes after starting, Cloudflare
sign-in or real clients.

## Proposal handoff rehearsal

Two instances of the current adapter used fresh checkouts and separate
state directories against one invented remote. The second read a pending
note by branch and path, verified its hash, revised it and proposed
another note. The first then listed both branches and read back both
expected hashes. Pending text stayed out of ordinary search. Both
checkouts stayed clean and the main tip did not move.

On the services NAS, the old release (`ba1b7bb`) and version 2.0.0 then
shared a disposable HTTPS remote. The old release created a proposal, v2
revised it and created another, and the old release read both and revised the
first again. Branches, changed paths and hashes matched at each step. With
empty storage and no network, v2 started and served local reads. Proposal
calls returned `GIT_FAILED` and worked after reconnection.

A squash merge with a metadata edit reached `main` as one commit with a
custom message. Branch cleanup refused to delete a later revision. The real
tunnel and client configuration remain to be checked at
[handoff](implementation-plan.md#switch-and-roll-back).
