import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from pydantic import ValidationError

from case_fixtures import case_app, case_state, local_client
from notion_mock import PARENT
from test_resolution import SUPERVISOR, ResolutionHTTPMock, action
from verified_loop.notion import NotionProvider
from verified_loop.app import DEFAULT_WORKFLOW
from verified_loop.workflow import WorkflowDefinition, load_workflow


def client(db, definition=None):
    return local_client(case_app(db, workflow=definition, use_environment=False), base_url="http://localhost")


def choose(api, state, choice, event=None):
    return api.post("/api/decision/" + choice, json={
        "case_id": state["case_id"], "revision": state["revision"],
        "procedure_version": state["procedure_version"], "event_id": event or str(uuid4()),
    })


@pytest.mark.parametrize("branch, steps", [
    ("standard", ["acknowledge"]),
    ("extra-note", ["record-note", "acknowledge"]),
])
def test_second_definition_branches_and_completes(tmp_path, branch, steps):
    workflow = load_workflow(DEFAULT_WORKFLOW.with_name("team-handoff.json"))
    db = tmp_path / "handoff.sqlite3"
    with client(db, workflow) as api:
        start = case_state(api).json()
        assert start["workflow_id"] == "team-handoff"
        assert start["step"]["id"] == "review-handoff"
        assert choose(api, start, "acknowledged").status_code == 409
        event = str(uuid4())
        moved = choose(api, start, branch, event).json()
        assert moved["step"]["id"] == steps[0]
        assert choose(api, start, branch, event).json() == moved
        assert choose(api, start, branch).status_code == 409
    with client(db, workflow) as api:
        assert case_state(api).json() == moved
        if len(steps) == 2:
            moved = choose(api, moved, "note-recorded").json()
        assert moved["step"]["id"] == "acknowledge"
        result = choose(api, moved, "acknowledged").json()
        assert result["status"] == "CHECK_PASSED"
        assert result["remote_page_id"] is None
    with closing(sqlite3.connect(db)) as sql:
        assert sql.execute("SELECT count(*) FROM evidence").fetchone()[0] == len(steps) + 1
    with client(db, load_workflow(DEFAULT_WORKFLOW)) as api:
        assert case_state(api).json()["status"] == "STALE_VERSION_BLOCKED"


def test_event_demo_starts_before_the_signal_check(tmp_path):
    with client(tmp_path / "event.sqlite3") as api:
        case = case_state(api).json()
        assert case["step"]["id"] == "review-plan"
        assert choose(api, case, "pass").status_code == 409
        case = choose(api, case, "reviewed").json()
        assert case["step"]["id"] == "connect-feed"
        case = choose(api, case, "connected").json()
        assert case["step"]["id"] == "hdmi-signal"
        assert case["step"]["assignment_role"] == "AV supervisor"


def test_unresolvable_transition_rejected_before_startup():
    config = load_workflow(DEFAULT_WORKFLOW).model_dump()
    config["steps"]["review-plan"]["choices"][0]["transition"]["target"] = "missing"
    with pytest.raises(ValidationError, match="unknown"):
        WorkflowDefinition.model_validate(config)

def test_passing_recheck_can_advance_to_another_step(tmp_path):
    config = load_workflow(DEFAULT_WORKFLOW).model_dump()
    config["steps"]["hdmi-signal"]["exception"]["verified"] = {"effect": "advance", "target": "release"}
    config["steps"]["release"] = {
        "title": "Release", "prompt": "Confirm the handoff.",
        "choices": [{"id": "released", "label": "Confirm", "transition": {"effect": "complete"}}],
    }
    definition = WorkflowDefinition.model_validate(config)
    remote = ResolutionHTTPMock()
    db = tmp_path / "continue.sqlite3"
    with remote.client() as http:
        provider = NotionProvider(http, PARENT, supervisor_ids={SUPERVISOR})
        with local_client(case_app(db, provider, workflow=definition, use_environment=False),
                        base_url="http://localhost") as api:
            state = case_state(api).json()
            for choice in ("reviewed", "connected", "fail"):
                state = choose(api, state, choice).raise_for_status().json()
            assert state["status"] == "WAITING_RESOLUTION"
            assert api.post("/api/recheck-pass", json=action(state, True)).status_code == 409
            remote.propose()
            review = api.post("/api/refresh", json=action(state)).raise_for_status().json()
            result = api.post("/api/recheck-pass", json=action(review, True)).raise_for_status().json()
            assert result["step"]["id"] == "release"
            assert result["remote_page_id"] is None
            assert result["status"] == "CHECK_READY"
            assert choose(api, result, "released").json()["status"] == "CHECK_PASSED"
    with closing(sqlite3.connect(db)) as sql:
        evidence = sql.execute(
            "SELECT kind, step_id, exception_event_id FROM evidence WHERE exception_event_id IS NOT NULL "
            "ORDER BY rowid"
        ).fetchall()
    assert [entry[:2] for entry in evidence] == [
        ("decision:fail", "hdmi-signal"), ("resolution_observed", "hdmi-signal"),
        ("recheck_pass", "hdmi-signal"), ("closed", "hdmi-signal"),
    ]
    assert len({entry[2] for entry in evidence}) == 1
