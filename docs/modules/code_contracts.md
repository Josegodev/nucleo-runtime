# Runtime contracts

The public entry point is [the agent router](../../app/api/routes/agent.py). For a runnable example use the [offline demo](../../examples/demo_nucleo.py).

## AgentRequest and ExecutionContext

AgentRequest carries input, optional tool and payload, and execution options. Unknown top-level fields are rejected. The authentication dependency builds ExecutionContext from the configured profile and a fresh request ID. Request context can supply ordinary data. Roles and identity come from the authenticated context.

## Planner and PlannedAction

Planner returns a PlannedAction. A planned action identifies a registered candidate and validates its payload. A no-plan response stops the runtime before any invocation. In proposal mode, a rejected model response can fall back to explicit input or a matching deterministic rule.

## dry_run

With `dry_run=True`, AgentRuntime still checks policy and validates the tool input. It does not call tool.run. A successful preview reports `executed=false` and `execution_allowed=false`. The proposal-only path also stores the action and returns PROPOSED. A regular preview has no pending approval. Dry runs in assisted mode can still call a model.

## PolicyDecision

PolicyDecision uses PolicyDecisionValue with two allowed values, ALLOW and DENY. PolicyEngine checks authentication, tool name, registration, dry-run type, payload and role. An allowance requires all six entries in validated_fields. A denial may stop early. Both carry a reason. The runtime validates the decision again before it relies on it.

## ToolRegistry

ToolRegistry is the tool catalog. Planner and policy consult the registry to confirm availability. After permission is granted, AgentRuntime uses the same registry to resolve the selected tool by name. Registration rejects duplicate names and mismatched contract names. Each BaseTool validates input and output using the shared schema definitions.

## AgentResponse

AgentResponse contains five fields. The status is success, rejected or error. The result holds a preview, a validated tool output or optional diagnostics. The errors list is empty for success and required for other outcomes. A trace_id links the response to the run. The version is execution_result.v1. Approval has its own ApprovalResponse schema.

## Tracing

InMemoryTracer records planner, policy, registry and tool steps as the run progresses. An early rejection has fewer steps. Approval transitions are recorded separately. The runtime returns validated data in AgentResponse.result. The older ToolResult helper does not define the public response.
