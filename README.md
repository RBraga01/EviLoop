# EviLoop

**Act. Verify. Close.**

**Know what’s done and what still needs a check.**

When work changes hands, the next person needs to know where it stopped and what still needs fixing. EviLoop puts the next step on smart glasses and saves your place. If something goes wrong, the report, the proposed fix and the result of the check stay together.

**[Watch the 1m39 demo on YouTube](https://youtu.be/qlUveIottMg)**

![Four Even Hub Simulator captures show a failed check, a proposed fix, a confirmed result and a voice note awaiting confirmation. The case is real, with the recheck reported in the simulator. The note uses test audio.](docs/media/eviloop-simulator.png)

## Two workflows, one app

- **[Event equipment setup](workflows/event-setup.json)** — Report a failed check, read the fix your teammate proposes and test it. The workflow shows closure after Notion confirms the passing result.
- **[Team handoff](workflows/team-handoff.json)** — Follow the steps for the next shift. With dictation enabled, read the draft on the glasses and choose **Confirm**, **Retry** or **Cancel**. Confirm saves the note in EviLoop.

Start a new run or pick up where you left off, even after a restart. Swipe to select and tap to choose.

The film follows one event setup run. An authorized person posted a fix on the same Notion page. A passing recheck was reported in the official simulator, and EviLoop confirmed the closure by reading the result back from Notion. A separate handoff shows dictation and confirmation using test audio and real transcription.

## Run in the official simulator

Use Node.js 24 and Python 3.14. From the repository root in PowerShell:

~~~powershell
py -3.14 -m venv .venv
.venv/Scripts/python.exe -m pip install -r apps/api/requirements-dev.txt
npm ci --prefix apps/glasses
npm run build --prefix apps/glasses
$env:PYTHONPATH = "apps/api"
.venv/Scripts/python.exe -m uvicorn verified_loop.app:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers --workers 1
~~~

In a second terminal:

~~~sh
npm run simulator --prefix apps/glasses -- http://127.0.0.1:8000
~~~

On macOS or Linux, use `python3.14 -m venv .venv`, `.venv/bin/python` and `export` for environment variables. Start with **Team handoff** for a complete run without external setup. Use a scoped test page and authenticated service to exercise the exception path. [Notion setup](docs/notion.md)

## How it works

The Even Hub client displays the current step. A provider-independent engine validates the versioned workflow definitions. SQLite stores runs and confirmed decisions. The Notion adapter checks the reviewer and reads back external updates. Voice notes use an optional local transcription model on the backend. [Architecture](docs/architecture.md) · [Voice setup](docs/voice.md)

The MVP is validated in the Even Hub Simulator. The inspected `.ehpk` contains the client and declares the G2 microphone permission. Phone installation and a packaged connection to the backend are outside this submission. [Package audit](docs/package-audit.md)

## Verify

~~~powershell
.venv/Scripts/python.exe -m pytest
npm run lint --prefix apps/glasses
npm test --prefix apps/glasses
$env:PYTHONPATH = "apps/api"
.venv/Scripts/python.exe tests/simulator_first_run.py --output .local/first-run-evidence
.venv/Scripts/python.exe tests/simulator_gate3.py --output .local/exception-recovery
.venv/Scripts/python.exe tests/simulator_visual.py --output .local/display-review
~~~

[Third-party attribution and Heads Up Hackathon disclosure](PROVENANCE.md)
