from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChoiceView(BaseModel):
    id: str
    label: str


class StepView(BaseModel):
    id: str
    title: str
    prompt: str
    recheck_prompt: str
    symbol: Literal["task", "signal"]
    choices: list[ChoiceView]
    assignment_role: str | None = None


class ResolutionView(BaseModel):
    summary: str
    origin: Literal["authorized_supervisor", "demo_supervisor"]


class Resolution(ResolutionView):
    reference_id: UUID = Field(validation_alias=AliasChoices("reference_id", "comment_id"))
    author_id: UUID
    created_at: datetime
    edited_at: datetime


class CaseView(BaseModel):
    case_id: UUID
    workflow_id: str
    workflow_name: str
    step: StepView
    procedure_version: str
    status: Literal[
        "CHECK_READY", "CHECK_PASSED", "SYNC_PENDING", "WAITING_RESOLUTION",
        "RECHECK_REQUIRED", "SYNC_PENDING_RECHECK", "SYNC_PENDING_CLOSE",
        "CLOSED", "STALE_VERSION_BLOCKED",
    ]
    revision: int
    opened_at: str
    updated_at: str
    remote_page_id: UUID | None
    last_remote_sync_at: str | None
    sync_issue: str | None
    resolution: ResolutionView | None = None


class Case(CaseView):
    resolution: Resolution | None = None


class Retry(BaseModel):
    case_id: UUID
    revision: int = Field(ge=0)
    procedure_version: str


class Decision(Retry):
    event_id: UUID


class Failure(BaseModel):
    case_id: UUID
    event_id: UUID
    procedure_version: str
    timestamp_utc: str
    step_id: str
    title: str
    decision_label: str = "Fail"
    workflow_id: str | None = None
    assigned_role: str | None = None


class RecheckRecord(BaseModel):
    event_id: UUID
    resolution_reference: UUID
    procedure_version: str
    timestamp_utc: str
    passed: bool
