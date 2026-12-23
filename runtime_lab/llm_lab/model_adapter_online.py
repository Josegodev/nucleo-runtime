import json

from app.domain.contracts.action_request import ActionRequest


def parse_llm_output(raw: str) -> ActionRequest:
    data = json.loads(raw)
    return ActionRequest.model_validate(data)
