import logging
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from threading import Lock
from time import time as epoch_seconds
from uuid import UUID, uuid4

from .models import Case, Decision, Failure, RecheckRecord, Resolution, Retry, utc_now
from .provider import IntegrationError, WorkItemProvider
from .workflow import Conflict, WorkflowDefinition, WorkflowEngine

log = logging.getLogger("uvicorn.error")


class CaseStore:
    def __init__(
        self, path: Path, provider: WorkItemProvider | None, workflow: WorkflowDefinition,
        *, run_id: UUID | None = None,
    ):
        self.engine = WorkflowEngine(workflow)
        self.path = path
        self.provider = provider
        self.lock = Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS active_case (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    case_id TEXT NOT NULL,
                    procedure_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0,
                    opened_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    remote_page_id TEXT,
                    last_remote_sync_at TEXT,
                    sync_issue TEXT,
                    create_started INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    event_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    actor_origin TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    procedure_version TEXT NOT NULL,
                    remote_ack INTEGER NOT NULL DEFAULT 0
                );
            """)
            self.add_column(db, "active_case", "resolution")
            self.add_column(db, "active_case", "resolution_after")
            self.add_column(db, "active_case", "retry_until")
            for column in ("workflow_id", "step_id", "exception_event_id", "run_definition"):
                self.add_column(db, "active_case", column)
            for column in ("remote_payload", "step_id", "exception_event_id", "recheck_record", "confirmed_note"):
                self.add_column(db, "evidence", column)
            definition = self.engine.definition
            now = utc_now()
            db.execute(
                """INSERT OR IGNORE INTO active_case
                   (singleton, case_id, procedure_version, status, opened_at, updated_at,
                    workflow_id, step_id, run_definition)
                   VALUES (1, ?, ?, 'CHECK_READY', ?, ?, ?, ?, ?)""",
                (str(run_id or uuid4()), definition.version, now, now, definition.id, definition.start,
                 definition.model_dump_json() if run_id else None),
            )

    @staticmethod
    def add_column(db, table: str, column: str) -> None:
        # Only called with the fixed table and column names above.
        columns = {item["name"] for item in db.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    def get(self) -> Case:
        with self.db() as db:
            row = dict(db.execute("SELECT * FROM active_case").fetchone())
            transitions = db.execute(
                """SELECT kind, step_id FROM evidence WHERE case_id = ?
                   AND (kind LIKE 'decision:%' OR kind = 'closed')""", (row["case_id"],),
            ).fetchall()
        row["step_number"] = self.engine.step_number(transitions)
        definition = self.engine.definition
        legacy_step = definition.legacy.step if definition.legacy else definition.start
        step_id = row["step_id"] or legacy_step
        if not self.engine.accepts(row["workflow_id"], row["procedure_version"], step_id):
            row["status"] = "STALE_VERSION_BLOCKED"
        row["workflow_id"] = row["workflow_id"] or definition.id
        row["workflow_name"] = definition.name
        row["step"] = self.engine.step_view(step_id if step_id in definition.steps else definition.start)
        if row["resolution"]:
            row["resolution"] = Resolution.model_validate_json(row["resolution"])
        return Case.model_validate(row)

    @staticmethod
    def replayed(db, action: Decision, kind: str, legacy_kind: str | None = None) -> bool:
        prior = db.execute("SELECT * FROM evidence WHERE event_id = ?", (str(action.event_id),)).fetchone()
        if prior is None:
            return False
        same_kind = prior["kind"] == kind or prior["step_id"] is None and prior["kind"] == legacy_kind
        if not same_kind or (prior["case_id"], prior["procedure_version"]) != (
            str(action.case_id), action.procedure_version,
        ):
            raise Conflict("event_id_already_used")
        return True

    def decide(self, action: Decision, choice_id: str) -> Case:
        kind = f"decision:{choice_id}"
        with self.lock:
            case = self.get()
            self.engine.validate_version(case, action)
            with self.db() as db:
                if self.replayed(db, action, kind, choice_id):
                    note = db.execute("SELECT confirmed_note FROM evidence WHERE event_id = ?",
                                      (str(action.event_id),)).fetchone()["confirmed_note"]
                    if note != action.confirmed_note:
                        raise Conflict("event_id_already_used")
                    return case
                self.engine.validate(case, action)
                choice = self.engine.decide(case, choice_id)
                if choice.voice_note != (action.confirmed_note is not None):
                    raise Conflict("confirmation_must_match_choice")
                transition = choice.transition
                status = {"advance": "CHECK_READY", "complete": "CHECK_PASSED", "exception": "SYNC_PENDING"}
                event_id = str(action.event_id)
                exception_id = event_id if transition.effect == "exception" else None
                now = utc_now()
                db.execute(
                    """INSERT INTO evidence (event_id, case_id, kind, actor_origin,
                       timestamp_utc, procedure_version, step_id, exception_event_id, confirmed_note)
                       VALUES (?, ?, ?, 'wearer_self_report', ?, ?, ?, ?, ?)""",
                    (event_id, str(case.case_id), kind, now, case.procedure_version, case.step.id, exception_id,
                     action.confirmed_note),
                )
                db.execute(
                    """UPDATE active_case SET status = ?, step_id = ?, exception_event_id = ?,
                       revision = revision + 1, updated_at = ? WHERE singleton = 1""",
                    (status[transition.effect], transition.target or case.step.id, exception_id, now),
                )
            return self.sync_failure() if exception_id else self.get()

    def retry(self, action: Retry) -> Case:
        with self.lock:
            case = self.get()
            self.engine.validate(case, action)
            if case.status == "SYNC_PENDING":
                return self.sync_failure()
            if case.status in {"SYNC_PENDING_RECHECK", "SYNC_PENDING_CLOSE"}:
                return self.sync_recheck(case)
            return case

    def failure_record(self, db, current) -> Failure:
        if current["exception_event_id"]:
            event = db.execute(
                "SELECT * FROM evidence WHERE case_id = ? AND event_id = ?",
                (current["case_id"], current["exception_event_id"]),
            ).fetchone()
        else:
            event = db.execute(
                "SELECT * FROM evidence WHERE case_id = ? AND kind = 'fail'",
                (current["case_id"],),
            ).fetchone()
        definition = self.engine.definition
        step_id = event["step_id"] or definition.legacy.step
        step = definition.steps[step_id]
        choice_id = event["kind"].removeprefix("decision:")
        choice = next(item for item in step.choices if item.id == choice_id)
        return Failure(
            **{key: event[key] for key in ("case_id", "event_id", "procedure_version", "timestamp_utc")},
            step_id=step_id, title=step.title, decision_label=choice.label,
            workflow_id=current["workflow_id"], assigned_role=step.exception.assigned_role,
        )

    def sync_failure(self) -> Case:
        with self.db() as db:
            current = db.execute("SELECT * FROM active_case").fetchone()
            failure = self.failure_record(db, current)
        try:
            provider = self.require_provider()
            remote_id = UUID(current["remote_page_id"]) if current["remote_page_id"] else None
            if remote_id is None:
                remote_id = provider.find_failure(failure)
                if remote_id is None:
                    if current["create_started"]:
                        raise IntegrationError("notion_create_unconfirmed")
                    with self.db() as db:
                        db.execute("UPDATE active_case SET create_started = 1 WHERE singleton = 1")
                    try:
                        remote_id = provider.create_failure(failure)
                    except IntegrationError as error:
                        if not error.ambiguous:
                            with self.db() as db:
                                db.execute("UPDATE active_case SET create_started = 0 WHERE singleton = 1")
                        raise
                with self.db() as db:
                    db.execute(
                        "UPDATE active_case SET remote_page_id = ? WHERE singleton = 1", (str(remote_id),)
                    )
            if not provider.confirm_failure(remote_id, failure):
                raise IntegrationError("notion_readback_mismatch")
        except IntegrationError as error:
            return self.set_issue(error)
        else:
            now = utc_now()
            with self.db() as db:
                db.execute(
                    """UPDATE active_case SET status = 'WAITING_RESOLUTION', sync_issue = NULL, retry_until = NULL,
                       revision = revision + 1, updated_at = ?, last_remote_sync_at = ?
                       WHERE singleton = 1""",
                    (now, now),
                )
                db.execute("UPDATE evidence SET remote_ack = 1 WHERE event_id = ?", (str(failure.event_id),))
            log.info("Failure confirmed by Notion page and block readback")
        return self.get()

    def require_provider(self) -> WorkItemProvider:
        if self.provider is None:
            raise IntegrationError("notion_not_configured")
        with self.db() as db:
            retry_until = db.execute("SELECT retry_until FROM active_case").fetchone()[0]
        if retry_until is not None and float(retry_until) > epoch_seconds():
            raise IntegrationError("notion_rate_limited")
        return self.provider

    def get_resolution(self, case: Case) -> Resolution | None:
        if case.remote_page_id is None:
            raise IntegrationError("notion_page_missing")
        with self.db() as db:
            watermark = db.execute("SELECT resolution_after FROM active_case").fetchone()[0]
        return self.require_provider().get_resolution(
            case.remote_page_id, datetime.fromisoformat(watermark) if watermark else None,
        )

    def set_issue(self, error: IntegrationError) -> Case:
        retry_until = epoch_seconds() + error.retry_after if error.retry_after is not None else None
        with self.db() as db:
            db.execute(
                """UPDATE active_case SET sync_issue = ?, updated_at = ?,
                   retry_until = COALESCE(?, retry_until) WHERE singleton = 1""",
                (error.code, utc_now(), retry_until),
            )
        log.info("Notion operation pending (%s)", error.code)
        return self.get()

    def observe_resolution(self, case: Case, updated: Resolution | None) -> Case:
        snapshot = updated.model_dump_json() if updated else None
        now = utc_now()
        with self.db() as db:
            if updated and updated != case.resolution:
                db.execute(
                    """INSERT INTO evidence (event_id, case_id, kind, actor_origin,
                       timestamp_utc, procedure_version, remote_ack, remote_payload, step_id, exception_event_id)
                       VALUES (?, ?, 'resolution_observed', 'integration_user', ?, ?, 1, ?, ?,
                               (SELECT exception_event_id FROM active_case))""",
                    (str(uuid4()), str(case.case_id), now, case.procedure_version, snapshot, case.step.id),
                )
            db.execute(
                """UPDATE active_case SET status = ?, resolution = ?,
                   revision = revision + ?, sync_issue = NULL, retry_until = NULL, updated_at = ?,
                   last_remote_sync_at = ? WHERE singleton = 1""",
                (
                    "RECHECK_REQUIRED" if updated else "WAITING_RESOLUTION",
                    snapshot, int(case.resolution != updated), now, now,
                ),
            )
        return self.get()

    def refresh(self, action: Retry) -> Case:
        with self.lock:
            case = self.get()
            self.engine.validate(case, action)
            if case.status not in {"WAITING_RESOLUTION", "RECHECK_REQUIRED"}:
                raise Conflict("resolution_refresh_unavailable")
            try:
                resolution = self.get_resolution(case)
            except IntegrationError as error:
                return self.set_issue(error)
            return self.observe_resolution(case, resolution)

    def recheck(self, action: Decision, passed: bool) -> Case:
        kind = "recheck_pass" if passed else "recheck_fail"
        with self.lock:
            case = self.get()
            self.engine.validate_version(case, action)
            with self.db() as db:
                if self.replayed(db, action, kind):
                    return case
                self.engine.validate(case, action)
                self.engine.allow_recheck(case)
                now = utc_now()
                record = RecheckRecord(
                    event_id=action.event_id, resolution_reference=case.resolution.reference_id,
                    procedure_version=case.procedure_version, timestamp_utc=now, passed=passed,
                )
                db.execute(
                    """INSERT INTO evidence (event_id, case_id, kind, actor_origin,
                       timestamp_utc, procedure_version, recheck_record, step_id, exception_event_id)
                       VALUES (?, ?, ?, 'wearer_self_report', ?, ?, ?, ?,
                               (SELECT exception_event_id FROM active_case))""",
                    (str(action.event_id), str(case.case_id), kind, now, case.procedure_version,
                     record.model_dump_json(), case.step.id),
                )
                db.execute(
                    """UPDATE active_case SET status = ?, revision = revision + 1,
                       sync_issue = NULL, updated_at = ? WHERE singleton = 1""",
                    ("SYNC_PENDING_CLOSE" if passed else "SYNC_PENDING_RECHECK", now),
                )
            return self.sync_recheck(self.get())

    def sync_recheck(self, case: Case) -> Case:
        assert case.resolution is not None and case.remote_page_id is not None
        with self.db() as db:
            current = db.execute("SELECT * FROM active_case").fetchone()
            parameters = (str(case.case_id), current["exception_event_id"])
            event = db.execute(
                """SELECT * FROM evidence WHERE case_id = ? AND exception_event_id IS ?
                   AND kind IN ('recheck_pass', 'recheck_fail') ORDER BY rowid DESC LIMIT 1""",
                parameters,
            ).fetchone()
            previous = db.execute(
                """SELECT remote_payload FROM evidence WHERE case_id = ? AND exception_event_id IS ?
                   AND remote_ack = 1 AND kind IN ('recheck_pass', 'recheck_fail') ORDER BY rowid DESC LIMIT 1""",
                parameters,
            ).fetchone()
            failure = self.failure_record(db, current)

        try:
            provider = self.require_provider()
            expected = event["remote_payload"]
            if expected is None:
                expected = provider.encode_recheck(RecheckRecord.model_validate_json(event["recheck_record"]))
                with self.db() as db:
                    db.execute("UPDATE evidence SET remote_payload = ? WHERE event_id = ?", (expected, event["event_id"]))
            block_id = provider.status_block(case.remote_page_id, failure)
            actual = provider.read_status(case.remote_page_id, block_id)
            if actual != expected:
                if actual != (previous["remote_payload"] if previous else provider.open_status):
                    raise IntegrationError("notion_status_conflict")
                current_resolution = self.get_resolution(case)
                if current_resolution != case.resolution:
                    return self.observe_resolution(case, current_resolution)
                provider.publish_recheck(block_id, expected)
                if provider.read_status(case.remote_page_id, block_id) != expected:
                    raise IntegrationError("notion_readback_mismatch")
        except IntegrationError as error:
            if error.code == "notion_procedure_changed":
                with self.db() as db:
                    db.execute(
                        """UPDATE active_case SET status = 'STALE_VERSION_BLOCKED', revision = revision + 1,
                           sync_issue = ?, updated_at = ? WHERE singleton = 1""",
                        (error.code, utc_now()),
                    )
                return self.get()
            return self.set_issue(error)

        passed = event["kind"] == "recheck_pass"
        transition = self.engine.verified_transition(case.step.id) if passed else None
        now = utc_now()
        with self.db() as db:
            db.execute(
                """UPDATE active_case SET status = ?, revision = revision + 1,
                   resolution = ?, resolution_after = ?, sync_issue = NULL, retry_until = NULL,
                   updated_at = ?, last_remote_sync_at = ? WHERE singleton = 1""",
                (
                    "CLOSED" if passed else "WAITING_RESOLUTION",
                    case.resolution.model_dump_json() if passed else None,
                    case.resolution.created_at.isoformat(), now, now,
                ),
            )
            db.execute("UPDATE evidence SET remote_ack = 1 WHERE event_id = ?", (event["event_id"],))
            if passed:
                db.execute(
                    """INSERT INTO evidence (event_id, case_id, kind, actor_origin,
                       timestamp_utc, procedure_version, remote_ack, remote_payload, step_id, exception_event_id)
                       VALUES (?, ?, 'closed', 'integration', ?, ?, 1, ?, ?, ?)""",
                    (str(uuid4()), str(case.case_id), now, case.procedure_version, event["event_id"],
                     case.step.id, current["exception_event_id"]),
                )
                if transition.target:
                    db.execute(
                        """UPDATE active_case SET status = 'CHECK_READY', step_id = ?, exception_event_id = NULL,
                           resolution = NULL, resolution_after = NULL, remote_page_id = NULL, create_started = 0
                           WHERE singleton = 1""",
                        (transition.target,),
                    )
        log.info("Recheck confirmed by Notion status block readback")
        return self.get()
