# ADR 001 — Separate model output from planning

**Status** — Retrospective, implemented for agent proposal mode.

**Context** — A user may supply an explicit tool or a natural language goal. A provider can return malformed JSON, unsupported fields or a valid action for the wrong goal.

**Problem** — If a model can issue commands directly, a fluent reply could bypass permission checks.

**Considered alternatives** — Accept provider tool calls directly, use only fixed rules, or validate a small proposal and keep deterministic rules available.

**Decision** — AugmentationService serializes the active catalog, requests a proposal and checks its JSON, action and arguments. Planner consumes a validated result or uses its existing rules. A null action is explicit. The policy engine still evaluates every planned action. The proposal path forces a dry run.

**Consequences** — A missing provider or invalid proposal can produce a deterministic plan or a controlled no-plan response. Inventory injects a deterministic planner and avoids inference.

**Trade-offs** — Rules can match broad terms and cannot establish user intent. A valid proposal still requires review. Auto routing may cross a provider boundary if remote credentials exist.

**Verification** — Run `python -B -m examples.demo_nucleo` and compare the two echo cases using the same goal.

**Related code** — [Augmentation](../../app/runtime/augmentation_service.py), [planner](../../app/runtime/planner.py), [options](../../app/schemas/requests.py).

**Related tests** — [Service](../../tests/test_augmentation_service.py), [fallback](../../tests/test_planner_augmentation.py).
