# ADR 004 — Approve the stored proposal and recheck permissions

**Status** — Retrospective, implemented for local, single-worker use.

**Context** — The user reviews a preview. The model, installed tools, contracts and current permissions might change before confirmation.

**Problem** — The action executed must be the one reviewed, and the current caller must still have permission.

## Considered alternatives

| Dimension | Ask the model again at approval | Persist and revalidate the reviewed action |
| --- | --- | --- |
| Reproducibility | Model updates, context changes and sampling can change the plan. | Decode the original plan. Reject incompatible contracts. |
| Compute and availability | Pay for another inference and depend on provider availability. | Read a local record and rerun validation. |
| Traceability | Keep both proposals and identify which one was approved. | Correlate one plan, initial policy, transitions and outcome by trace ID. |
| Consistency | A changed tool or argument needs another human review. | Check the stored tool, arguments and record before claiming it. |
| Permissions | Another generation cannot establish current authorization. A policy check is still required. | Check the owner and evaluate the current context for execution with dry run disabled. |
| Persistence | Less state only if review history is discarded. Keeping evidence still requires storage. | Protect private JSON files and account for partial failures and schema changes. |
| Complexity | Reconcile differences, retry generation and repeat review when needed. | Coordinate state transitions, replay and record validation. |
| Failure modes | Provider timeout, changed intent or stale privileges if policy is skipped. | Corrupt data, lost writes or process failure after invocation. |

## Decision

Store the validated proposal after an allowance in proposal-only mode. Accept only a trace ID and a boolean decision. Check that the authenticated identity matches the record. A changed record fails the comparison inside the store lock. Rejecting transitions directly to REJECTED. Accepting claims PROPOSED as APPROVED, then validates the stored plan and checks current policy and tool input before calling the tool. A successful sequential retry reads the saved result.

## Consequences

The approval path makes no provider request. A failed claim prevents execution. A failure to save the outcome after invocation returns an error with `executed=true`. Inspect the outcome before considering another operation. The record may remain APPROVED. Old ownerless files are preserved and cannot be approved. Create a fresh proposal.

## Trade-offs

The local HTTP profile is the principal. Shared keys do not distinguish people. The lock is scoped to one store instance. Replacement within the same directory keeps readers from observing a partially written document, but does not guarantee crash durability or cross-process exclusion. The generic store assumes trusted storage. Consistency checks cannot detect a coordinated rewrite of all fields. A cached result is a replay of prior work and does not trigger a new policy decision for execution.

## Verification

Run `python -m pytest -q tests/test_approval_gate.py` and `python -B -m examples.demo_nucleo`. The tests inject failures on the claim and result writes, change a record before the claim, exercise duplicate IDs and deny a different owner. The demo changes the roles of the same synthetic user between the two runtime calls.

**Related code** — [Store](../../app/services/approval/approval_store.py), [orchestrator](../../app/runtime/orchestrator.py), [request](../../app/schemas/approval.py).

**Related tests** — [Approval gate](../../tests/test_approval_gate.py), [inventory](../../tests/test_inventory_integration.py).
