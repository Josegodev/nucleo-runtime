# ADR 002 — Explicit tool contracts

**Status** — Retrospective, implemented for the closed tool catalog.

**Context** — Tool names and payloads cross the planner, policy, registry and execution boundaries.

**Problem** — A spelling such as `message` can look plausible while the implementation requires `text`. Maintaining independent name lists also creates drift.

**Considered alternatives** — Accept arbitrary keyword arguments, normalize common aliases, or require exact fields and validate responses as well as requests.

**Decision** — Derive the known names from the ToolName literal. Register each implementation once with a matching contract name. Pydantic payload and output models define accepted data. Validate the planned action, check the payload at authorization and revalidate at the tool boundary. The runtime validates the returned output.

**Consequences** — Extra fields fail closed. A new tool needs an explicit name, schemas, preconditions, implementation, registration and policy review.

**Trade-offs** — Repeated checks cost time. Keeping the validation functions shared avoids independent interpretations. Registration checks names and types. It cannot prove the semantics of a tool implementation.

**Verification** — Run `python -m pytest -q tests/test_policy_tool_contract.py tests/contracts` and inspect the echo example in the demo.

**Related code** — [Artifacts](../../app/schemas/artifacts.py), [registry](../../app/tools/registry.py), [base tool](../../app/tools/base.py).

**Related tests** — [Policy and registry](../../tests/test_policy_tool_contract.py), [tool contracts](../../tests/contracts/).
