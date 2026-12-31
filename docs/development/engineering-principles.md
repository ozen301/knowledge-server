# Engineering principles

Apply these principles when you design, implement or review a change to the
server.

## Make complexity earn its place

Start with the simplest design that meets the contracts, including their
failure cases and safeguards. Before adding a dependency, check what the
standard library and installed packages already provide. Add a dependency
only when the work it saves or the errors it prevents outweigh the cost of
maintaining it.

Before adding substantial complexity, explain which requirement or failure
it addresses and why a simpler solution falls short. For a potential
failure, describe its likelihood and the harm it could cause. Include required
access checks and data integrity protections. Discuss speculative safeguards
with the vault owner before adding them.

## Do not repeat knowledge (DRY)

Give each piece of knowledge one authoritative representation. Two parts of
the system can encode the same decision even when their code looks different.
For example, listing a directory and opening a note by path must agree on
which paths are visible. Both use the same
[path policy](../architecture.md#path-and-visibility-policy-corepathspy).

Similar code can also express independent decisions. Ask whether changing
one decision would require both places to change. If the decisions can
change independently, keep them separate.

Look for an existing definition before writing another. If its interface
makes reuse difficult, improve the interface or extract the shared operation.

## Add abstractions conservatively

Add a layer only when it simplifies a current caller, clarifies ownership,
or supports a variation the project requires. A possible second search
backend alone does not justify a provider interface or factory. Prefer
interfaces that hide complexity over layers that only forward calls.

Extract a function when it names a concept, isolates complex logic, or
clarifies a boundary. Avoid splitting a function solely to shorten it or
increase reuse. Keep a coherent operation together and a single-use helper
near its caller.

## Use explicit contracts

Make inputs, results, side effects, and expected failures clear to callers
without requiring them to inspect private state. Prefer types that prevent
invalid states. Represent expected absence explicitly, for example with
`None`. Resolve type mismatches instead of hiding them with weaker
types, unchecked casts, or type-checker suppressions. Keep pure calculations
synchronous so callers can use them without `await`.

Keep related state changes together and report success only after the
operation finishes. For [write proposals](../tool-contract.md#write-proposals),
the tool reports success only after it pushes the commit to the vault remote.
If the connection fails during a push, the remote may still have accepted
the commit. The caller must check the proposal list before retrying.

## Fail early on broken invariants

An invariant is a condition the code guarantees. If it fails, treat that
as a bug. Fail as close to the cause as possible, explain which condition
failed, and fix the underlying assumption. Do not hide the defect with a
default value, optional access to required data, a catch-all handler, or
an early return that signals success.

Expected failures need a result the caller can understand. For example,
a [search](../tool-contract.md#knowledge_search_literal) can succeed with no matches.
If ripgrep fails, the caller must receive an error. Returning an empty result
would hide the failure.

Catch an exception only to recover, clean up, or translate it. Preserve
the cause for diagnosis where safe. For tool errors, use the code in the
[error contract](../tool-contract.md#error-and-change-behavior). If the
original exception could expose private data, suppress exception chaining
with `raise ... from None`. Keep raw exception text out of tool results and
logs.

## Validate at the responsible boundary

Validate unknown input where it enters the system and pass typed values to
internal code. Let that code rely on the validation unless something can
invalidate it. For example, a file can be replaced after a path check, so the
[shared loader](../architecture.md#read-list-and-the-shared-loader-corereaderpy)
also guards against symlinks when opening it.

## Improve the affected design

Fix incorrect assumptions at their source and update the affected callers
and tests. Improve an unsuitable internal API instead of working around it.
Refactor within the scope of the task and preserve behavior when doing so.

If a dependency is at fault, check for a supported fix first. Keep any
necessary workaround narrow and document its limitations and when it can
be removed.

When a mistake recurs, consider whether a type, constraint, test, or
existing tool can prevent it.
