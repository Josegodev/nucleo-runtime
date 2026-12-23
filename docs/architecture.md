# Architecture - Verified Current State

## Purpose

This document is the source of truth for architecture that can be verified directly in the current codebase. It describes implemented behavior, explicit experimental behavior, and known limitations when they are observable in code.

## Documentation Convention

This repository separates documentation into layers:

- Verified architecture: implemented and code-verifiable behavior
- Target architecture / vision: intended future design
- Operations: run state, execution rules, and historical logs
- Audits: critical evaluation, risks, gaps, and consistency checks
- Session logs: chronological record of decisions and changes

If a capability is experimental, partial, or future, it must be labeled explicitly.

## Verified Execution Flow

Stable runtime flow:

AgentRequest  
→ AgentService  
→ AgentRuntime  
→ Planner  
→ PolicyEngine  
→ ToolRegistry  
→ Tool or dry-run proposal
→ AgentResponse

The runtime also records an internal in-memory execution trace for each
execution. This trace is not part of the public API response contract.

Controlled approval flow:

```text
POST /agent/run
-> AgentRuntime.run(...)
-> Planner (deterministic + controlled LLM augmentation when proposal_only)
-> PolicyEngine
-> ToolRegistry
-> dry_run proposal persisted by trace_id
-> POST /agent/approve
-> AgentRuntime.approve(...)
-> PolicyEngine
-> ToolRegistry
-> tool.run(...)
-> ApprovalResponse
```

`/agent/approve` does not call the Planner and does not call any LLM provider.

## Verified Endpoints

- `GET /` -> health response
- `GET /tools` -> list registered production tools
- `POST /agent/run` -> execute agent runtime
- `POST /agent/approve` -> approve or reject a persisted dry-run proposal

## Verified Component Responsibilities

### API

- Receives HTTP requests
- Resolves authentication at request boundary
- Builds `ExecutionContext`
- Delegates to `AgentService`

### AgentService

- Thin service facade over `AgentRuntime`
- Propagates `AgentRequest` and `ExecutionContext`
- Does not own planning, policy, or tool execution

### AgentRuntime

- Coordinates the runtime pipeline
- Calls planner
- Calls policy engine
- Resolves tools through production registry
- Executes production tools
- Persists `proposal_only` dry-run proposals by `trace_id`
- Approves or rejects persisted proposals through `approve(...)`
- Records internal planner, policy, and tool steps through the runtime tracer
- Returns a structured `AgentResponse` execution-result artifact

### Planner

- Performs simple rule-based deterministic planning
- Can use controlled LLM augmentation when `request.options.agent_mode` is
  `proposal_only`
- Returns a typed and versioned `PlannedAction`
- Does not authorize or execute tools
- Can emit either:
  - `planned`
  - `no_plan`

LLM-assisted planning accepts only pure JSON or JSON wrapped in a fenced
Markdown block. The accepted schema is:

```json
{
  "intent": "string",
  "suggested_action": "echo",
  "arguments": {
    "text": "hola"
  },
  "confidence": 0.9
}
```

`suggested_action` may be `null` when no registered tool fits. Any accepted
tool name and payload are validated against the active `ToolRegistry` contracts.
Invalid LLM output falls back to deterministic planning.

### PolicyEngine

- Requires authenticated execution context
- Allows `echo`
- Allows `disk_info`
- Allows `project_inventory` within the fixed NUCLEO root
- Allows `system_info` only for `admin`
- Denies all other production tools by name
- Returns strict `PolicyDecision` artifacts using `PolicyDecisionValue`

### ToolRegistry

- Stores production tool instances keyed by `tool.name`
- Requires each registered tool to expose a `ToolContractArtifact`
- Rejects duplicate names and tool names outside the closed production set
- Resolves tools by `tool.name`
- Exposes registered tool contracts through `list_contracts()`
- Is separate from staging and experimental registries

### LLM Lab / Experimental Side Path

`runtime_lab/llm_lab/` is present inside the repository, but it is not part of
the stable execution authority. The production runtime does not call this lab
layer directly; controlled Planner augmentation uses `app/adapters/model_router.py`,
which reuses `app/adapters/ollama.py` only as a provider adapter.

It may:

- load documented repository context for external review
- run local Mistral/Qwen chat scripts through Ollama
- persist local chat memory in SQLite files under `runtime_lab/llm_lab/`
- generate markdown HARDENING review reports under
  `runtime_lab/llm_lab/reports/`

It must not:

- call `AgentService` or `/agent/run` automatically
- act as Planner
- execute production tools
- modify `PolicyEngine`
- register tools in the production `ToolRegistry`

### Production Tools

Currently registered at import time in the production runtime:

- `echo`
- `system_info`
- `disk_info`
- `project_inventory` (read-only, fixed NUCLEO root)

### AgentResponse

Current runtime response model contains:

- `status`
- `result` optional structured data
- `errors`
- `trace_id`
- `version`

Breaking change: `message` is no longer part of the public response contract.
The public execution-result contract is `status`, `result`, `errors`,
`trace_id`, and `version`.

Public `status` is closed to:

- `success`
- `error`
- `rejected`

## Verified Current Contracts

### AgentRequest

Current fields:

- `user_input: str`
- `context: dict`
- `options: AgentRunOptions | None`
- `tool: str | None`
- `payload: dict | None`
- `dry_run: bool = True`
- `experimental_tool_generation: bool = False`

`input` is accepted as an alias for `user_input`. `AgentRunOptions` currently
contains `backend`, `model_id`, `agent_mode`, and `dry_run`. When
`agent_mode=proposal_only`, `dry_run` is forced to `true`.

The request may still carry a dictionary payload, but planned action payloads
are validated against the selected tool contract before execution.

### Planner Output

The planner returns `PlannedAction`.

Current fields:

- `status`
- `tool_name`
- `payload`
- `preconditions`
- `expected_output`
- `confidence`
- `reason`
- `source`
- `version`

`status` can be:

- `planned`
- `no_plan`

`no_plan` is a valid result. It means no deterministic rule matched, so runtime
must not execute any tool.

### PolicyDecision

Current fields:

- `decision` (`PolicyDecisionValue.ALLOW` or `PolicyDecisionValue.DENY`)
- `reason`
- `validated_fields`
- `version`

`PolicyDecision` uses `strict=True` and `extra="forbid"`. Python callers
must supply enum members. When loading a JSON record, Pydantic decodes
the serialized enum values and checks the required fields for an allowance.

### Runtime Trace

Internal-only tracing is implemented in `app/runtime/tracing.py`.

`ExecutionTrace` contains:

- `trace_id`
- `request_id`
- `steps`

Each `ExecutionStep` contains:

- `step_id`
- `phase` (`planner`, `policy`, `registry`, or `tool`)
- `input`
- `output`
- `status` (`success`, `denied`, `error`, or `skipped`)
- `error`
- `timestamp`

The first implementation is `InMemoryTracer`. It has no disk persistence and no
external integration.

### Approval Gate

Approval requests use `ApprovalRequest`:

- `trace_id: str`
- `approved: bool`

Approval responses use `ApprovalResponse`:

- `status`: `success`, `denied`, or `error`
- `trace_id`
- `execution_state`
- `tool`
- `executed`
- `result`
- `reason`

Execution states are:

- `PROPOSED`
- `APPROVED`
- `EXECUTED`
- `REJECTED`
- `DENIED`
- `ERROR`

Approval invariants:

- approval requires an existing persisted proposal
- `approved=false` marks `REJECTED` and never executes
- `approved=true` reconstructs the persisted `PlannedAction`
- approval re-evaluates `PolicyEngine` with `dry_run=False`
- approval resolves the tool again through `ToolRegistry`
- approval validates the persisted payload again before `tool.run(...)`
- an already `EXECUTED` proposal is returned as-is and is not re-executed

## Verified Experimental Subsystem

Experimental proposal and staging modules still exist in isolated code and
`runtime_lab/`, but they are not part of the current stable Planner contract.

The current Planner returns only:

- `planned`
- `no_plan`

The request field `experimental_tool_generation` exists in `AgentRequest`, but
the current stable runtime does not use it to branch into a capability-gap flow.

Experimental generated tools are not auto-registered in the production
`ToolRegistry`.

## Verified Constraints and Limitations

- Planner output is typed as `PlannedAction` and runtime-validated
- `PlannedAction` is versioned and carries preconditions plus expected output
- `PolicyDecision` is strict and enum-backed
- `ToolContractArtifact` is mandatory for production tool registration
- Tool payload and output validation are explicit for registered tools
- Runtime returns structured execution-result artifacts with closed public
  statuses
- `dry_run` is structurally enforced by the runtime: policy is evaluated, the
  tool step is traced, and the production tool is not executed
- Policy is still largely name-based
- Tool metadata such as `read_only` and `risk_level` are not yet enforced by policy
- Production bootstrap still happens at module import time in `orchestrator.py`

## Explicitly Not Verified

The following must not be described as implemented production behavior:

- guaranteed availability of specific local model IDs
- Auto-extension of production registry
- Dynamic package installation
- Arbitrary shell execution
- Autonomous promotion from staging to production
- Multi-step agent execution
- Conversational memory

Those behaviors are either not implemented or only documented as future direction elsewhere.
