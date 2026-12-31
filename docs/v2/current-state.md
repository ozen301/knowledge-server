# What agents can find and verify today

The first problem to tackle is losing the right passage, even in a small
vault. A search can find the right note without showing the lines that
answer the question. The [design](design.md) addresses these gaps.
The [tool contract](../tool-contract.md) describes current behavior.

## Where the evidence gets lost

The examples use the [invented notes and question IDs](../sample-notes.md#question-set).
The search comparisons below use the current defaults through the Python
SDK. The [earlier host runs](../sample-notes.md#known-weaknesses) show what
agents did. The comparisons do not reconstruct their calls.

- **E10, troubleshooting.** In `infrastructure/ubuntu-development-environment.md`,
  `share is not mounted` finds only the heading at line 216. Add `NAS` as an
  alternative and the first 20 hits end at line 173 of that note, even with
  the precise query first. The response reports truncation. Reading from
  line 1 also stops before the answer. A read of 214–223 gives the parent
  heading, symptom and four checks together. An agent previously stopped at
  setup. A search for `mount` also finds SMB at line 209. The heading at
  204 explains that the author dropped that approach.
- **J1, wording.** `一人称視点 三人称視点 利点` gets no hits. Three alternatives
  get 12 matching lines. The benefits in `computer-vision/一人称視点映像.md`
  are above the match on line 13. An OR search saves calls but cannot ask
  for terms together across a section.
- **E4, context.** The only hit for `middle ground` lacks the answer, Q5,
  on the heading immediately above it. Even perfect ranking of matching
  lines would leave that gap. Separately, Codex once searched its working
  directory without calling the server. Test tool choice separately.
- **E6, J5 and E7, stopping.** An explicit open question about embeddings,
  links mentioning action recognition and 11 substring hits for `RAID` in
  Unraid support different conclusions. Only the first documents an open
  choice. An agent treated a TODO as a plan. Questions without answers took
  up to 25 calls versus 2–8 for answerable ones. Show the source wording and
  coverage so the agent can qualify its answer. An empty literal search
  alone establishes only that the spelling was absent from searched text.

The samples justify testing separate terms and section context. J6 misses
`benchmark` but finds `ベンチマーク`. See the [bilingual comparison](evaluation.md#everyday-questions).
Saving a reformulation and finding evidence that lexical search missed
are different outcomes under the [quality criterion](../roadmap.md#retrieval-constraints).

## How much context fits

Read-only measurements on 2026-12-28 used the sample vault and a local
checkout through the shared visibility and loading rules. All visible
notes loaded. The deployed checkout may differ.

| Measure | Invented | Local |
|---|---:|---:|
| Notes and raw bytes | 11 / 18,278 | 87 / 708,521 |
| Lines per note, median / maximum | 31 / 245 | 72 / 660 |
| Heading sections | 65 | 626 |
| Lines per section, median / maximum | 8 / 28 | 9 / 96 |
| Notes needing another default read / cut by byte limit on first read | 1 / 0 | 4 / 1 |
| Notes with leading YAML delimiters | 0 | 80 |
| Notes with wiki links / inline Markdown link markers | 11 / 0 | 80 / 34 |
| Notes with pipe table separators / code fences | 2 / 2 | 49 / 22 |
| Notes with Latin letters / Japanese kana / both | 11 / 4 / 4 | 86 / 8 / 7 |

Counts use simple text markers after removing frontmatter. A section
runs from a hash heading outside fenced code to just before the next
heading at any level, including blank lines. The longest by byte count
was about 9 KiB locally. Whole sections look practical for many reads,
though a short highlight can save space across several results. Keep
tables, commands and their explanations together where possible.

Script counts overlap and include identifiers. They cannot establish the
language of a note or how often queries cross languages. Include invented
Chinese and mixed-language cases. All 80 local frontmatter blocks have
title, status, tags, created and updated keys. Try displaying selected
values before requiring filters. Their consistency and authority are
unverified.

In nine local notes, at least half the nonblank body lines contain wiki
or inline link markers. In 79 notes at least one wiki link target contains
a slash. None of the samples has such a target. Test both path links and
short names with an invented navigation page that links to an old rationale
and a current procedure. Ask why the choice was made and what to use today.
The examples cannot tell us how often agents cite a navigation page first.

The last 90 local commits touching Markdown spanned 79 UTC calendar days
with changes on 33 days, by committer time. Sync delay and edits between
commits remain unknown. Without private transcripts we cannot tell how
often agents rephrase questions, stop early or encounter proposal conflicts.

## Workflow risks

Use the shared path policy in every tool and the [bounded loader](../architecture.md#read-list-and-the-shared-loader-corereaderpy)
when reading notes. Include eligible uncommitted and untracked notes.

- **Search.** The local notes used about 4% of the [source byte budget](../tool-contract.md#initial-limits)
  in one pass. The examples show lost evidence despite ample capacity.
- **Reading and browsing.** Lines can move after search and directory
  entries can shift between pages. Check the raw note hash on a follow-up
  read. A listed file can exceed the read limit.
- **Proposals.** A revision can leave the listing unchanged. Inspect the
  selected branch after an [uncertain push](../tool-contract.md#recover-after-an-uncertain-push).
  A new branch starts from checkout HEAD and can lack uncommitted edits.

For edits, copy the old text from the selected read without line numbers.
The [decomposed accent in E5](../sample-notes.md#deliberate-unicode-forms)
illustrates why. The search snippet shows `Jégou` in NFC. That exact string
occurs zero times in the original line. Using it as the replacement target
would give `TEXT_NOT_FOUND` even with the right hash.

The [retrieval cases](../../tests/test_retrieval_evaluation.py) check
reference matches and lines. They cannot establish what an agent will cite.

## Deployment risks

The [Compose deployment](maintenance.md#connect-the-checkout) waits 30 seconds
after each sync. A failed pull can leave reads and proposal bases
stale while the service still answers. The [remote credentials](../design-decisions.md#decisions-to-preserve)
can write beyond proposal branches. The [migration checks](implementation-plan.md#prepare-the-real-checkout)
still need to verify the deployed configuration and capacity with the real
vault.
