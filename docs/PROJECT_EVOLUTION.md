# How NUCLEO learned to separate proposals from execution

An administrator asks for system information. By the time the request comes up for approval, the same person only has read access. Which permission should the runtime use?

NUCLEO checks the current role before calling the tool. Getting there required changes to the execution path, the data passed between modules and the way the runtime handles a second request.

## Milestones in the Git history

This is a retrospective based on the linked code changes. Dates follow the original Git author dates. The explanations describe what the changes made possible. They do not establish the author's intent or claim that today's tests passed on earlier versions.

### 9–18 April 2026 · Making the execution path visible

The [first tool pipeline](https://github.com/Josegodev/nucleo-runtime/commit/2ad90984892157f2d2dcbfb10837ac48af67c506) used a planner to select an action and a registry to find its implementation. The [first policy check](https://github.com/Josegodev/nucleo-runtime/commit/79a7466af8b16020badec2695a9dcaa0fbdbbc95) could stop execution before tool lookup. On the allowed path, the runtime still converted the result to text. The [structured response change](https://github.com/Josegodev/nucleo-runtime/commit/caee3cf0d252b7ee24f5797b9183656b66f1b04e) preserved the original output in `AgentResponse.result`, so callers could inspect fields directly.

### 25–28 April 2026 · Testing what actually ran

The early runtime called `tool.run` before choosing a dry-run status. That meant a preview could perform the very operation it described. The [dry-run and tracing change](https://github.com/Josegodev/nucleo-runtime/commit/a90a5239d855922367f10683e44e60e6333ff978) returned before invocation. Its regression test checked both the skipped trace step and the tool's call count of zero.

A separate [HTTP retry cache](https://github.com/Josegodev/nucleo-runtime/commit/396f22151a6eb53e3b9c0e239601a98d9a603b6a) let a caller reuse a response for the same identity and request key. It lives in memory and does not compare request bodies. Reusing a key for a different action can return an earlier response.

The [typed tool contracts](https://github.com/Josegodev/nucleo-runtime/commit/fc0bbd61df0def7f0980538d719265aaebcb5ffd) specified input and output shapes and restricted policy decisions to allow or deny. For example, `{"message":"hola"}` is valid JSON, but the echo tool requires a nonblank `text` field.

### 1 May 2026 · Reviewing the action the model proposed

The [approval gate](https://github.com/Josegodev/nucleo-runtime/commit/8398c06f3538b767dd558ba6caedb81a2bd727f4) saved a proposed action under a trace identifier. Approval loaded that plan and evaluated policy again. Asking the model to plan a second time could have produced a different action from the one the user reviewed.

The [planner prompt](https://github.com/Josegodev/nucleo-runtime/commit/18be482daa414326bc03a06dac00eb7515e46baf) drew argument schemas from the registry. The [proposal evaluation suite](https://github.com/Josegodev/nucleo-runtime/commit/a00e4cb2a79c718ccdbb363308f18dbab1e026a3) measured JSON validity, contract compliance and agreement with expected actions and arguments separately. A well-formed proposal can still select the wrong tool.

### 8 May 2026 · Giving policy the correct tool list

A runtime could receive a custom registry while its default policy engine still consulted the global registry. The [registry binding fix](https://github.com/Josegodev/nucleo-runtime/commit/6ba2ca8de105c75a3355d8593b792290493ae914) constructed the default policy engine with the runtime's registry. A regression test supplied an empty registry and checked that policy denied the requested tool.

## What the current version adds

These observations come from the current source and tests. They are separate from the dated milestones above.

- The [runtime](../app/runtime/orchestrator.py) also gives the default planner the same registry. An [allow decision](../app/policies/models.py) must report all six checks. The [contract tests](../tests/test_policy_tool_contract.py) cover missing checks and duplicate tool registrations.
- The [approval store](../app/services/approval/approval_store.py) records the proposer. The [approval tests](../tests/test_approval_gate.py) distinguish a failed write before invocation from a failed result write after the tool has run. In the latter case, repeating the action blindly could duplicate its effect.
- [Inventory tests](../tests/test_inventory_integration.py) exercise a separate guided workflow. The [source review service](../app/services/code_review.py) checks the selected file again before applying a confirmed edit. A file that changed after review requires a fresh proposal.

## Reproduce the permission change

After the [quick start](../README.md#quick-start), run these commands from the repository root.

```bash
python -B -m examples.demo_nucleo
python -m pytest -q tests runtime_lab/document_loader/tests
```

The [offline demonstration](../examples/demo_nucleo.py) uses a simulated model and the real policy engine. The final scenario keeps the same synthetic user ID, changes the role from administrator to reader and checks the recorded denial. The tool receives zero calls. The HTTP profiles have separate identities, so this exercise does not demonstrate live account revocation over HTTP.

The retry scenario checks one sequential replay of a saved result. The [approval design notes](decisions/004-approval.md) explain why a process crash between tool execution and persistence still requires investigation.

## Authorship

I started working on this project under my previous GitHub account, `@lince69p`, and now maintain it as [@Josegodev](https://github.com/Josegodev). Both accounts are mine. The history retains the original author names and dates for the commits carried over to this repository.
