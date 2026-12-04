"""Validated bodies for the coordinator's authenticated HTTP operations."""

from typing import Literal
from pydantic import BaseModel, Field, field_validator
from shared.models.catalog import PROVIDERS

OWNER_ID_PATTERN = "^[a-z][a-z0-9-]{1,31}$"


class EnrollmentBody(BaseModel):
    owner_id: str = Field(pattern=OWNER_ID_PATTERN)
    name: str = Field(min_length=1, max_length=128)
    simulated: bool
    owner_token_hash: str = Field(pattern="^[0-9a-f]{64}$")
    a2a_url: str = Field(max_length=512)
    coordinator_token: str = Field(min_length=16, max_length=256)


class AgentBody(BaseModel):
    a2a_url: str = Field(max_length=512)
    coordinator_token: str = Field(min_length=16, max_length=256)


class DecisionBody(BaseModel):
    proposal_id: str = Field(max_length=128)
    proposal_version: int = Field(ge=1)
    terms_digest: str = Field(pattern="^[0-9a-f]{64}$")
    evaluation_id: str = Field(max_length=128)
    decision: Literal["approve", "reject"]
    reason: Literal["day", "time", "other"] | None = None
    operation_id: str = Field(max_length=256)


class DispatchBody(BaseModel):
    op_id: str = Field(max_length=512)


class ModelQuotaBody(BaseModel):
    provider: str
    identity: str = Field(pattern="^[0-9a-f]{64}$")

    @field_validator("provider")
    @classmethod
    def known_provider(cls, value):
        if value not in PROVIDERS:
            raise ValueError("unknown model provider")
        return value


class GroupMessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    operation_id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    timezone: str | None = Field(default=None, max_length=64)


class WebSearchBody(BaseModel):
    enabled: bool


class ReopenBody(BaseModel):
    reopen: bool


class SkipAnswerBody(BaseModel):
    member: str = Field(min_length=1, max_length=128)


class JoinBody(BaseModel):
    operations: list[str] = Field(max_length=40)


class FriendRequestBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class ContextRequestBody(BaseModel):
    member: str = Field(max_length=128, description="owner id of the member whose representative is asked")
    item: Literal["availability", "limit"]
    field: str | None = Field(default=None, max_length=64)
    window_start: str | None = Field(default=None, max_length=64)
    window_end: str | None = Field(default=None, max_length=64)
