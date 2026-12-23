# ADR 003 — Check permission before invoking a tool

**Status** — Retrospective, implemented in AgentRuntime.

**Context** — The planner can consult the registry to see whether a tool exists. Existence alone says nothing about who can use it.

**Problem** — A policy decision built against a different registry, or an incomplete allowance, could lead to the wrong execution decision.

**Considered alternatives** — Authorize inside the planner, authorize independently inside each tool, or centralize the checks and have the runtime enforce the result.

**Decision** — The default planner and policy use the runtime's injected registry. PolicyEngine checks authentication, tool name, registration, boolean dry run, payload and role. PolicyDecision requires all six checks for an allowance. AgentRuntime revalidates the decision before resolving and invoking the tool. A denial can stop early.

**Consequences** — A malformed decision yields a controlled error. A valid denial yields a rejection or a DENIED approval. The runtime rechecks policy after the approval claim.

**Trade-offs** — An extra registry lookup is deliberate. The decision records the checks claimed by the policy implementation. A custom policy implementation still needs tests and a trusted injection point.

**Verification** — Run `python -m pytest -q tests/test_policy_tool_contract.py tests/test_approval_gate.py`. Check the incomplete-allowance tests and the zero invocation count.

**Related code** — [Decision](../../app/policies/models.py), [engine](../../app/policies/engine.py), [runtime](../../app/runtime/orchestrator.py).

**Related tests** — [Policy contract](../../tests/test_policy_tool_contract.py), [approvals](../../tests/test_approval_gate.py).
