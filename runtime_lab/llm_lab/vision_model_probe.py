"""Manual image-analysis probe for the isolated llm_lab Ollama adapter."""

from __future__ import annotations

import argparse
from pathlib import Path

from runtime_lab.llm_lab.model_adapter import (
    EKTOME_VISION_MODEL_ALIAS,
    call_model,
)


DEFAULT_PROMPT = "Describe esta imagen con detalle y responde en espanol."
DEFAULT_TIMEOUT_MS = 180000


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analyze one local image with the Ektome Qwen3-VL lab model."
    )
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--model", default=EKTOME_VISION_MODEL_ALIAS)
    parser.add_argument("--timeout-ms", type=int, default=DEFAULT_TIMEOUT_MS)
    args = parser.parse_args()

    result = call_model(
        args.model,
        args.prompt,
        mode="ollama",
        timeout_ms=args.timeout_ms,
        image_path=args.image,
    )
    if result.status != "success":
        print(f"ERROR [{result.error_type}]: {result.error_message}")
        return 1

    print(result.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
