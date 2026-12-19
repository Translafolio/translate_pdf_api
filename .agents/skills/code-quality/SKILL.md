---
name: code-quality
description: Apply language-agnostic design guidance while implementing or refactoring code. It provides implementation guidance, not a standalone review workflow.
---

# Code Quality

Apply this skill while implementing or refactoring code, regardless of programming language, framework, platform, or architectural style. It provides writing guidelines, not a separate code-review process or an approval gate.

## Core priorities

- Correctness first: fulfill the intended behavior and preserve existing contracts unless the change explicitly calls for modifying them.
- Clarity over cleverness: make intent understandable without requiring the reader to reverse-engineer the implementation.
- Simplicity: implement the smallest coherent solution; avoid speculative generalization and unnecessary indirection.
- Maintainability: organize code so that changes remain localized and consequences are predictable.
- Consistency: follow established naming, formatting, error-handling, and structural conventions unless they create a concrete problem.
- Proportionality: apply principles where they reduce real complexity, not as rigid rules or numerical thresholds.

## Cohesion and single responsibility (SRP)

- Give each function, type, module, or component a clear, coherent purpose.
- Separate responsibilities that change for different reasons, especially policy, orchestration, data conversion, and external interactions.
- Keep implementation details out of code that should only depend on an abstraction or contract.
- Split large units when they combine independent concerns; do not split solely to reduce line counts.
- Prefer encapsulating related data and behavior over scattering the same invariant across unrelated locations.

## Avoiding knowledge duplication (DRY)

- Keep in mind that some times DRY is not the answer, so be mindful about choosing when to do DRY
- Keep each important rule, invariant, conversion, and contract in one authoritative place when multiple copies would drift.
- Reuse an existing, well-named operation instead of reimplementing its behavior.
- Do not confuse visually similar code with duplicated knowledge: different responsibilities may reasonably have similar implementations.
- Avoid generic abstractions that obscure meaning just to eliminate a few repeated lines.

## Extension and change boundaries (OCP)

- Identify parts of the code expected to evolve independently and isolate their variation when needed.
- Prefer configuration, composition, functions, polymorphism, or registries according to the language and existing design.
- Introduce extension points only when there is a concrete need for variation or replacement.
- Keep simple conditionals when they communicate the intent more clearly than a pattern.

## Contracts, types, and invariants

- Represent inputs, outputs, assumptions, and ownership as explicitly as the language allows.
- Prefer precise types and validated values over unbounded or unchecked data; use the language's idiomatic mechanisms rather than imposing one type system on another.
- Distinguish internal models from external representations when they have different semantics or lifecycles.
- Validate data at trust boundaries and preserve invariants inside the system.
- Avoid ambiguous values, hidden mutation, unsafe casts, and surprising side effects.
- Make invalid states difficult to construct when the benefit outweighs additional complexity.

## Dependencies and coupling

- Depend on the smallest useful capability rather than broad implementation details.
- Keep unrelated concerns loosely coupled and strongly related behavior cohesive.
- Pass dependencies explicitly when that makes ownership, replacement, or side effects clearer.
- Hide volatile external details behind a narrow boundary when there is a real reason to do so.
- Avoid introducing interfaces, providers, factories, or layers for trivial or single-purpose operations.
- Respect the project's chosen architectural style instead of imposing another one.

## Readability and control flow

- Choose descriptive, consistent names for entities, operations, and intermediate values.
- Prefer straightforward control flow, early exits where helpful, and clear separation of normal and exceptional paths.
- Reduce nesting when it materially impairs comprehension; do not enforce arbitrary depth limits.
- Replace complex expressions with named steps when doing so makes intent clearer.
- Minimize hidden state and side effects; make mutation and resource ownership visible.
- Keep comments focused on why, constraints, and non-obvious decisions rather than restating code.
- Favor idioms familiar to maintainers of the language and project over universal stylistic rules.

## Error handling and resource safety

- Handle errors at a level that can meaningfully recover, add context, or propagate them.
- Never silently ignore failures that affect correctness or user-visible behavior.
- Preserve useful diagnostic context without leaking secrets or sensitive internal details.
- Make cleanup, resource lifetimes, cancellation, and failure behavior explicit where relevant.
- Avoid inconsistent error representations or unexpected partial state changes.
- Treat external inputs and outputs as untrusted until validated at an appropriate boundary.

## Pragmatic decision process

When choosing between implementations, consider:

1. Does it satisfy the requirement while preserving relevant behavior and contracts?
2. Can a maintainer understand its purpose and effects quickly?
3. Does it follow established project conventions and language idioms?
4. Does each abstraction address a real responsibility, change boundary, or source of complexity?
5. Is the added complexity justified by a present requirement rather than a hypothetical one?

Prefer the simplest design that answers these questions well. Do not demand every principle be manifested as a distinct class, interface, folder, or layer.

## Applying the skill

1. Understand the requested behavior and inspect only the relevant existing code and local conventions.
2. Implement the smallest coherent change using the principles above.
3. Improve nearby structure when necessary to keep the new code understandable; avoid unrelated rewrites.
4. Explain notable tradeoffs briefly when they are relevant to the result.

## Out of scope

Do not impose test definitions, coverage targets, test-framework choices, build or type-check gates, tool-specific diagnostics, mandatory review passes, severity classifications, PASS/FAIL verdicts, approval workflows, or handoffs to other agents. Do not introduce assumptions about any specific language, frontend/backend split, framework, deployment target, or architecture.
