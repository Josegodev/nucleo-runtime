"""Ollama transport shared by the runtime and optional experiments."""

import requests


OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
OLLAMA_MODEL_ALIASES = {
    "qwen": ("qwen2.5-coder:7b",),
    "qwen2.5-coder:7b": ("qwen2.5-coder:7b",),
    "mistral": ("mistral:latest", "mistral"),
    "mistral:latest": ("mistral:latest",),
    "llama3.1": ("llama3.1:8b",),
    "llama3.1:8b": ("llama3.1:8b",),
}


class ModelNotAvailableError(RuntimeError):
    pass


class MalformedResponseError(RuntimeError):
    pass


def call_ollama(
    model_id: str,
    prompt: str,
    *,
    timeout_ms: int,
    system_message: str,
    encoded_image: str | None = None,
) -> str:
    """Resolve an installed model and request one non-streaming response."""
    timeout_seconds = max(timeout_ms / 1000, 1)
    available_models = _fetch_available_ollama_models(timeout_seconds=timeout_seconds)
    ollama_model = _resolve_ollama_model(model_id, available_models)
    user_message = {"role": "user", "content": prompt}
    if encoded_image is not None:
        user_message["images"] = [encoded_image]

    messages = [{"role": "system", "content": system_message}, user_message]
    response = requests.post(
        OLLAMA_URL,
        json={"model": ollama_model, "messages": messages, "stream": False},
        timeout=timeout_seconds,
    )
    if response.status_code == 404:
        raise ModelNotAvailableError("Ollama model was not found.")
    response.raise_for_status()
    return _extract_ollama_answer(response)


def _resolve_ollama_model(model_id: str, available_models: set[str]) -> str:
    requested = model_id.strip()
    if requested in available_models:
        return requested

    for candidate in OLLAMA_MODEL_ALIASES.get(requested, ()):
        if candidate in available_models:
            return candidate

    raise ModelNotAvailableError(f"Ollama model is not installed or supported: {model_id}")


def _fetch_available_ollama_models(*, timeout_seconds: float) -> set[str]:
    response = requests.get(OLLAMA_TAGS_URL, timeout=timeout_seconds)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise MalformedResponseError("Ollama model list response was not valid JSON.") from exc

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise MalformedResponseError("Ollama model list response did not contain a models list.")

    return {
        item.get("name")
        for item in models
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def _extract_ollama_answer(response: requests.Response) -> str:
    try:
        payload = response.json()
    except ValueError as exc:
        raise MalformedResponseError("Ollama response was not valid JSON.") from exc

    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict):
        raise MalformedResponseError("Ollama response did not contain a message object.")

    content = message.get("content")
    if not isinstance(content, str):
        raise MalformedResponseError("Ollama response message did not contain string content.")

    return content.strip()
