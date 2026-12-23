# NUCLEO — A deterministic runtime for controlled AI tool execution

What happens if a user loses administrator privileges between an AI proposal and its approval?

NUCLEO loads the action the user reviewed, evaluates it against the current execution context and denies `system_info` before the tool runs. The [offline demo](examples/demo_nucleo.py) checks this with the real Python runtime, two synthetic role contexts for the same user and a simulated model provider.

**Python 3.12 · FastAPI · Pydantic · Linux** — This is a local engineering project. The policy checks and execution flow are deterministic for the same inputs and state. Model output, external data, identifiers and timestamps can vary.

[Explore the project history and design decisions](docs/PROJECT_EVOLUTION.md)

## Quick start

For a fresh checkout, use the directory name `NUCLEO` so the optional LOCALES desktop integration can find it.

```bash
git clone https://github.com/Josegodev/nucleo-runtime.git NUCLEO
cd NUCLEO
```

From the repository root, create a dedicated environment. On Linux, install Python 3.12 with its `venv` module first. Installation needs package access. The demo and ordinary tests run offline.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip check
python -m ruff check .
python -B -m examples.demo_nucleo
python -m pytest -q tests runtime_lab/document_loader/tests
```

[requirements.txt](requirements.txt) contains the API dependencies. [requirements-dev.txt](requirements-dev.txt) adds pytest and Ruff. The optional [agricultural data scripts](runtime_lab/recoleccion/scripts/) have a [separate requirements file](runtime_lab/recoleccion/requirements.txt).

## Offline demo

The demonstration uses temporary storage and does not require credentials, hardware acceleration, LOCALES or a running model. Any failed check produces a nonzero exit code.

| Scenario | What the program checks |
| --- | --- |
| A · Wrong argument | Valid JSON with `{"message":"hola"}` fails the echo contract. The fallback finds no matching rule and saves no action. |
| B · Correct argument | `{"text":"hola"}` passes the same validator. The runtime persists a `PROPOSED` action with zero tool calls. |
| Sequential approval retry | The first approval runs the real echo tool. The second returns the saved result. The provider call count stays unchanged. |
| Role change | An administrator proposes `system_info`. The same synthetic identity now has only the reader role. Policy denies approval and a guard verifies zero host queries. |

A JSON parser can accept both objects. The [echo payload](app/schemas/artifacts.py) requires a nonblank string named `text` and forbids extra fields. Even a contract-valid action can misunderstand a user's intent. The demo measures the behavior of the control flow, not model accuracy.

## Architecture

```mermaid
flowchart LR
    API[FastAPI] --> S[AgentService] --> R[AgentRuntime]
    R --> P[Planner]
    P -->|PlannedAction| R
    R --> E[PolicyEngine]
    E -->|PolicyDecision| R
    E -->|Checks membership| G[ToolRegistry]
    R -->|Resolves allowed tool| G
    R -->|Invokes and validates| T[Tool]
    R --> A[ApprovalStore]
    R --> O[AgentResponse or ApprovalResponse]
    R -. Optional .-> M[AugmentationService]
    L[Experimental lab] -. Uses shared transport .-> H[Ollama adapter]
    M --> B[ModelRouter] --> H
```

| Read in this order | Responsibility |
| --- | --- |
| [API](app/api/routes/agent.py) and [service](app/services/agent_service.py) | Build an authenticated context through a dependency and dispatch requests. The caller's JSON context cannot grant roles. |
| [Runtime](app/runtime/orchestrator.py) and [planner](app/runtime/planner.py) | Coordinate planning, policy, validation, invocation and responses. The planner selects a candidate from registered tools. |
| [Policy](app/policies/engine.py) and [decision](app/policies/models.py) | Check authentication, known name, registration, boolean dry run, payload and role. An allowance missing a check fails validation. |
| [Registry](app/tools/registry.py) and [base tool](app/tools/base.py) | Bind names to implementations and enforce declared input and output schemas. The default planner and policy share the runtime's registry. |
| [Approval store](app/services/approval/approval_store.py) and [tracer](app/runtime/tracing.py) | Store proposals and transitions as JSON. Keep ordinary planner, policy, registry and tool steps in memory. |

## Execution and policy

```mermaid
flowchart TD
    Q[Validated request] --> P[Select explicit tool or match a rule]
    P -->|No plan| Stop[Return rejection]
    P -->|Candidate| D{Policy allows?}
    D -->|No| Stop
    D -->|Yes| V[Resolve tool and validate input]
    V -->|Invalid| Stop
    V -->|Valid| Dry{Dry run?}
    Dry -->|Yes| Preview[Return preview without invocation]
    Dry -->|No| Exec[Run tool and validate output]
```

The general API has two paths. A direct, authenticated request without proposal options can execute an allowed tool with `dry_run: false`. A regular dry run previews the action. Only proposal mode persists an approvable plan and forces a dry run. The optional desktop inventory adds a separate session-bound approval protocol.

The default registry contains `echo`, `disk_info`, `system_info` and `project_inventory`. The first two accept a text value and an optional filesystem path respectively. `system_info` requires the admin role. Inventory lists bounded metadata under the configured project root. `GET /tools` exposes the contracts. Direct disk queries operate on the server filesystem. Keep this API on a trusted local machine.

## Model integration

```mermaid
flowchart LR
    Q[Proposal-only request] --> S[AugmentationService]
    S --> M[ModelRouter] --> B[Ollama or OpenAI]
    B --> V{JSON, catalog and payload valid?}
    V -->|No| F[Deterministic fallback]
    V -->|Yes| P[Planner]
    F --> P
    P --> D[Runtime policy check or no plan]
```

The provider returns `intent`, `suggested_action`, `arguments` and `confidence`. An explicit null action needs empty arguments. The [validator](app/runtime/augmentation_service.py) rejects malformed output, extra fields and unavailable tools. The fallback can still match a deterministic rule, such as a disk query.

For optional local inference, start Ollama on localhost port 11434 with an installed model. [Request aliases](app/schemas/requests.py) include `qwen`, `mistral` and the default `llama3.1:8b`. [The transport](app/adapters/ollama.py) resolves installed names such as `qwen2.5-coder:7b`. Use `options.backend="local"` for local calls only. The default `auto` mode can send prompts to OpenAI if a local call fails and `OPENAI_API_KEY` is set. Remote requests can incur charges. The optional `NUCLEO_OPENAI_FALLBACK_MODEL` overrides the remote fallback model.

## Human approval

```mermaid
stateDiagram-v2
    [*] --> PROPOSED
    PROPOSED --> REJECTED: Explicit rejection
    PROPOSED --> APPROVED: Owner confirms stored action
    APPROVED --> DENIED: Current policy denies
    APPROVED --> ERROR: Contract or execution failure
    APPROVED --> EXECUTED: Tool result validated and saved
    EXECUTED --> EXECUTED: Sequential replay of saved result
```

`POST /agent/approve` accepts a trace ID and an explicit boolean. The runtime claims the stored action, rechecks permission, resolves the tool and revalidates the arguments. There is no model call during approval. A record without an owner from an older checkout must be proposed again. See [ADR 004](docs/decisions/004-approval.md) for what happens if writing the result fails.

## Run the API

```bash
# From the activated environment. Generate a temporary reader key for this shell.
export NUCLEO_READER_KEY="$(python -I -c 'import secrets; print(secrets.token_hex(32))')"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

In a second terminal run `curl -fsS http://127.0.0.1:8000/health` or open [the API reference](http://127.0.0.1:8000/docs). The health endpoint checks the API process. To try the protected routes, pass a configured key in the `Authorization` header using the Bearer scheme. Set `NUCLEO_ADMIN_KEY` only if you need that profile. Missing or blank keys disable their profile. The keys must differ. Restart the server after changing them.

The Python process reads exported variables. Compose can load a private `.env` file based on [.env.example](.env.example). Never commit keys. Keep role keys separate from the desktop client's `NUCLEO_API_KEY`.

```bash
docker build -t nucleo-local .
docker run --rm -p 127.0.0.1:8080:8000 nucleo-local
# In another terminal
curl -fsS http://127.0.0.1:8080/health
```

The [image](Dockerfile) packages `app/` only. Its filesystem is temporary with this command. Localhost inside the container refers to that container. Health checks and offline tests require no model. Use the host process for local desktop integration.

## LOCALES integration

```mermaid
flowchart LR
    UI[LOCALES desktop] -->|Normal chat| C[LOCALES API]
    UI -->|Optional loopback HTTP| I[NUCLEO inventory routes]
    I --> A[AgentRuntime and ApprovalStore]
    UI -->|Select inventoried file| R[NUCLEO code review service]
    R --> P[Source policy and file validation]
    R -->|Analysis or replacement| O[Local Ollama]
    R --> D[Server-generated diff]
    D -->|Confirm or reject| UI
    UI -->|Explicit decision| G[Recheck scope, policy and current file]
    G -->|Valid approval| W[Backup and replace selected source]
```

[LOCALES](https://github.com/Josegodev/locales-ai) is a separate application. With compatible sibling checkouts, `locales-run` opens chat, `--nucleo` enables inventory and analysis, and `--nucleo --editar` enables supervised changes for an admin. The managed launcher sets `NUCLEO_TASKS_ENABLED=1`, a private `NUCLEO_CODE_SESSION` and the edit switch `NUCLEO_EDIT_ENABLED`. The [inventory](app/services/inventory.py) uses a deterministic planner. The [code review service](app/services/code_review.py) handles editing separately from the four registered agent tools.

Run `python -B -m examples.demo_locales` from LOCALES with both sibling environments installed. The demo uses real loopback HTTP, a temporary source tree, scripted decisions and a simulated Ollama transport. See the [inventory](docs/INVENTORY_V1.md) and [source review](docs/CODE_REVIEW_V1.md) guides in Spanish.

## Testing and model evaluation

[CI](.github/workflows/ci.yml) installs the pinned dependencies, imports the application, compiles Python modules, runs offline tests and the demo, and checks container health. The [lexical retrieval checks](runtime_lab/llm_lab/rag_nucleo_docs/smoke_test.py) rebuild a local Markdown index with `python -m runtime_lab.llm_lab.rag_nucleo_docs.smoke_test`. The [lab evaluator](runtime_lab/llm_lab/evals/README.md) is optional. Its default backend list includes an external provider. To explicitly select local inference with an installed model, run the following from the root.

```bash
python -m runtime_lab.llm_lab.evals.run_agent_proposal_evals --models qwen --backends local
```

The [runner](runtime_lab/llm_lab/evals/run_agent_proposal_evals.py) tracks parseable JSON, valid contracts, exact action and argument matches, fallback and latency. It averages the first four rates for its score. It excludes cases classified as provider-unavailable by message text. Inspect requested and actual models, availability and sample size before comparing runs. The candidate flag requires a scored case, at least 95% contract validity, at most 10% fallback and no critical failures. A high score cannot establish semantic correctness, tokens per second or human preference.

## Limits and next steps

- Use one worker and trusted storage. A lock coordinates one store instance. File replacement avoids partially written JSON during normal operation. It cannot guarantee exactly-once execution across crashes or processes.
- The HTTP profiles identify roles. People sharing a profile share its identity. The demo changes the roles of a stable synthetic user at the runtime boundary. There is no live identity directory.
- Generic approval records are stored in `runtime_lab/approvals/` relative to the working directory on first write. This data path does not load lab code. Treat prompts, results and traces as private. The generic HTTP retry cache and traces are process-local and unbounded.
- The runtime, optional integrations and laboratory have different evidence levels. See the [engineering notes and roadmap](docs/README.md) and [Spanish background](docs_esp/README.md).
