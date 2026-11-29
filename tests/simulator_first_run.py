"""Exercise the first-run journey using the official Even Hub SDK and simulator."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from simulator_workflow import current_run, enter_resume, enter_workflow, get_json, launch_simulator
from verified_loop.app import create_app


def enter_second_workflow(sim, web):
    ready = sim.await_log("[verified-loop] ready")
    home = sim.capture("01-home")
    assert get_json(web, "/api/runs") == []
    sim.gesture("click")
    ready = sim.await_log("screen WORKFLOWS", ready)
    first = sim.capture("02-catalogue", home)
    assert [item["id"] for item in get_json(web, "/api/workflows")] == ["event-setup", "team-handoff"]
    sim.gesture("down")
    ready = sim.await_log("screen WORKFLOWS", ready)
    sim.gesture("click")
    ready = sim.await_log("screen WORKFLOWS", ready)
    chosen = sim.capture("03-handoff-selected", first)
    sim.gesture("click")
    ready = sim.await_log("screen CHECK_READY", ready)
    state = current_run(web)
    assert (state["workflow_id"], state["step"]["id"]) == ("team-handoff", "review-handoff")
    sim.capture("04-work-started", chosen)
    sim.gesture("down")
    ready = sim.await_log("screen CHECK_READY", ready)
    sim.gesture("click")
    sim.await_log("screen CHECK_READY", ready)
    paused = current_run(web)
    assert paused["case_id"] == state["case_id"] and paused["step"]["id"] == "record-note"
    sim.capture("05-step-saved")
    return paused


def restart_and_complete(sim, web, paused):
    ready = sim.await_log("[verified-loop] ready")
    home = sim.capture("06-home-after-restart")
    assert len(get_json(web, "/api/runs?unfinished=true")) == 1
    ready = enter_resume(sim, "CHECK_READY", ready)
    assert current_run(web) == paused
    resumed = sim.capture("07-resumed-same-step", home)
    sim.gesture("click")
    ready = sim.await_log("screen CHECK_READY", ready)
    assert current_run(web)["step"]["id"] == "acknowledge"
    sim.gesture("click")
    ready = sim.await_log("screen CHECK_PASSED", ready)
    assert current_run(web)["case_id"] == paused["case_id"]
    complete = sim.capture("08-complete", resumed)
    assert get_json(web, "/api/runs?unfinished=true") == []
    sim.gesture("click")
    ready = sim.await_log("screen HOME", ready)
    sim.capture("09-home-again", complete)
    enter_workflow(sim, web, "team-handoff", ready)
    another = current_run(web)
    assert another["case_id"] != paused["case_id"] and another["step"]["id"] == "review-handoff"
    end = get_json(web, f"/api/runs/{paused['case_id']}")
    assert end["status"] == "CHECK_PASSED"


def verify(output):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="eviloop-first-run-") as data:
        db = Path(data) / "cases.sqlite3"
        with launch_simulator(create_app(db, use_environment=False), output, "sim-a") as (sim, web):
            paused = enter_second_workflow(sim, web)
            assert not [entry for entry in sim.entries() if entry.get("level") == "error"]
        with launch_simulator(create_app(db, use_environment=False), output, "sim-b") as (sim, web):
            restart_and_complete(sim, web, paused)
            assert not [entry for entry in sim.entries() if entry.get("level") == "error"]
    result = {
        "simulator": "official Even Hub Simulator 0.9.5",
        "integration": "none; local team-handoff workflow",
        "verified": [
            "Home, catalogue selection, explicit start",
            "Saved step and same run ID after simulator and backend restart",
            "Action, completion and return to Home",
            "New run of the same workflow has a different ID",
        ],
    }
    (output / "first-run.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    verify(parser.parse_args().output.resolve())
