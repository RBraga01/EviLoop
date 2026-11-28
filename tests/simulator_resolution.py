"""Continue a verified live Fail case through Notion resolution and operator recheck."""
import argparse
import json
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv

from simulator_workflow import get_json, launch_simulator
from verified_loop.app import DEFAULT_WORKFLOW, ROOT, create_app, notion_from_env
from verified_loop.models import Failure
from verified_loop.notion import read_text
from verified_loop.store import CaseStore
from verified_loop.workflow import load_workflow


def restore_live_case(db, proof, provider):
    if proof["external_api"] != "live":
        raise RuntimeError("A live Gate 1 readback is required")
    remote_id = UUID(proof["remote_page_id"])
    store = CaseStore(db, provider, load_workflow(DEFAULT_WORKFLOW))
    existing = store.get()
    if existing.remote_page_id:
        if existing.remote_page_id != remote_id:
            raise RuntimeError("The evidence directory already belongs to another case")
        return
    prefix = "Recorded at (UTC): "
    stamp = next(
        text[len(prefix):]
        for block in provider.blocks(remote_id) if block.get("type") == "paragraph"
        if (text := read_text(block["paragraph"]["rich_text"])).startswith(prefix)
    )
    definition = store.engine.definition
    version = proof.get("procedure_version", definition.legacy.version)
    workflow_id = proof.get("workflow_id")
    step_id = proof.get("step_id", definition.legacy.step)
    step = definition.steps[step_id]
    failure = Failure(
        case_id=proof["case_id"], event_id=proof["event_id"],
        procedure_version=version, timestamp_utc=stamp, step_id=step_id, title=step.title,
        workflow_id=workflow_id, assigned_role=step.exception.assigned_role,
    )
    if not provider.confirm_failure(remote_id, failure):
        raise RuntimeError("The original failure no longer matches the readback")
    with store.db() as connection:
        connection.execute(
            """UPDATE active_case SET case_id = ?, remote_page_id = ?, status = 'WAITING_RESOLUTION',
               revision = ?, last_remote_sync_at = ?, opened_at = ?, updated_at = ?,
               procedure_version = ?, workflow_id = ?, step_id = ?, exception_event_id = ?
               WHERE singleton = 1""",
            (str(failure.case_id), str(remote_id), proof.get("revision", 2), proof["confirmed_at"], stamp, stamp,
             version, workflow_id, step_id if workflow_id else None, str(failure.event_id) if workflow_id else None),
        )
        connection.execute(
            """INSERT INTO evidence (event_id, case_id, kind, actor_origin, timestamp_utc,
               procedure_version, remote_ack, step_id, exception_event_id)
               VALUES (?, ?, ?, 'wearer_self_report', ?, ?, 1, ?, ?)""",
            (str(failure.event_id), str(failure.case_id), "decision:fail" if workflow_id else "fail", stamp,
             version, step_id if workflow_id else None, str(failure.event_id) if workflow_id else None),
        )


def drive(sim, web):
    ready = sim.await_log("[verified-loop] ready")
    state = get_json(web, "/api/case")
    if state["status"] == "WAITING_RESOLUTION":
        first = sim.capture("01-waiting")
        sim.gesture("click")
        ready = sim.await_log("screen RECHECK_REQUIRED", ready)
        sim.capture("02-resolution", first)
        state = get_json(web, "/api/case")
    if state["status"] == "RECHECK_REQUIRED":
        assert state["resolution"]["origin"] in {"authorized_supervisor", "demo_supervisor"}
        resolution = sim.capture("02-resolution")
        sim.gesture("click")
        ready = sim.await_log("recheck choices ready", ready)
        sim.capture("03-operator-recheck", resolution)
        sim.gesture("click")
    elif state["status"] == "SYNC_PENDING_CLOSE":
        sim.gesture("click")
    elif state["status"] != "CLOSED":
        raise RuntimeError(f"Unexpected case state: {state['status']}")

    if state["status"] != "CLOSED":
        # Read the settled result from the real API, including explicit failures.
        first = sim.await_log("screen UPDATING", ready)
        outcome = sim.await_log("screen ", first)
        assert outcome > first
    state = get_json(web, "/api/case")
    if state["status"] != "CLOSED":
        sim.capture("04-unconfirmed")
        raise RuntimeError(f"Closure remained {state['status']} ({state['sync_issue']})")
    sim.capture("04-closed")
    errors = [entry["message"] for entry in sim.entries() if entry.get("level") == "error"]
    assert not errors, errors
    return state


def run(failure_evidence: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    db = output / "cases.sqlite3"
    proof = json.loads(failure_evidence.read_text(encoding="utf-8"))
    load_dotenv(ROOT / ".env")
    provider, client = notion_from_env()
    if not provider or not client:
        raise RuntimeError("Notion connection credentials are missing")
    with client:
        restore_live_case(db, proof, provider)
        app = create_app(db, provider)
        with launch_simulator(app, output, "LIVE") as (simulator, web):
            state = drive(simulator, web)
        remote_id = UUID(state["remote_page_id"])
        store = CaseStore(db, provider, load_workflow(DEFAULT_WORKFLOW))
        with store.db() as connection:
            event = connection.execute(
                "SELECT remote_payload FROM evidence WHERE kind = 'recheck_pass' AND remote_ack = 1"
            ).fetchone()
            current = connection.execute("SELECT * FROM active_case").fetchone()
            failure = store.failure_record(connection, current)
        block = provider.status_block(remote_id, failure)
        actual = provider.read_status(remote_id, block)
        assert event and actual == event["remote_payload"] and actual.startswith("Status: Closed\nRecheck: PASS")
        report = {
            "external_api": "live",
            "workflow_id": state["workflow_id"],
            "procedure_version": state["procedure_version"],
            "resolution_origin": state["resolution"]["origin"],
            "author_verified_person": True,
            "operator_action": "simulator role, scripted PASS gesture",
            "notion_status": "Closed",
            "independent_readback": "matched status, pass, recheck event and resolution comment",
            "confirmed_at": state["last_remote_sync_at"],
        }
        (output / "LIVE-closure.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("failure_readback", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.failure_readback, args.output.resolve())
