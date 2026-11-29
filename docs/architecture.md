# EviLoop architecture

The [workflow engine](../apps/api/verified_loop/workflow.py) validates definitions and evaluates transitions. The [wearable client](../apps/glasses/src) renders the current state. The [run catalogue](../apps/api/verified_loop/runs.py) lists workflows and opens runs. The [case store](../apps/api/verified_loop/store.py) persists decisions in SQLite and coordinates external updates through the [Notion adapter](../apps/api/verified_loop/notion.py).

## Workflow definitions

A definition has an ID, version, entry step and a set of reachable steps. Each step has a prompt and up to two choices. A choice advances to another step, completes the workflow or opens an exception. An exception specifies an assigned role and the transition to take after a passing recheck. The server lists the built-in workflow files at startup. Set `EVILOOP_WORKFLOW` to restrict the catalogue to one definition when needed. A run keeps its own copy of the definition used at start.

The renderer reads prompts and choices from the current step. Both [event setup](../workflows/event-setup.json) and [team handoff](../workflows/team-handoff.json) use that interface.

## Starting and resuming

Home loads without creating a run. Starting work sends the selected definition and a new UUID. Repeating that request with the same ID recovers the existing result. A run uses the same UUID for the browser, its database and its case actions. Completed work is retained and excluded from the unfinished list.

Set `EVILOOP_DB` to a local path. New runs live beside it in a directory with the same basename and a `.runs` suffix. Keep that directory on durable storage. An existing singleton case at `EVILOOP_DB` can be resumed under its own ID. A fresh path creates no case until work is started. Preserve both locations when backing up an older instance.

## Exception lifecycle

The API persists the wearer's report before attempting a remote write. A Notion readback must confirm the exception. The adapter accepts a page-level resolution comment from an allowlisted human account. It checks the resolution again before writing the recheck outcome. A failed recheck needs a newer proposal. A passing recheck advances or closes according to the configured workflow after independent Notion readback.

Each client action carries an event ID and a case revision. SQLite retains evidence across retries and restarts. The adapter checks the Notion case and procedure before reconciling a write.

## Hosting

Run one API process per storage directory. For HTTPS hosting, use an access-controlled same-origin gateway and preserve the original Host. Set `EVILOOP_ORIGIN` and a server-side `EVILOOP_ACCESS_PASSWORD`. See [the package audit](package-audit.md) for the tested scope.

## Dictation

A workflow step may offer one decision that requires a reviewed voice note and an alternative that works without dictation. When a model is enabled, the Even Hub client buffers up to 15 seconds of G2 audio and sends it to the same work server for a draft. The workflow does not advance at transcription. The confirmed decision atomically stores the text and advances the workflow. A retry with the same event ID can recover a lost reply without creating a second note. [Voice setup](voice.md)

Step progress counts actual advances from the run's versioned evidence. An exception and its retries keep the same step number. Branches only count steps the wearer reached.
