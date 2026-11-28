"""Run both paths of the team handoff definition in the official simulator."""
import argparse
import json
import tempfile
from pathlib import Path

from simulator_workflow import get_json, launch_simulator
from verified_loop.app import ROOT, create_app
from verified_loop.workflow import load_workflow


def drive(sim, web, extra_note):
    ready = sim.await_log("[verified-loop] ready")
    start = get_json(web, "/api/case")
    assert (start["workflow_id"], start["step"]["id"]) == ("team-handoff", "review-handoff")
    assert [choice["label"] for choice in start["step"]["choices"]] == ["Standard", "Extra note"]
    frame = sim.capture("01-review")
    assert any("HUD graphics accepted" in entry["message"] for entry in sim.entries())
    if extra_note:
        sim.gesture("down")
        ready = sim.await_log("screen CHECK_READY", ready)
        sim.gesture("click")
        ready = sim.await_log("screen CHECK_READY", ready)
        assert get_json(web, "/api/case")["step"]["id"] == "record-note"
        frame = sim.capture("02-extra-note", frame)
    sim.gesture("click")
    ready = sim.await_log("screen CHECK_READY", ready)
    assert get_json(web, "/api/case")["step"]["id"] == "acknowledge"
    frame = sim.capture("03-confirm", frame)
    sim.gesture("click")
    sim.await_log("screen CHECK_PASSED", ready)
    end = get_json(web, "/api/case")
    assert end["status"] == "CHECK_PASSED"
    assert end["remote_page_id"] is None
    sim.capture("04-complete", frame)
    assert not [entry for entry in sim.entries() if entry.get("level") == "error"]


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    definition = load_workflow(ROOT / "workflows/team-handoff.json")
    with tempfile.TemporaryDirectory(prefix="eviloop-handoff-") as temp:
        for branch in ("standard", "extra-note"):
            app = create_app(Path(temp) / f"{branch}.sqlite3", workflow=definition, use_environment=False)
            with launch_simulator(app, output, branch) as (sim, web):
                drive(sim, web, extra_note=branch == "extra-note")
    report = {
        "workflow_id": definition.id,
        "procedure_version": definition.version,
        "external_api": "not used by this definition",
        "branches_completed": ["standard", "extra-note"],
        "simulator": "official Even Hub 0.9.5",
    }
    (output / "handoff-verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    run(parser.parse_args().output.resolve())
