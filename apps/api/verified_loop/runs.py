"""Open independent workflow executions without changing their case state machine."""
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Lock
from uuid import UUID

from .models import Case, RunSummary, WorkflowSummary
from .provider import WorkItemProvider
from .store import CaseStore
from .workflow import Conflict, WorkflowDefinition


class RunNotFound(Exception):
    pass


class Runs:
    def __init__(
        self, legacy_path: Path, provider: WorkItemProvider | None, definitions: list[WorkflowDefinition],
    ):
        self.legacy_path = legacy_path
        self.directory = legacy_path.with_suffix(".runs")
        self.provider = provider
        self.definitions = {item.id: item for item in definitions}
        if not definitions or len(self.definitions) != len(definitions):
            raise ValueError("Expected at least one workflow and unique workflow IDs")
        self.lock = Lock()
        self.stores: dict[UUID, CaseStore] = {}
        row = self.metadata(legacy_path)
        self.legacy_id = UUID(row["case_id"]) if row else None

    @staticmethod
    def metadata(path: Path) -> dict | None:
        if not path.is_file():
            return None
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='active_case'").fetchone():
                return None
            row = db.execute("SELECT * FROM active_case").fetchone()
            return dict(row) if row else None

    def workflows(self) -> list[WorkflowSummary]:
        return [WorkflowSummary(id=item.id, name=item.name) for item in
                sorted(self.definitions.values(), key=lambda definition: (definition.name, definition.id))]

    def start(self, run_id: UUID, workflow_id: str) -> Case:
        with self.lock:
            try:
                previous = self.load(run_id)
            except RunNotFound:
                definition = self.definitions.get(workflow_id)
                if definition is None:
                    raise RunNotFound("workflow_not_found") from None
                path = self.directory / f"{run_id}.sqlite3"
                previous = CaseStore(path, self.provider, definition, run_id=run_id)
                self.stores[run_id] = previous
            case = previous.get()
            if run_id == self.legacy_id or case.workflow_id != workflow_id:
                raise Conflict("run_id_already_used")
            return case

    def get(self, run_id: UUID) -> CaseStore:
        with self.lock:
            return self.load(run_id)

    def load(self, run_id: UUID) -> CaseStore:
        if run_id in self.stores:
            return self.stores[run_id]
        legacy = run_id == self.legacy_id
        path = self.legacy_path if legacy else self.directory / f"{run_id}.sqlite3"
        row = self.metadata(path)
        if not row or row["case_id"] != str(run_id):
            raise RunNotFound("run_not_found")
        if legacy:
            definition = self.definitions.get(row.get("workflow_id")) or next(
                (item for item in self.definitions.values()
                 if item.legacy and item.legacy.version == row["procedure_version"]),
                next(iter(self.definitions.values())),
            )
        else:
            definition = WorkflowDefinition.model_validate_json(row["run_definition"])
        store = CaseStore(path, self.provider, definition)
        self.stores[run_id] = store
        return store

    def list(self, unfinished: bool) -> list[RunSummary]:
        ids = []
        for path in self.directory.glob("*.sqlite3"):
            try:
                run_id = UUID(path.stem)
            except ValueError:
                continue
            row = self.metadata(path)
            if str(run_id) == path.stem and row and row["case_id"] == path.stem:
                ids.append(run_id)
        if self.legacy_id:
            ids.append(self.legacy_id)
        summaries = []
        for run_id in ids:
            case = self.get(run_id).get()
            if unfinished and case.status in {"CHECK_PASSED", "CLOSED"}:
                continue
            summaries.append(RunSummary(
                run_id=run_id, workflow_name=case.workflow_name,
                step_title=case.step.title, step_number=case.step_number,
                status=case.status, updated_at=case.updated_at,
            ))
        return sorted(summaries, key=lambda item: (item.updated_at, item.run_id), reverse=True)
