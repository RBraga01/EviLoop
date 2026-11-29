from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, StringConstraints, UUID4


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChoiceView(BaseModel):
    id: str
    label: str
    voice_note: bool = False


class StepView(BaseModel):
    id: str
    title: str
    prompt: str
    prompt_without_voice: str | None = None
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
    step_number: int = Field(ge=1)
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


class WorkflowSummary(BaseModel):
    id: str
    name: str


class StartRun(BaseModel):
    run_id: UUID4
    workflow_id: str = Field(min_length=1, max_length=64)


class RunSummary(BaseModel):
    run_id: UUID
    workflow_name: str
    step_title: str
    step_number: int
    status: str
    updated_at: str


class Retry(BaseModel):
    case_id: UUID
    revision: int = Field(ge=0)
    procedure_version: str


class Decision(Retry):
    event_id: UUID
    confirmed_note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)] | None = None


class TranscriptionRequest(Retry):
    pcm_base64: str = Field(min_length=1, max_length=640000)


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
