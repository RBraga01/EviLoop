from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from case_fixtures import local_client
from verified_loop.app import DEFAULT_WORKFLOW, create_app
from verified_loop.store import CaseStore
from verified_loop.workflow import load_workflow


def start(api, workflow_id, run_id):
    return api.post("/api/runs", json={"run_id": str(run_id), "workflow_id": workflow_id})


def decide(api, run, choice):
    return api.post(f"/api/decision/{choice}", json={
        "case_id": run["case_id"], "revision": run["revision"],
        "procedure_version": run["procedure_version"], "event_id": str(uuid4()),
    }).raise_for_status().json()


def test_explicit_run_creation_resume_and_completion(tmp_path):
    path = tmp_path / "cases.sqlite3"
    first_id, other_id = uuid4(), uuid4()
    with local_client(create_app(path, use_environment=False)) as api:
        assert api.get("/api/runs?unfinished=true").json() == []
        assert not path.exists() and not path.with_suffix(".runs").exists()
        assert [item["id"] for item in api.get("/api/workflows").json()] == ["event-setup", "team-handoff"]
        assert start(api, "missing", uuid4()).status_code == 404
        assert api.get(f"/api/runs/{uuid4()}").status_code == 404
        first = start(api, "team-handoff", first_id).raise_for_status().json()
        assert first["case_id"] == str(first_id)
        assert start(api, "team-handoff", first_id).json() == first
        assert start(api, "event-setup", first_id).status_code == 409
        other = start(api, "team-handoff", other_id).raise_for_status().json()
        assert other["case_id"] == str(other_id)
        first = decide(api, first, "extra-note")
        assert first["step"]["id"] == "record-note"
        assert api.get(f"/api/runs/{other_id}").json() == other
    with local_client(create_app(path, use_environment=False)) as api:
        assert start(api, "team-handoff", first_id).json() == first
        available = api.get("/api/runs?unfinished=true").json()
        assert [item["run_id"] for item in available] == [str(first_id), str(other_id)]
        resumed = api.get(f"/api/runs/{first_id}").raise_for_status().json()
        assert resumed == first
        finished = decide(api, decide(api, resumed, "note-recorded"), "acknowledged")
        assert finished["status"] == "CHECK_PASSED"
        assert [item["run_id"] for item in api.get("/api/runs?unfinished=true").json()] == [str(other_id)]
        assert api.get(f"/api/runs/{first_id}").json() == finished


def test_restart_uses_the_run_workflow_snapshot(tmp_path):
    path = tmp_path / "cases.sqlite3"
    run_id = uuid4()
    with local_client(create_app(path, use_environment=False)) as api:
        case = start(api, "team-handoff", run_id).raise_for_status().json()
        saved = decide(api, case, "standard")
    with local_client(create_app(path, workflow=load_workflow(DEFAULT_WORKFLOW), use_environment=False)) as api:
        assert api.get(f"/api/runs/{run_id}").json() == saved
        assert decide(api, saved, "acknowledged")["status"] == "CHECK_PASSED"


def test_legacy_case_is_resumable_but_never_used_for_new_work(tmp_path):
    path = tmp_path / "cases.sqlite3"
    definition = load_workflow(DEFAULT_WORKFLOW)
    existing = CaseStore(path, None, definition).get()
    with local_client(create_app(path, use_environment=False)) as api:
        assert str(existing.case_id) == api.get("/api/runs?unfinished=true").json()[0]["run_id"]
        assert start(api, definition.id, existing.case_id).status_code == 409
        started = start(api, definition.id, uuid4()).raise_for_status().json()
        assert started["case_id"] != str(existing.case_id)
        assert api.get(f"/api/runs/{existing.case_id}").json()["revision"] == existing.revision


def test_loopback_mode_checks_the_peer_not_the_host_header(tmp_path):
    with TestClient(create_app(tmp_path / "cases.sqlite3", use_environment=False),
                    base_url="http://localhost", client=("198.51.100.4", 54321)) as api:
        reply = api.get("/api/runs", headers={"X-Forwarded-For": "127.0.0.1"})
        assert reply.status_code == 403


def test_public_host_requires_server_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("EVILOOP_ORIGIN", "https://work.example")
    path = tmp_path / "cases.sqlite3"
    with pytest.raises(RuntimeError, match="EVILOOP_ACCESS_PASSWORD"):
        with local_client(create_app(path, use_environment=False), base_url="https://work.example"):
            pass
    password = "test-fixture-password-24-characters"
    monkeypatch.setenv("EVILOOP_ACCESS_PASSWORD", password)
    with TestClient(create_app(path, use_environment=False), base_url="https://work.example",
                    client=("198.51.100.4", 54321)) as api:
        assert api.get("/").status_code == 401
        assert api.get("/api/workflows", auth=("eviloop", "incorrect")).status_code == 401
        assert api.post("/api/runs", json={}).status_code == 401
        assert api.get("/api/workflows", auth=("eviloop", password)).status_code == 200
        rejected = api.post("/api/runs", json={}, auth=("eviloop", password),
                            headers={"Origin": "https://outside.example"})
        assert rejected.status_code == 403
        assert "access-control-allow-origin" not in rejected.headers
        assert api.get("http://work.example/api/workflows", auth=("eviloop", password)).status_code == 403


def test_notion_credentials_require_auth_even_on_localhost(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "test-fixture-value")
    monkeypatch.setenv("NOTION_PARENT_PAGE_ID", str(uuid4()))
    path = tmp_path / "cases.sqlite3"
    with pytest.raises(RuntimeError, match="EVILOOP_ACCESS_PASSWORD"):
        with local_client(create_app(path)):
            pass
    password = "test-fixture-password-24-characters"
    monkeypatch.setenv("EVILOOP_ACCESS_PASSWORD", password)
    with local_client(create_app(path)) as api:
        assert api.get("/api/runs").status_code == 401
        assert api.get("/api/runs", auth=("eviloop", password)).status_code == 200
