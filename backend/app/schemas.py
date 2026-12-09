
from datetime import datetime
from typing import Any
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserRead(BaseModel):
    id: int
    email: EmailStr

    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"

from datetime import datetime
from pydantic import Field


class WorkflowCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    definition: dict = Field(default_factory=dict)


class WorkflowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    definition: dict | None = None
    is_active: bool | None = None


class WorkflowRead(BaseModel):
    id: int
    name: str
    description: str | None
    definition: dict
    is_active: bool
    webhook_id: str | None = None
    created_at: datetime
    updated_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class WorkflowRunRequest(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)


class StepRunRead(BaseModel):
    id: int
    workflow_run_id: int
    node_id: str
    node_type: str
    status: str
    input_data: dict[str, Any]
    output_data: dict[str, Any] | None
    error: str | None
    attempt: int
    duration_ms: int | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class WorkflowRunRead(BaseModel):
    id: int
    workflow_id: int
    status: str
    trigger_type: str
    input_data: dict[str, Any]
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    step_runs: list[StepRunRead] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class WebhookRotateResponse(BaseModel):
    webhook_id: str
    webhook_secret: str
