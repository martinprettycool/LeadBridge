from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints, field_validator


class LeadCreatedEvent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    event_id: Annotated[str, StringConstraints(min_length=1)]
    event_type: Literal["lead.created"]
    lead_id: Annotated[str, StringConstraints(min_length=1)]
    name: Annotated[str, StringConstraints(min_length=1)]
    email: EmailStr
    message: Annotated[str, StringConstraints(min_length=1)]

    @field_validator("event_id", "lead_id")
    @classmethod
    def reject_surrounding_whitespace(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("must not have surrounding whitespace")
        return value

    @field_validator("name", "message")
    @classmethod
    def reject_whitespace_only(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must contain a non-whitespace character")
        return value
