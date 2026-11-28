"""Exercise a full verification loop with injected Notion faults in the official simulator."""
import argparse
import json
import tempfile
from pathlib import Path

from notion_mock import PARENT
from simulator_workflow import advance_event_setup, get_json, launch_simulator
from test_gate3 import UnstableNotion
from test_resolution import SUPERVISOR
from verified_loop.app import create_app
from verified_loop.notion import NotionProvider


def expect_state(sim, web, state, since):
    event = sim.await_log(f"screen {state}", since)
    assert get_json(web, "/api/case")["status"] == state
    return event


def retest(sim, ready, passed):
    sim.gesture("click")
    ready = sim.await_log("recheck choices ready", ready)
    if not passed:
        sim.gesture("down")
        ready = sim.await_log("screen RECHECK_REQUIRED", ready)
    sim.gesture("click")
    return ready


def first_session(sim, web, remote):
    ready = advance_event_setup(sim, web)
    initial = sim.capture("01-hdmi-check")
    assert any("HUD graphics accepted" in entry["message"] for entry in sim.entries())
    equipment = initial.getchannel("A").crop((384, 38, 552, 166))
    assert sum(pixel > 0 for pixel in equipment.get_flattened_data()) > 250
    sim.gesture("down")
    ready = expect_state(sim, web, "CHECK_READY", ready)
    sim.capture("02-select-fail", initial)
    sim.gesture("click")
    ready = expect_state(sim, web, "SYNC_PENDING", ready)
    sim.capture("03-failure-pending")

    remote.read_status = 200
    sim.gesture("click")
    ready = expect_state(sim, web, "WAITING_RESOLUTION", ready)
    remote.propose("bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaae")
    remote.comments[0]["created_by"]["id"] = str(PARENT)
    sim.gesture("click")
    ready = expect_state(sim, web, "WAITING_RESOLUTION", ready)
    assert get_json(web, "/api/case")["resolution"] is None
    assert remote.patches == 0
    waiting = sim.capture("04-unlisted-author-ignored")

    remote.propose()
    sim.gesture("click")
    ready = expect_state(sim, web, "RECHECK_REQUIRED", ready)
    resolution = sim.capture("05-authorized-resolution", waiting)
    ready = retest(sim, ready, passed=False)
    ready = expect_state(sim, web, "WAITING_RESOLUTION", ready)
    assert remote.patches == 1
    assert "Recheck: FAIL" in remote.block["rich_text"][0]["text"]["content"]
    sim.capture("06-recheck-fail-open", resolution)

    sim.gesture("click")
    ready = expect_state(sim, web, "WAITING_RESOLUTION", ready)
    remote.propose("bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaaf", "2026-11-28T18:01:00.000Z")
    sim.gesture("click")
    ready = expect_state(sim, web, "RECHECK_REQUIRED", ready)
    remote.drop_patch_reply = True
    ready = retest(sim, ready, passed=True)
    expect_state(sim, web, "SYNC_PENDING_CLOSE", ready)
    sim.capture("07-close-pending")


def second_session(sim, web, remote):
    ready = sim.await_log("[verified-loop] ready")
    assert get_json(web, "/api/case")["status"] == "SYNC_PENDING_CLOSE"
    pending = sim.capture("08-restored-pending")
    sim.gesture("click")
    closed = expect_state(sim, web, "CLOSED", ready)
    screenshot = sim.capture("09-closed", pending)
    assert remote.posts == 1 and remote.patches == 2
    assert remote.block["rich_text"][0]["text"]["content"].startswith("Status: Closed\nRecheck: PASS")
    sim.gesture("double_click")
    sim.await_log("exit request accepted", closed)
    sim.capture("10-native-exit", screenshot, allow_blank=True)


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    remote = UnstableNotion()
    remote.read_status = 503
    with tempfile.TemporaryDirectory(prefix="verified-loop-gate3-") as temp, remote.client() as client:
        db = Path(temp) / "cases.sqlite3"
        provider = NotionProvider(client, PARENT, supervisor_ids={SUPERVISOR}, demo_roles=True)
        app = create_app(db, provider, use_environment=False)
        with launch_simulator(app, output, "MOCK-G3-a") as (sim, web):
            first_session(sim, web, remote)
            assert not [entry for entry in sim.entries() if entry.get("level") == "error"]
        app = create_app(db, provider, use_environment=False)
        with launch_simulator(app, output, "MOCK-G3-b") as (sim, web):
            second_session(sim, web, remote)
            assert not [entry for entry in sim.entries() if entry.get("level") == "error"]

    print(json.dumps({
        "external_api": "mock with injected 503 and lost PATCH response",
        "simulator": "official Even Hub 0.9.5",
        "framebuffer": "576x288 RGBA",
        "steps": [
            "initial readback recovered", "unlisted author ignored", "failed recheck kept open",
            "fresh resolution accepted", "close remained pending", "pending survived API restart",
            "remote close reconciled without a duplicate write", "native exit accepted",
        ],
        "expected_write_counts": {"create": remote.posts, "recheck": remote.patches},
    }, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    run(parser.parse_args().output.resolve())
