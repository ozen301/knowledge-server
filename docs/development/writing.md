# Writing guidance

Write for developers who are proficient in English as a second language
and may be new to the project.

- **Accuracy.** Usage instructions describe implemented behavior, while plans
  and specifications describe intended behavior. Identify features that are
  not implemented, and mark proposals and open decisions clearly.
- **Readability.** Give readers the context they need to act. Introduce
  unfamiliar concepts before relying on them. Use precise technical terms
  and explain them in plain language.
- **Coherence.** Organize the text around the reader's task and use the same
  terms throughout. Make it clear why a step is necessary, when a rule
  applies, and how an exception changes it.
- **Brevity.** Cut repetition and filler. Keep explanations, summaries, and
  connecting words that help readers follow the argument. Splitting a
  sentence can make it harder to see how two ideas relate.

When these goals conflict, accuracy comes first, and brevity never justifies
ambiguity or omitting necessary information. Simplified Technical English is a
useful reference for procedures and warnings.

## Choose where the information belongs

Choose one primary document for each topic based on what readers need.
Summarize the point elsewhere and link to that document. Describe the
behavior of the current version. Include history or alternatives only
when they explain a consequential decision. For example, list the tool
names a host needs in its allowlist. Omit retired names and rename
instructions. Keep migration steps only while someone needs to act on
them.

- The [tool](../tool-contract.md) and [HTTP](../http-contract.md) contracts
  specify exact behavior.
- The [architecture overview](../architecture.md) describes the components and
  how they work together.
- The [design decisions](../design-decisions.md) explain why the project
  adopted a design and which risks the vault owner accepts. Include a
  limitation here when it explains a decision or an accepted risk.
- The retrieval documents ([design](../retrieval/design.md),
  [evaluation](../retrieval/evaluation.md), and
  [alternatives](../retrieval/research.md)) explain how search works and why,
  with the measurements and alternatives behind it.
- The [guides](../../README.md#guides) give procedures and operational
  caveats, including limitations that affect the reader's next steps.
- The [roadmap](../roadmap.md) defines planned work as tasks. Remove each task
  once it is complete.

Report temporary validation results in your reply to the vault owner.
Include dates, observations, and other evidence in documentation only when
needed to reproduce or assess a result or to explain a decision.

## Make the text easy to follow

- When editing for clarity, preserve the original level of abstraction and
  the strength of each claim. A preference should remain a preference, and
  a requirement should remain a requirement. Use concrete examples to explain
  a general principle without narrowing its scope. Keep established terms
  when they express the idea more precisely than a paraphrase.
- Give instructions in execution order, and specify the files, commands, and
  expected results needed to follow them.
- Use established technical terms and the names defined in the
  [glossary](../../GLOSSARY.md). Explain unfamiliar concepts, and avoid
  invented labels or misleading analogies, such as calling a task list "task
  cards."
- Choose concrete words. If a stock phrase adds no information, cut it.
  For example, replace "It is important to note that the server requires
  ripgrep" with "The server requires ripgrep."
- Wrap prose at about 80 columns. Tables, code, and long URLs are exempt.

## Docstrings and comments

Apply the same writing principles to docstrings and comments. Use Google-style
docstrings. Ruff checks their format.

- Start each public module, class, function, and method docstring with a
  summary. Add any other details callers need. Describe class fields in an
  `Attributes:` section. For request and result models, use
  `Field(description=...)` because the MCP tool schemas pass these
  descriptions to callers.
- You may omit a private helper's docstring when the code explains itself.
  Otherwise, summarize its purpose and explain any constraints a maintainer
  needs to know.
- Describe the code as it is. References to tasks, plans, and earlier
  versions quickly become outdated.
- Use comments to explain reasons and constraints. If the code is hard to
  follow, first consider whether a clearer name or simpler structure would
  help. Explain any remaining nonobvious behavior in a comment.

## Review the finished text

Review the diff for relevance, placement, and duplication. Remove completed
tasks, obsolete instructions and incidental trial history. Delete text
that has lost its purpose instead of moving it to an archive or appendix.
Preserve active requirements, rationale, limitations, unresolved questions
and evidence needed to assess a result.

Reread the changed text as a developer new to the project. Check that terms
are introduced before use, sentences connect logically, and parallel items
match. Verify claims, examples, and procedures against the code, contracts,
or command output they describe. Check relative links and anchors and run
`git diff --check`. Check untracked files separately for whitespace errors
because Git omits them from the diff.
