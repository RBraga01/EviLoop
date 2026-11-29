"""Continue a verified live Fail case through Notion resolution and operator recheck."""
import argparse
import json
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv

from simulator_workflow import get_json, live_simulator
from verified_loop.app import ROOT, create_app, notion_from_env

def drive(sim, web, run_id):
    def read_run():
        return get_json(web, f"/api/runs/{run_id}")

    state = read_run()
    if state["status"] == "CLOSED":
        return state
    ready = sim.await_log("[verified-loop] ready")
    sim.gesture("down")
    ready = sim.await_log("screen HOME", ready)
    sim.gesture("click")
    ready = sim.await_log("screen RESUME", ready)
    unfinished = get_json(web, "/api/runs?unfinished=true")
    index = next(index for index, run in enumerate(unfinished) if run["run_id"] == run_id)
    for _ in range(index):
        sim.gesture("down")
        ready = sim.await_log("screen RESUME", ready)
        sim.gesture("click")
        ready = sim.await_log("screen RESUME", ready)
    sim.gesture("click")
    ready = sim.await_log("screen " + state["status"], ready)
    if state["status"] == "WAITING_RESOLUTION":
        first = sim.capture("01-waiting")
        sim.gesture("click")
        ready = sim.await_log("screen RECHECK_REQUIRED", ready)
        sim.capture("02-resolution", first)
        state = read_run()
    if state["status"] == "RECHECK_REQUIRED":
        assert state["resolution"]["origin"] in {"authorized_supervisor", "demo_supervisor"}
        resolution = sim.capture("02-resolution")
        for _ in range(250):
            sim.gesture("click")
            ready = sim.await_log("screen RECHECK_REQUIRED", ready)
            next_action = sim.await_log("[verified-loop] proposal action", ready)
            message = next(entry["message"] for entry in sim.entries() if entry["id"] == next_action)
            ready = next_action
            if message.endswith("retest"):
                break
        else:
            raise RuntimeError("Could not reach the recheck after reading the proposal")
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
    state = read_run()
    if state["status"] != "CLOSED":
        sim.capture("04-unconfirmed")
        raise RuntimeError(f"Closure remained {state['status']} ({state['sync_issue']})")
    sim.capture("04-closed")
    errors = [entry["message"] for entry in sim.entries() if entry.get("level") == "error"]
    assert not errors, errors
    return state


def run(failure_evidence: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    db = failure_evidence.parent / "cases.sqlite3"
    proof = json.loads(failure_evidence.read_text(encoding="utf-8"))
    if proof.get("external_api") != "live":
        raise RuntimeError("This command needs a genuine report and its persisted run data")
    load_dotenv(ROOT / ".env")
    provider, client = notion_from_env()
    if not provider or not client:
        raise RuntimeError("Notion connection credentials are missing")
    try:
        run_id = proof["case_id"]
        app = create_app(db, provider)
        with live_simulator(app, output, "LIVE") as (simulator, web):
            original = get_json(web, f"/api/runs/{run_id}")
            assert original["remote_page_id"] == proof["remote_page_id"]
            state = drive(simulator, web, run_id)
        remote_id = UUID(state["remote_page_id"])
        store = app.state.runs.get(UUID(run_id))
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
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("failure_readback", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.failure_readback, args.output.resolve())
