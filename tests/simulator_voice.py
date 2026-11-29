"""Run voice review in the official simulator with explicit test PCM and a real local STT model."""
import argparse
import base64
import json
import re
import tempfile
import wave
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi.responses import HTMLResponse, Response
from simulator_workflow import GLASSES, current_run, enter_workflow, launch_simulator
from test_voice import stored_notes
from verified_loop.app import create_app
from verified_loop.speech import SpeechRecognizer


def test_frontend(app, audio):
    payload = json.dumps(base64.b64encode(audio).decode())
    injection = """
    <script>
      const pcm = Uint8Array.from(atob(AUDIO), character => character.charCodeAt(0));
      const info = console.info.bind(console);
      let recordings = 0;
      window.addEventListener("evenHubEvent", event => {
        if (event.detail?.audioEvent && !event.detail.eviFixture) event.stopImmediatePropagation();
      }, true);
      console.info = (...args) => {
        info(...args);
        if (args[0] !== "[verified-loop] screen VOICE_RECORDING" || ++recordings === 1) return;
        // Test-only frames drive the same typed SDK events used by the microphone.
        for (let offset = 0; offset < pcm.length; offset += 8192) {
          window.dispatchEvent(new CustomEvent("evenHubEvent", { detail: {
            eviFixture: true,
            audioEvent: { source: "glasses", audioPcm: pcm.subarray(offset, offset + 8192) },
          }}));
        }
        info("[verified-loop] test PCM delivered");
      };
    </script>
    """.replace("AUDIO", payload)
    html = (GLASSES / "dist/index.html").read_text(encoding="utf-8").replace("<head>", "<head>" + injection)
    script_name = re.search(r'src="./(assets/[^"]+\.js)"', html).group(1)
    source = (GLASSES / "dist" / script_name).read_text(encoding="utf-8")
    # With injected PCM there is no actual device stream to acknowledge close.
    # Keep invoking the simulator's command, but simulate its close acknowledgement for this fixture.
    source, count = re.subn(r'(\w+\.audioControl\(!1,\w+\.Glasses\))',
                            r'\1.then(()=>true)', source)
    assert count == 1, "The microphone command in the test fixture has changed"

    @app.middleware("http")
    async def fixture_page(request, call_next):
        if request.method == "GET" and request.url.path == "/":
            return HTMLResponse(html)
        if request.method == "GET" and request.url.path == "/" + script_name:
            return Response(source, media_type="text/javascript")
        return await call_next(request)


def verify(output, fixture, model):
    output.mkdir(parents=True, exist_ok=True)
    with wave.open(str(fixture), "rb") as input_file:
        assert (input_file.getframerate(), input_file.getnchannels(), input_file.getsampwidth()) == (16000, 1, 2)
        audio = input_file.readframes(input_file.getnframes())
    speech = SpeechRecognizer(model)
    transcript = speech.transcribe(audio)
    assert "next shift" in transcript and "cable" in transcript, transcript

    with tempfile.TemporaryDirectory(prefix="eviloop-stt-") as data:
        app = create_app(Path(data) / "cases.sqlite3", use_environment=False)
        app_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def lifespan(application):
            async with app_lifespan(application):
                application.state.speech = speech
                yield

        app.router.lifespan_context = lifespan
        test_frontend(app, audio)
        with launch_simulator(app, output, "voice") as (sim, web):
            cursor = enter_workflow(sim, web, "team-handoff")
            sim.capture("01-handoff")
            sim.gesture("down")
            cursor = sim.await_log("screen CHECK_READY", cursor)
            sim.gesture("click")
            cursor = sim.await_log("screen CHECK_READY", cursor)
            run = current_run(web)
            assert run["step"]["id"] == "record-note"
            sim.capture("02-note-choice")

            def choose(gesture, status):
                nonlocal cursor
                sim.gesture(gesture)
                try:
                    cursor = sim.await_log("screen " + status, cursor, seconds=8)
                except RuntimeError:
                    sim.capture("unexpected-screen")
                    raise

            choose("click", "VOICE_RECORDING")
            sim.capture("03-recording")
            choose("click", "VOICE_ERROR")
            sim.capture("04-no-audio")
            choose("click", "VOICE_RECORDING")
            sim.await_log("test PCM delivered", cursor)
            choose("click", "VOICE_REVIEW")
            sim.capture("05-review")
            assert not stored_notes(app, run) and current_run(web) == run
            choose("down", "VOICE_REVIEW")
            choose("down", "VOICE_REVIEW")
            choose("click", "CHECK_READY")
            sim.capture("06-cancel-return")
            assert not stored_notes(app, run) and current_run(web) == run

            choose("click", "VOICE_RECORDING")
            sim.await_log("test PCM delivered", cursor)
            choose("click", "VOICE_REVIEW")
            sim.capture("07-review-again")
            choose("click", "CHECK_READY")
            sim.capture("08-after-confirm")
            assert [row[0] for row in stored_notes(app, run)] == [transcript]
            assert current_run(web)["step"]["id"] == "acknowledge"
            choose("click", "CHECK_PASSED")
            sim.capture("09-complete")
            choose("click", "HOME")
            sim.capture("10-home")
            assert not [e for e in sim.entries() if e.get("level") == "error"]

    print(json.dumps({"simulator": "official Even Hub 0.9.5", "input": "synthetic SDK PCM and simulated stop acknowledgement",
                      "recognizer": "local Vosk", "checks": ["no audio", "retry", "review",
                                           "cancel leaves no note", "confirm persists exact transcript", "complete"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    verify(args.output.resolve(), args.fixture, args.model)
