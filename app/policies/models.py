from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PolicyDecisionValue(str, Enum):
    ALLOW = "allow"
    DENY = "deny"


class PolicyValidatedField(str, Enum):
    AUTHENTICATED_CONTEXT = "authenticated_context"
    TOOL_NAME = "tool_name"
    TOOL_REGISTERED = "tool_registered"
    PAYLOAD = "payload"
    DRY_RUN = "dry_run"
    ROLE = "role"


REQUIRED_ALLOW_VALIDATED_FIELDS = frozenset(
    {
        PolicyValidatedField.AUTHENTICATED_CONTEXT,
        PolicyValidatedField.TOOL_NAME,
        PolicyValidatedField.TOOL_REGISTERED,
        PolicyValidatedField.PAYLOAD,
        PolicyValidatedField.DRY_RUN,
        PolicyValidatedField.ROLE,
    }
)


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: PolicyDecisionValue
    reason: str = Field(min_length=1)
    validated_fields: list[PolicyValidatedField] = Field(min_length=1)
    version: Literal["policy_decision.v1"] = "policy_decision.v1"

    @model_validator(mode="after")
    def validate_allow_decision_contract(self) -> "PolicyDecision":
        if self.decision != PolicyDecisionValue.ALLOW:
            return self

        validated = set(self.validated_fields)
        missing = REQUIRED_ALLOW_VALIDATED_FIELDS - validated
        if missing:
            missing_values = ", ".join(sorted(field.value for field in missing))
            raise ValueError(
                f"allow decision missing required validated fields: {missing_values}"
            )

        return self
