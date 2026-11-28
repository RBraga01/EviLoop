# EviLoop architecture

The [workflow engine](../apps/api/verified_loop/workflow.py) validates definitions and evaluates transitions. The [wearable client](../apps/glasses/src) renders the current state. The [run store](../apps/api/verified_loop/store.py) persists decisions in SQLite and coordinates external updates through the [Notion adapter](../apps/api/verified_loop/notion.py).

## Workflow definitions

A definition has an ID, version, entry step and a set of reachable steps. Each step has a prompt and up to two choices. A choice advances to another step, completes the workflow or opens an exception. An exception specifies an assigned role and the transition to take after a passing recheck. Select a definition with `EVILOOP_WORKFLOW` and use a separate `EVILOOP_DB` for each instance.

The renderer reads prompts and choices from the current step. Both [event setup](../workflows/event-setup.json) and [team handoff](../workflows/team-handoff.json) use that interface.

## Exception lifecycle

The API persists the wearer's report before attempting a remote write. A Notion readback must confirm the exception. The adapter accepts a page-level resolution comment from an allowlisted human account. It checks the resolution again before writing the recheck outcome. A failed recheck needs a newer proposal. A passing recheck advances or closes according to the configured workflow after independent Notion readback.

Each client action carries an event ID and a case revision. SQLite retains evidence across retries and restarts. The adapter checks the Notion case and procedure before reconciling a write.

## Hosting

Run one API process per database. Use durable storage for `EVILOOP_DB`. For hosted use, serve the build and API behind an access-controlled HTTPS gateway at the same origin. Configure `EVILOOP_ORIGIN` with that origin and preserve the original Host at the gateway. Configure the Notion connection server-side. [Notion setup](notion.md)
