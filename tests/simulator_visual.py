"""Stress the production HUD layout with long workflow names and paginated external text."""
import argparse
import tempfile
from pathlib import Path

from fastapi.responses import JSONResponse
from notion_mock import PARENT
from simulator_workflow import current_run, launch_simulator
from test_gate3 import UnstableNotion
from test_resolution import SUPERVISOR
from verified_loop.app import DEFAULT_WORKFLOW, create_app
from verified_loop.notion import NotionProvider
from verified_loop.workflow import load_workflow

NAME = "Main Hall Emergency Lighting and Communications Readiness Review"
RESOLUTION = (
    "Replace the HDMI adapter and reconnect the cable. Check the connection at both ends of the monitor feed. "
    "Confirm the source setting and hold the cable steady while the image stabilizes. "
    "Leave the spare cable beside the equipment so the next shift can check it. "
    "Final check: confirm the picture holds for thirty seconds."
)


def capture(sim, name, previous=None):
    image = sim.capture(name, previous)
    bounds = image.getchannel("A").getbbox()
    assert bounds and bounds[0] >= 20 and bounds[2] <= 556 and bounds[3] <= 288, bounds
    return image


def verify(output):
    output.mkdir(parents=True, exist_ok=True)
    remote = UnstableNotion()
    workflow = load_workflow(DEFAULT_WORKFLOW)
    workflow.name = NAME
    workflow.steps["review-plan"].title = "Verify every console in the main production and overflow rooms"
    workflow.steps["review-plan"].prompt = (
        "Confirm each wireless link, confirm the room settings, and make sure the backup source is available."
    )

    with tempfile.TemporaryDirectory(prefix="eviloop-visual-") as data, remote.client() as client:
        app = create_app(Path(data) / "cases.sqlite3",
                         NotionProvider(client, PARENT, supervisor_ids={SUPERVISOR}, demo_roles=True),
                         workflow=workflow, use_environment=False)
        blocked = True

        @app.middleware("http")
        async def temporary_failure(request, call_next):
            nonlocal blocked
            if request.url.path == "/api/workflows" and blocked and not request.headers.get("user-agent", "").startswith("python-httpx"):
                blocked = False
                return JSONResponse({"detail": "test_only"}, status_code=503)
            return await call_next(request)

        with launch_simulator(app, output, "layout") as (sim, web):
            cursor = sim.await_log("[verified-loop] ready")

            def choose(gesture, status):
                nonlocal cursor
                sim.gesture(gesture)
                cursor = sim.await_log("screen " + status, cursor)

            capture(sim, "01-home")
            choose("down", "HOME")
            choose("click", "RESUME")
            capture(sim, "02-no-saved-work")
            choose("click", "HOME")
            choose("click", "OFFLINE")
            capture(sim, "03-connection-interrupted")
            choose("click", "WORKFLOWS")
            capture(sim, "04-long-workflow-name")
            choose("click", "CHECK_READY")
            capture(sim, "05-two-line-title-and-prompt")
            choose("click", "CHECK_READY")
            choose("click", "CHECK_READY")
            choose("down", "CHECK_READY")
            choose("click", "WAITING_RESOLUTION")
            remote.propose()
            remote.comments[0]["rich_text"][0]["plain_text"] = "Resolution: " + RESOLUTION
            choose("click", "RECHECK_REQUIRED")
            assert current_run(web)["resolution"]["summary"] == RESOLUTION
            page = capture(sim, "06-resolution-first-page")
            for number in range(2, 4):
                choose("click", "RECHECK_REQUIRED")
                page = capture(sim, f"0{5 + number}-resolution-page-{number}", page)
            choose("click", "RECHECK_REQUIRED")
            capture(sim, "09-recheck-before-close", page)
            assert remote.patches == 0
            choose("click", "CLOSED")
            capture(sim, "10-closed")

    print("PASS: 576 x 288 layout, long workflow and step, connection loss, and complete proposal pagination.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    verify(parser.parse_args().output.resolve())
