# Engineering notes

Start with the [runtime overview](../README.md) and [offline demonstration](../examples/demo_nucleo.py). Earlier Spanish [notes](../docs_esp/README.md) and the [policy contract](CONTRACT_POLICY_TOOLREGISTRY.md) describe specific development stages. The code and the tests below define the current behavior.

## Evidence map

| Capability | Status | Evidence and scope |
| --- | --- | --- |
| Deterministic planner and fallback | Implemented and verified | [Planner tests](../tests/test_planner_augmentation.py) exercise explicit requests, rules, invalid proposals and fallback. Rules depend on text matching. |
| Assisted planning and AugmentationService | Implemented and verified with provider fixtures | [Augmentation tests](../tests/test_augmentation_service.py) run the real output validator. Model quality is unmeasured. |
| ModelRouter | Partially verified | [Packaged runtime](../tests/test_packaged_runtime.py) checks the real local path against synthetic HTTP responses. The [console tests](../tests/test_agent_console.py) exercise routing. Live service availability is separate. |
| ExecutionContext, AgentRequest and AgentResponse | Implemented and verified for local profiles | [Authentication](../tests/test_api_keys.py), [schema alignment](../tests/test_agent_request_schema_alignment.py) and [tracing](../tests/test_runtime_tracing.py). Caller-supplied context is separate from authentication. |
| PolicyDecision, PolicyEngine, tool contracts and registry | Implemented and verified | [Contract reference](modules/code_contracts.md) and [policy tests](../tests/test_policy_tool_contract.py) include incomplete allowances, missing registrations and invalid arguments. |
| ApprovalStore and sequential retries | Implemented and verified within one process | [Approval tests](../tests/test_approval_gate.py) cover ownership, denial, rejection, replay, invalid records and write errors. |
| Tracing, persistence, HTTP idempotency and error recovery | Partial | [Request cache tests](../tests/test_agent_idempotency.py) cover repeated keys. The cache uses principal and key, with no request fingerprint. Trace and cache retention is unbounded. Store integrity checks do not authenticate files. |
| Inventory and code review | Optional local features | [Inventory integration](../tests/test_inventory_integration.py), [source controls](../tests/test_source_files.py) and [review service](../tests/test_code_service.py). Session state is tied to one process. |
| Runtime isolation | Implemented and verified | [App-only test](../tests/test_packaged_runtime.py) and [Dockerfile](../Dockerfile). The runtime can create data directories without installing lab modules. |
| Vision, RAG experiments and model comparison | Experimental | [Lab](../runtime_lab/llm_lab/README.md) and [proposal evaluations](../runtime_lab/llm_lab/evals/README.md). Offline fixtures exercise software behavior only. |
| Compatibility planner strategy | Legacy, still used | [Compatibility imports](../app/runtime/planner_augmentation.py) support the lab evaluator. The main runtime uses AugmentationService directly. |
| Multi-worker approval recovery and trace replay | Pending | No persisted cross-process claim or general trace replay mechanism. |

## Recorded decisions

1. [Separate model output from planning](decisions/001-model-boundary.md)
2. [Use explicit tool contracts](decisions/002-tool-contracts.md)
3. [Enforce policy before invocation](decisions/003-policy.md)
4. [Approve the stored action](decisions/004-approval.md)
5. [Keep lab code out of the API image](decisions/005-lab-isolation.md)

## Roadmap

| Problem today | Proposed change and dependency | Risk | Acceptance check |
| --- | --- | --- | --- |
| A process can stop after claiming an action or calling a tool. An APPROVED record can remain unresolved. | Define recovery states and a transactional claim using the existing trace identifier before adding workers. | An automatic retry could repeat an effect. | Two competing processes can claim at most once. Fault injection before and after invocation leaves a distinguishable unresolved outcome without silent replay. |
| A retry key can refer to two different HTTP requests. Memory usage grows with cache and trace cardinality. | Specify a normalized request fingerprint and retention interval for the existing route cache and tracer. | Changing expiry semantics can surprise clients. | Equal key and body return one saved response. A different body conflicts. An injected clock proves eviction and trace limits. |
| Policy and payload schemas evolve while old approval records remain. | Define a version compatibility table for the existing artifact, policy and result versions. | Incompatible records could execute with changed meaning. | Replay fixtures for each supported version. Reject unsupported versions before invoking a tool and report how to create a fresh proposal. |
| Model comparisons depend on actual model selection and provider availability. | Record a case set digest, requested and effective model identifiers, and explicit unavailable counts in the existing evaluator. | A substituted model or tiny sample can make a score misleading. | A deterministic fixture with a substitution and an unavailable case reports separate counts and never labels the substituted run as the requested model. |
