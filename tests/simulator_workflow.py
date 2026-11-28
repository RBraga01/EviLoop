"""Drive the official simulator against the built app and capture its framebuffer."""
import argparse
import io
import json
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

import httpx
import uvicorn
from dotenv import load_dotenv
from PIL import Image

from notion_mock import NotionHTTPMock
from verified_loop.app import ROOT, create_app, notion_from_env

GLASSES = ROOT / "apps/glasses"


def wait_for(label, fn, seconds=35):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = fn()
            if value:
                return value
        except httpx.RequestError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Timed out: {label}")


def get_json(client, path):
    return client.get(path).raise_for_status().json()


class Simulator:
    def __init__(self, client, output, prefix):
        self.client = client
        self.output = output
        self.prefix = prefix

    def entries(self):
        return get_json(self.client, "/api/console")["entries"]

    def await_log(self, text, since=0, seconds=30):
        return wait_for(
            text,
            lambda: next(
                (e["id"] for e in self.entries() if e["id"] > since and text in e["message"]),
                None,
            ),
            seconds,
        )

    def gesture(self, name):
        self.client.post("/api/input", json={"action": name}).raise_for_status()

    def capture(self, name, previous=None, *, allow_blank=False):
        def framebuffer():
            data = self.client.get("/api/screenshot/glasses").raise_for_status().content
            image = Image.open(io.BytesIO(data))
            assert image.size == (576, 288) and image.mode == "RGBA", (image.size, image.mode)
            if not allow_blank and sum(1 for pixel in image.getchannel("A").get_flattened_data() if pixel) <= 100:
                return None
            if previous is not None and image.tobytes() == previous.tobytes():
                return None
            return data, image
        data, image = wait_for(name, framebuffer, seconds=6)
        (self.output / f"{self.prefix}-{name}.png").write_bytes(data)
        return image


def unused_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def simulator_path():
    return subprocess.check_output([
        "node", "-p",
        """require.resolve('@evenrealities/sim-' + process.platform + '-' + process.arch
        + '/bin/evenhub-simulator' + (process.platform === 'win32' ? '.exe' : ''))""",
    ], cwd=GLASSES, text=True).strip()


def advance_event_setup(sim, web):
    ready = sim.await_log("[verified-loop] ready")
    state = get_json(web, "/api/case")
    assert state["workflow_id"] == "event-setup"
    if state["step"]["id"] == "review-plan":
        plan = sim.capture("00a-review-plan")
        sim.gesture("click")
        ready = sim.await_log("screen CHECK_READY", ready)
        assert get_json(web, "/api/case")["step"]["id"] == "connect-feed"
        sim.capture("00b-connect-feed", plan)
        sim.gesture("click")
        ready = sim.await_log("screen CHECK_READY", ready)
    signal = get_json(web, "/api/case")
    assert signal["status"] == "CHECK_READY" and signal["step"]["id"] == "hdmi-signal"
    return ready


def drive(sim, web, mock):
    ready = advance_event_setup(sim, web)
    first = sim.capture("01-hdmi-check")
    sim.gesture("down")
    selected = sim.await_log("screen CHECK_READY", ready)
    second = sim.capture("02-fail-selected", first)
    assert first.tobytes() != second.tobytes()
    sim.gesture("click")
    if mock:
        pending = sim.await_log("screen SYNC_PENDING", selected)
        state = get_json(web, "/api/case")
        assert state["status"] == "SYNC_PENDING" and state["last_remote_sync_at"] is None
        sim.capture("03-pending-readback")
        mock.read_status = 200
        sim.gesture("click")
        selected = pending
    acknowledged = sim.await_log("screen WAITING_RESOLUTION", selected)
    state = get_json(web, "/api/case")
    assert state["status"] == "WAITING_RESOLUTION"
    assert state["remote_page_id"] and state["last_remote_sync_at"]
    confirmed = sim.capture("04-confirmed", second)
    sim.gesture("double_click")
    sim.await_log("exit request accepted", acknowledged, seconds=6)
    sim.capture("05-exit-request", confirmed, allow_blank=True)
    errors = [entry["message"] for entry in sim.entries() if entry.get("level") == "error"]
    assert not errors, errors
    return state


@contextmanager
def launch_simulator(app, output, prefix):
    if not (GLASSES / "dist/index.html").exists():
        raise RuntimeError("Build the frontend before running simulator verification")
    app_port, sim_port = unused_port(), unused_port()
    while app_port == sim_port:
        sim_port = unused_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=app_port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    web_url = f"http://127.0.0.1:{app_port}"
    try:
        with tempfile.TemporaryDirectory(prefix="verified-loop-sim-") as data:
            with httpx.Client(base_url=web_url) as web:
                wait_for("API", lambda: get_json(web, "/api/case"))
                with (Path(data) / "simulator-process.log").open("wb") as log:
                    process = subprocess.Popen([
                        simulator_path(), web_url, "--automation-port", str(sim_port),
                    ], cwd=data, stdout=log, stderr=subprocess.STDOUT)
                    try:
                        with httpx.Client(base_url=f"http://127.0.0.1:{sim_port}", timeout=4) as control:
                            wait_for("simulator ping", lambda: control.get("/api/ping").is_success)
                            simulator = Simulator(control, output, prefix)
                            try:
                                yield simulator, web
                            finally:
                                safe_entries = [
                                    entry for entry in simulator.entries()
                                    if str(entry.get("message", "")).startswith("[verified-loop]")
                                ]
                                (output / f"{prefix}-bridge.json").write_text(
                                    json.dumps(safe_entries, indent=2), encoding="utf-8",
                                )
                    finally:
                        if process.poll() is None:
                            process.terminate()
                            process.wait(timeout=10)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def run(output: Path, live: bool):
    output.mkdir(parents=True, exist_ok=True)
    prefix = "LIVE" if live else "MOCK-NOTION-official-simulator"
    if not (GLASSES / "dist/index.html").exists():
        raise RuntimeError("Build the frontend before running simulator verification")
    mock = None if live else NotionHTTPMock()
    if live:
        load_dotenv(ROOT / ".env")
    with tempfile.TemporaryDirectory(prefix="verified-loop-") as data:
        db = (output if live else Path(data)) / "cases.sqlite3"
        client = mock.client() if mock else None
        if mock:
            mock.read_status = 503
        app = create_app(db, mock.provider(client) if mock else None, use_environment=live)
        if live:
            access, access_client = notion_from_env()
            if not access or not access_client:
                raise RuntimeError("Live Notion credentials are missing")
            with access_client:
                access.check_access()
        try:
            with launch_simulator(app, output, prefix) as (simulator, web):
                state = drive(simulator, web, mock)
            with app.state.store.db() as connection:
                current = connection.execute("SELECT * FROM active_case").fetchone()
                failure = app.state.store.failure_record(connection, current)
                event = connection.execute(
                    "SELECT remote_ack FROM evidence WHERE event_id = ?", (str(failure.event_id),),
                ).fetchone()
                assert event["remote_ack"] == 1
            if live:
                provider, readback_client = notion_from_env()
                with readback_client:
                    assert provider.confirm_failure(UUID(state["remote_page_id"]), failure)
            else:
                assert mock.posts == 1
            report = {
                "external_api": "live" if live else "mock",
                "simulator": "official Even Hub 0.9.5",
                "framebuffer": "576x288 RGBA",
                "case_id": state["case_id"],
                "event_id": str(failure.event_id),
                "workflow_id": state["workflow_id"],
                "procedure_version": state["procedure_version"],
                "step_id": state["step"]["id"],
                "revision": state["revision"],
                "remote_page_id": state["remote_page_id"],
                "remote_readback": "page and evidence blocks confirmed",
                "confirmed_at": state["last_remote_sync_at"],
            }
            (output / f"{prefix}-readback.json").write_text(
                json.dumps(report, indent=2), encoding="utf-8",
            )
        finally:
            if client:
                client.close()
    print(json.dumps(report, indent=2))
    print("PASS: official simulator, Fail gesture, API workflow, readback state, and exit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live-notion", action="store_true", help="Writes to the configured dedicated Notion parent")
    args = parser.parse_args()
    run(args.output.resolve(), args.live_notion)
