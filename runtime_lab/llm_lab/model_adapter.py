"""Model call adapters for llm_lab experiments.

Mocks and image loading live here. Ollama transport is shared with the runtime.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import requests

from app.adapters.ollama import OLLAMA_MODEL_ALIASES as RUNTIME_ALIASES
from app.adapters.ollama import MalformedResponseError, ModelNotAvailableError, call_ollama


AdapterMode = Literal["mock_success", "mock_errors", "ollama"]
EKTOME_VISION_MODEL_ALIAS = "ektome-qwen3-vl"
EKTOME_VISION_MODEL_ID = (
    "hf.co/mradermacher/"
    "Ektome-Qwen3-VL-8Bi-PristinelyUncensored-GGUF:Q4_K_M"
)
MAX_IMAGE_BYTES = 20 * 1024 * 1024
OLLAMA_MODEL_ALIASES = {
    **RUNTIME_ALIASES,
    EKTOME_VISION_MODEL_ALIAS: (EKTOME_VISION_MODEL_ID,),
    EKTOME_VISION_MODEL_ID: (EKTOME_VISION_MODEL_ID,),
}


@dataclass(frozen=True)
class ModelCall:
    model_id: str
    status: str
    output: str | None
    error_type: str | None
    error_message: str | None
    latency_ms: float


def call_model(
    model_id: str,
    prompt: str,
    *,
    mode: AdapterMode,
    timeout_ms: int,
    image_path: str | Path | None = None,
) -> ModelCall:
    start = time.perf_counter()
    try:
        encoded_image = _encode_image(image_path) if image_path is not None else None
        if mode == "mock_success":
            output = _mock_success(model_id, prompt)
        elif mode == "mock_errors":
            output = _mock_errors(model_id, prompt)
        elif mode == "ollama":
            output = _call_ollama_lab_model(
                model_id,
                prompt,
                timeout_ms=timeout_ms,
                encoded_image=encoded_image,
            )
        else:
            return _error(model_id, "unsupported_feature", f"Unsupported adapter mode: {mode}", start)
    except TimeoutError:
        return _error(model_id, "timeout", "Model call exceeded configured timeout.", start)
    except requests.exceptions.Timeout:
        return _error(model_id, "timeout", "Model call exceeded configured timeout.", start)
    except ModelNotAvailableError:
        return _error(model_id, "model_not_available", "Model is not available in llm_lab.", start)
    except MalformedResponseError:
        return _error(model_id, "malformed_response", "Model returned malformed response.", start)
    except InvalidImageError as exc:
        return _error(model_id, "invalid_input", str(exc), start)
    except requests.exceptions.ConnectionError:
        return _error(model_id, "model_not_available", "Local model endpoint is not available.", start)
    except requests.exceptions.HTTPError:
        return _error(model_id, "generation_failed", "Local model endpoint returned an HTTP error.", start)
    except requests.exceptions.RequestException:
        return _error(model_id, "generation_failed", "Local model request failed.", start)
    except Exception:
        return _error(model_id, "unknown_error", "Unexpected model adapter error.", start)

    latency_ms = round((time.perf_counter() - start) * 1000, 3)
    if output is None or not output.strip():
        return ModelCall(
            model_id=model_id,
            status="error",
            output=None,
            error_type="malformed_response",
            error_message="Model returned empty output.",
            latency_ms=latency_ms,
        )

    return ModelCall(
        model_id=model_id,
        status="success",
        output=output,
        error_type=None,
        error_message=None,
        latency_ms=latency_ms,
    )


class InvalidImageError(ValueError):
    pass


def _error(model_id: str, error_type: str, message: str, start: float) -> ModelCall:
    return ModelCall(
        model_id=model_id,
        status="error",
        output=None,
        error_type=error_type,
        error_message=message or "Unknown model call error.",
        latency_ms=round((time.perf_counter() - start) * 1000, 3),
    )


def _mock_success(model_id: str, prompt: str) -> str:
    if "FINAL RANKING" in prompt:
        labels = _labels_from_prompt(prompt)
        ordered = list(reversed(labels))
        ranking = "\n".join(f"{index}. {label}" for index, label in enumerate(ordered, start=1))
        return f"{model_id} review: responses were evaluated deterministically.\n\nFINAL RANKING:\n{ranking}"
    if "SYNTHESIZE_FINAL" in prompt:
        return f"{model_id} synthesis: deterministic final answer from stored stage artifacts."
    return f"{model_id} response: deterministic answer for prompt length {len(prompt)}."


def _mock_errors(model_id: str, prompt: str) -> str:
    if model_id.endswith("unavailable"):
        raise ModelNotAvailableError("Mock model is unavailable.")
    if model_id.endswith("empty"):
        return ""
    if "FINAL RANKING" in prompt and model_id.endswith("bad-ranking"):
        return "This review intentionally omits the required complete ranking."
    if "SYNTHESIZE_FINAL" in prompt and model_id.endswith("chairman-empty"):
        return ""
    return _mock_success(model_id, prompt)


def _labels_from_prompt(prompt: str) -> list[str]:
    import re

    labels = []
    for label in re.findall(r"Response [A-Z]", prompt):
        if label not in labels:
            labels.append(label)
    return labels


def _call_ollama_lab_model(
    model_id: str,
    prompt: str,
    *,
    timeout_ms: int,
    encoded_image: str | None = None,
) -> str:
    return call_ollama(
        EKTOME_VISION_MODEL_ID if model_id == EKTOME_VISION_MODEL_ALIAS else model_id,
        prompt,
        timeout_ms=timeout_ms,
        system_message=(
            "You are running inside runtime_lab/llm_lab. "
            "Answer only the current experiment prompt. "
            "Do not assume access to NUCLEO Runtime, tools, or policy."
        ),
        encoded_image=encoded_image,
    )


def _encode_image(image_path: str | Path) -> str:
    path = Path(image_path).expanduser()
    if not path.is_file():
        raise InvalidImageError(f"Image file does not exist: {path}")

    try:
        image_bytes = path.read_bytes()
    except OSError as exc:
        raise InvalidImageError(f"Image file could not be read: {path}") from exc

    if not image_bytes:
        raise InvalidImageError(f"Image file is empty: {path}")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise InvalidImageError(
            f"Image file exceeds the {MAX_IMAGE_BYTES // (1024 * 1024)} MB limit: {path}"
        )
    if not _is_supported_image(image_bytes):
        raise InvalidImageError("Image must contain valid JPEG, PNG, or WebP data.")

    return base64.b64encode(image_bytes).decode("ascii")


def _is_supported_image(image_bytes: bytes) -> bool:
    is_jpeg = image_bytes.startswith(b"\xff\xd8\xff")
    is_png = image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    is_webp = (
        len(image_bytes) >= 12
        and image_bytes.startswith(b"RIFF")
        and image_bytes[8:12] == b"WEBP"
    )
    return is_jpeg or is_png or is_webp
