"""Configuration and transition rules for EviLoop runs."""
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .models import Case, Retry, StepView

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Conflict(Exception):
    pass


class DefinitionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Transition(DefinitionModel):
    effect: Literal["advance", "complete", "exception"]
    target: Identifier | None = None

    @model_validator(mode="after")
    def validate_target(self):
        if (self.effect == "advance") != (self.target is not None):
            raise ValueError("advance must have a target and other effects must omit it")
        return self


class Choice(DefinitionModel):
    id: Identifier
    label: Label
    transition: Transition
    voice_note: bool = False


class ExceptionRule(DefinitionModel):
    assigned_role: Label
    verified: Transition

    @model_validator(mode="after")
    def validate_verified_result(self):
        if self.verified.effect == "exception":
            raise ValueError("a verified exception must advance or complete")
        return self


class Step(DefinitionModel):
    title: Label
    prompt: Prompt
    prompt_without_voice: Prompt | None = None
    recheck_prompt: Prompt | None = None
    symbol: Literal["task", "signal"] = "task"
    choices: list[Choice] = Field(min_length=1, max_length=2)
    exception: ExceptionRule | None = None

    @model_validator(mode="after")
    def validate_choices(self):
        if len({choice.id for choice in self.choices}) != len(self.choices):
            raise ValueError("choice IDs must be unique within a step")
        voice_choices = [choice for choice in self.choices if choice.voice_note]
        if voice_choices and (len(voice_choices) != 1 or len(self.choices) == 1
                              or voice_choices[0].transition.effect == "exception"):
            raise ValueError("a voice choice must advance or complete, with a non-voice alternative")
        if any(choice.transition.effect == "exception" for choice in self.choices) != bool(self.exception):
            raise ValueError("exception choices must have a matching exception rule")
        return self

    def destinations(self) -> list[Transition]:
        transitions = [choice.transition for choice in self.choices if choice.transition.effect != "exception"]
        if self.exception:
            transitions.append(self.exception.verified)
        return transitions


class LegacyEntry(DefinitionModel):
    version: Identifier
    step: Identifier


class WorkflowDefinition(DefinitionModel):
    id: Identifier
    name: Label
    version: Identifier
    start: Identifier
    steps: dict[Identifier, Step] = Field(min_length=1)
    legacy: LegacyEntry | None = None

    @model_validator(mode="after")
    def validate_graph(self):
        if self.start not in self.steps or (self.legacy and self.legacy.step not in self.steps):
            raise ValueError("unknown entry step")
        if self.legacy and self.legacy.version == self.version:
            raise ValueError("legacy procedure version must differ from the current version")

        graph = {key: step.destinations() for key, step in self.steps.items()}
        for transitions in graph.values():
            if any(item.target and item.target not in graph for item in transitions):
                raise ValueError("unknown transition target")

        visited = set()
        remaining = [self.start]
        while remaining:
            key = remaining.pop()
            if key not in visited:
                visited.add(key)
                remaining.extend(item.target for item in graph[key] if item.target)
        if visited != set(graph):
            raise ValueError("workflow contains unreachable steps")

        completing = {key for key, items in graph.items() if any(item.effect == "complete" for item in items)}
        while True:
            upstream = {key for key, items in graph.items() if any(item.target in completing for item in items)}
            available = completing | upstream
            if completing == available:
                break
            completing = available
        if completing != set(graph):
            raise ValueError("each step must have a path to completion")
        return self


def load_workflow(path: Path) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate_json(path.read_text(encoding="utf-8"))


class WorkflowEngine:
    def __init__(self, definition: WorkflowDefinition):
        self.definition = definition

    def step_view(self, step_id: str) -> StepView:
        step = self.definition.steps[step_id]
        return StepView(
            id=step_id, title=step.title, prompt=step.prompt, prompt_without_voice=step.prompt_without_voice,
            recheck_prompt=step.recheck_prompt or step.prompt, symbol=step.symbol,
            choices=[{"id": choice.id, "label": choice.label, "voice_note": choice.voice_note} for choice in step.choices],
            assignment_role=step.exception.assigned_role if step.exception else None,
        )

    def step_number(self, history) -> int:
        advances = 0
        for kind, step_id in history:
            step = self.definition.steps.get(step_id)
            if step is None:
                continue
            if kind == "closed":
                transition = step.exception.verified if step.exception else None
            else:
                choice_id = kind.removeprefix("decision:")
                transition = next((choice.transition for choice in step.choices if choice.id == choice_id), None)
            if transition and transition.effect == "advance":
                advances += 1
        return advances + 1

    def accepts(self, workflow_id: str | None, version: str, step_id: str) -> bool:
        legacy = self.definition.legacy
        return (
            workflow_id == self.definition.id and version == self.definition.version and step_id in self.definition.steps
            or workflow_id is None and legacy is not None and version == legacy.version and step_id == legacy.step
        )

    @staticmethod
    def validate_version(case: Case, action: Retry) -> None:
        if case.status == "STALE_VERSION_BLOCKED" or action.procedure_version != case.procedure_version:
            raise Conflict("procedure_version_changed")

    def validate(self, case: Case, action: Retry) -> None:
        self.validate_version(case, action)
        if action.case_id != case.case_id or action.revision != case.revision:
            raise Conflict("case_changed")

    def decide(self, case: Case, choice_id: str) -> Choice:
        if case.status != "CHECK_READY":
            raise Conflict("decision_already_recorded")
        for choice in self.definition.steps[case.step.id].choices:
            if choice.id == choice_id:
                return choice
        raise Conflict("choice_not_available")

    @staticmethod
    def allow_recheck(case: Case) -> None:
        if case.status != "RECHECK_REQUIRED" or case.resolution is None:
            raise Conflict("resolution_required")

    def verified_transition(self, step_id: str) -> Transition:
        rule = self.definition.steps[step_id].exception
        if rule is None:
            raise Conflict("resolution_required")
        return rule.verified
