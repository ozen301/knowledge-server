# Roadmap

Follow the [accepted v2 design](v2/design.md) and
[implementation plan](v2/implementation-plan.md) one
[task](#active-tasks) at a time. The [design decisions](design-decisions.md)
and current contracts still apply.

## How to add work

Start an item only when its trigger occurs, backed by evidence such as a failed
real question or a result of the [retrieval
questions](sample-notes.md#check-a-retrieval-change). Do not build frameworks
or backend abstractions in advance.

1. Define the work as a task under [Active tasks](#active-tasks): its goal
   and the specification changes.
2. Implement and review one task at a time, as one reviewable diff, with the
   workflow in [AGENTS.md](../AGENTS.md).
3. When the task is complete, remove its entry, and update the documents
   that the change makes inaccurate, as the workflow in
   [AGENTS.md](../AGENTS.md) requires. Git keeps the history.

Revise the design decisions when evidence changes a decision.

## Active tasks

### B10. Switch and verify the handoff

Start only after the owner decides to deploy.
[Prepare the real checkout](v2/implementation-plan.md#prepare-the-real-checkout)
on the services NAS, then [move the public route](v2/implementation-plan.md#switch-and-roll-back)
and verify each web client. Retire the old installation after the
observation period and owner sign-off.

## Candidates

| Idea | Trigger and constraint |
|---|---|
| An explicit all-terms option or persistent keyword index | Saved questions still need strict term matching or building the live index exceeds the search budget. Preserve source checks. |
| Additional formats, likely text-based PDF first | Needed sources exist outside Markdown; hits must remain traceable to the original file and page or section |
| Additional collections | A second explicitly configured root is needed; source identity and filtering must stay consistent across tools and caches |

## Retrieval constraints

V2 requires [hybrid retrieval](v2/design.md#retrieval-architecture) with
Granite 311M and BM25. On saved questions the owner cares about, hybrid
should recover supporting evidence missed by plausible keyword alternatives
or reliably save a reformulation. Preserve exact lookup, reliable citations,
qualified answers about missing facts and acceptable CPU use. Compare
[results](v2/evaluation.md#cross-language-checks) under equal budgets.

Preserve `knowledge_read` for line-oriented Markdown. If document conversion
introduces page or section citations, add an appropriate document identifier
and reader instead of forcing those formats into today's line model. Keep literal
matching independent of the ranked tool.
