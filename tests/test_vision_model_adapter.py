import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from runtime_lab.llm_lab.model_adapter import (
    EKTOME_VISION_MODEL_ALIAS,
    EKTOME_VISION_MODEL_ID,
    _call_ollama_lab_model,
    call_model,
)


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"test-image"


class VisionModelAdapterTests(unittest.TestCase):
    def test_experimental_ui_can_import_the_shared_model_catalog(self):
        from runtime_lab.llm_lab_ui.backend.main import ALLOWED_LOCAL_MODELS, app

        self.assertIn("post", app.openapi()["paths"]["/rag/model-answer"])
        self.assertIn("qwen", ALLOWED_LOCAL_MODELS)
        self.assertIn(EKTOME_VISION_MODEL_ALIAS, ALLOWED_LOCAL_MODELS)
        self.assertIn(EKTOME_VISION_MODEL_ID, ALLOWED_LOCAL_MODELS)

    def test_missing_image_is_rejected_before_network_call(self) -> None:
        with patch("app.adapters.ollama.requests.get") as get:
            result = call_model(
                EKTOME_VISION_MODEL_ALIAS,
                "Describe la imagen",
                mode="ollama",
                timeout_ms=1000,
                image_path="/path/that/does/not/exist.png",
            )

        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_type, "invalid_input")
        get.assert_not_called()

    def test_invalid_image_content_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fake.png"
            path.write_bytes(b"not-an-image")

            result = call_model(
                EKTOME_VISION_MODEL_ALIAS,
                "Describe la imagen",
                mode="mock_success",
                timeout_ms=1000,
                image_path=path,
            )

        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_type, "invalid_input")

    def test_ollama_payload_contains_base64_image(self) -> None:
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"message": {"content": "Una imagen de prueba."}}

        with patch(
            "app.adapters.ollama._fetch_available_ollama_models",
            return_value={EKTOME_VISION_MODEL_ID},
        ), patch(
            "app.adapters.ollama.requests.post",
            return_value=response,
        ) as post:
            output = _call_ollama_lab_model(
                EKTOME_VISION_MODEL_ALIAS,
                "Describe la imagen",
                timeout_ms=1000,
                encoded_image=base64.b64encode(PNG_BYTES).decode("ascii"),
            )

        self.assertEqual(output, "Una imagen de prueba.")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], EKTOME_VISION_MODEL_ID)
        self.assertEqual(
            payload["messages"][1]["images"],
            [base64.b64encode(PNG_BYTES).decode("ascii")],
        )

    def test_text_only_payload_preserves_existing_contract(self) -> None:
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"message": {"content": "Respuesta textual."}}

        with patch(
            "app.adapters.ollama._fetch_available_ollama_models",
            return_value={"llama3.1:8b"},
        ), patch(
            "app.adapters.ollama.requests.post",
            return_value=response,
        ) as post:
            _call_ollama_lab_model(
                "llama3.1:8b",
                "Pregunta de texto",
                timeout_ms=1000,
            )

        user_message = post.call_args.kwargs["json"]["messages"][1]
        self.assertNotIn("images", user_message)


if __name__ == "__main__":
    unittest.main()
