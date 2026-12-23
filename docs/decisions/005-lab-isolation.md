# ADR 005 — Keep the API independent of the experimental lab

**Status** — Implemented during packaging hardening, documented from the running code.

**Context** — The Dockerfile copies only the application. An earlier lazy import still requested a lab module on the first local generation. A successful health response missed this failure.

**Problem** — A developer checkout could perform a local call while an app-only deployment could not load its transport.

**Considered alternatives** — Include the whole lab, maintain two transports, or share only the installed-model lookup and Ollama chat transport.

**Decision** — Place the shared transport and response validation under app/adapters. ModelRouter owns provider routing. The lab owns mock modes, the experiment prompt, image loading and vision aliases. Its adapter imports the shared implementation. The separate code review path retains its stricter local model and source handling.

**Consequences** — The runtime and ordinary API imports work without the lab package. Lab scripts need the application package available in their checkout. The default approval data directory retains its existing relative path.

**Trade-offs** — Both callers depend on the same transport contract. Test both a minimal deployment and compatibility with the experimental UI. Host Ollama is outside a default container's loopback interface.

**Verification** — Run `python -m pytest -q tests/test_packaged_runtime.py tests/test_vision_model_adapter.py`. The packaged test imports a copy containing only app and exercises the local router with synthetic HTTP responses.

**Related code** — [Transport](../../app/adapters/ollama.py), [router](../../app/adapters/model_router.py), [lab adapter](../../runtime_lab/llm_lab/model_adapter.py), [image](../../Dockerfile).

**Related tests** — [Packaging](../../tests/test_packaged_runtime.py), [vision and UI](../../tests/test_vision_model_adapter.py).
