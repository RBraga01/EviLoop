# EviLoop

**Act. Verify. Close.**

EviLoop guides people through work on a wearable display and records what they confirm. When a step needs help, the next person can see the exception, the proposed resolution and whether someone checked the result.

![Team handoff decision on the official Even Hub Simulator. The wearer chooses Standard or Extra note.](docs/media/team-handoff.png)

## What works

- Run a versioned procedure with multiple steps and choices. The next step depends on the wearer's decision.
- Open an exception in Notion for a configured role. An authorized person can propose a resolution in the same case.
- Recheck the result and close only after a passing report is read back from Notion. An unsuccessful recheck keeps the exception open.
- Keep a local record of decisions, timestamps, procedure versions and pending updates. A pending write can be reconciled after a restart.

## Two workflows

[Event equipment setup](workflows/event-setup.json) is the Heads Up Hackathon demo. A technician follows a setup procedure, reports a failed HDMI check and verifies the result after a supervisor proposes a fix. The current three-step workflow created a real Notion case. An earlier version completed a real Notion close. The current workflow's recovery and closure were also exercised with a mock Notion API.

[Team handoff](workflows/team-handoff.json) uses the same engine. It can go straight to confirmation or require an extra note in an existing shift log first. Both paths ran in the official Even Hub Simulator.

The wearer input was scripted for verification. The live closure used a human's Notion comment in the demo supervisor role. Physical G2 hardware and an installed package have yet to be tested. The MVP runs one workflow instance per database. Named assignment and notifications are outside this release.

## Architecture

| Component | Responsibility |
| --- | --- |
| EviLoop Core | Validates versioned JSON definitions and decides which step follows a confirmation or recheck. |
| Even G2 client | Shows the current step, choices and exception status through the public Even Hub SDK. |
| API and SQLite | Persist the active case and evidence, reject stale decisions and reconcile pending writes. |
| Notion adapter | Creates exceptions, checks the supervisor's comment, and reads back saved results. |

[Architecture and workflow format](docs/architecture.md)

## Run in the simulator

Use Node.js 24 with npm and Python 3.14. From the repository root in PowerShell:

```powershell
py -3.14 -m venv .venv
.venv/Scripts/python.exe -m pip install -r apps/api/requirements-dev.txt
npm ci --prefix apps/glasses
npm run build --prefix apps/glasses
$env:PYTHONPATH = "apps/api"
$env:EVILOOP_WORKFLOW = "workflows/team-handoff.json"
$env:EVILOOP_DB = ".local/team-handoff.sqlite3"
.venv/Scripts/python.exe -m uvicorn verified_loop.app:create_app --factory --host 127.0.0.1 --port 8000
```

In a second terminal:

```sh
npm run simulator --prefix apps/glasses -- http://127.0.0.1:8000
```

Scroll to select an action and tap to confirm. On macOS or Linux, use `python3.14 -m venv .venv`, `.venv/bin/python` and `export` for the environment variables.

For the event workflow and real Notion integration, use a separate database and follow the [Notion setup](docs/notion.md).

## Verify

```powershell
.venv/Scripts/python.exe -m pytest
npm run lint --prefix apps/glasses
npm test --prefix apps/glasses
$env:PYTHONPATH = "apps/api"
.venv/Scripts/python.exe tests/simulator_handoff.py --output .local/handoff-check
.venv/Scripts/python.exe tests/simulator_gate3.py --output .local/event-check
```

EviLoop's application code, fixtures and demo assets were created during the hackathon. Existing upstream packages are listed in the [third-party attribution and hackathon disclosure](PROVENANCE.md).
