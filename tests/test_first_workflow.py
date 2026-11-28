from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from notion_mock import FAKE_TOKEN, REMOTE, NotionHTTPMock
from verified_loop.app import create_app
from verified_loop.notion import parse_page_id


def decision(client):
    case = client.get("/api/case").json()
    for step, choice in [("review-plan", "reviewed"), ("connect-feed", "connected")]:
        if case["step"]["id"] == step:
            case = client.post("/api/decision/" + choice, json=decision_for(case)).raise_for_status().json()
    return decision_for(case)


def decision_for(case):
    return {
        "case_id": case["case_id"],
        "revision": case["revision"],
        "procedure_version": case["procedure_version"],
        "event_id": str(uuid4()),
    }


def retry(client, case):
    return client.post("/api/retry", json={
        key: case[key] for key in ("case_id", "revision", "procedure_version")
    })


@pytest.fixture
def workspace(tmp_path):
    remote = NotionHTTPMock()
    db = tmp_path / "cases.sqlite3"
    with remote.client() as http:
        app = create_app(db, remote.provider(http), use_environment=False)
        with TestClient(app, base_url="http://localhost") as api:
            yield api, remote, db


def test_fail_readback_checks_the_page_and_its_content(workspace):
    client, remote, db = workspace
    action = decision(client)
    reply = client.post("/api/fail", json=action)
    assert reply.status_code == 200
    state = reply.json()
    assert state["status"] == "WAITING_RESOLUTION"
    assert state["remote_page_id"] == str(REMOTE)
    assert state["last_remote_sync_at"]
    assert remote.calls[-3:] == [
        ("POST", "/v1/pages"),
        ("GET", f"/v1/pages/{REMOTE}"),
        ("GET", f"/v1/blocks/{REMOTE}/children"),
    ]
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT event_id, kind, actor_origin, remote_ack FROM evidence WHERE event_id = ?",
            (action["event_id"],),
        ).fetchall() == [(action["event_id"], "decision:fail", "wearer_self_report", 1)]


def test_concurrent_replay_creates_one_remote_page(workspace):
    client, remote, _ = workspace
    action = decision(client)
    with ThreadPoolExecutor(max_workers=2) as executor:
        replies = list(executor.map(lambda _: client.post("/api/fail", json=action), range(2)))
    assert [reply.status_code for reply in replies] == [200, 200]
    assert remote.posts == 1
    assert client.post("/api/pass", json=action).status_code == 409


def test_missing_remote_status_leaves_failure_pending(workspace):
    client, remote, _ = workspace
    remote.hide_status = True
    pending = client.post("/api/fail", json=decision(client)).json()
    assert pending["status"] == "SYNC_PENDING"
    assert pending["last_remote_sync_at"] is None
    remote.hide_status = False
    assert retry(client, pending).json()["status"] == "WAITING_RESOLUTION"
    assert remote.posts == 1


def test_rate_limit_is_retryable_and_sanitized(workspace, caplog):
    client, remote, _ = workspace
    remote.create_status = 429
    reply = client.post("/api/fail", json=decision(client))
    assert reply.json()["status"] == "SYNC_PENDING"
    assert FAKE_TOKEN not in reply.text + caplog.text
    remote.create_status = 200
    assert retry(client, reply.json()).json()["status"] == "WAITING_RESOLUTION"
    assert remote.posts == 2


def test_lost_create_reply_reconciles_after_restart(tmp_path):
    remote = NotionHTTPMock()
    remote.drop_create_reply = True
    db = tmp_path / "cases.sqlite3"
    with remote.client() as http:
        with TestClient(create_app(db, remote.provider(http), use_environment=False), base_url="http://localhost") as client:
            pending = client.post("/api/fail", json=decision(client)).json()
            assert pending["status"] == "SYNC_PENDING"
            assert pending["remote_page_id"] is None
        with TestClient(create_app(db, remote.provider(http), use_environment=False), base_url="http://localhost") as client:
            assert client.get("/api/case").json() == pending
            assert retry(client, pending).json()["status"] == "WAITING_RESOLUTION"
    assert remote.posts == 1


def test_ambiguous_5xx_with_no_visible_page_stays_pending(workspace):
    client, remote, _ = workspace
    remote.create_status = 503
    pending = client.post("/api/fail", json=decision(client)).json()
    assert pending["status"] == "SYNC_PENDING"
    pending = retry(client, pending).json()
    assert pending["sync_issue"] == "notion_create_unconfirmed"
    assert remote.posts == 1


def test_missing_configuration_records_locally(tmp_path):
    with TestClient(create_app(tmp_path / "cases.sqlite3", use_environment=False), base_url="http://localhost") as client:
        pending = client.post("/api/fail", json=decision(client)).json()
        assert pending["status"] == "SYNC_PENDING"
        assert pending["sync_issue"] == "notion_not_configured"


def test_stale_version_and_foreign_origin_are_rejected(workspace):
    client, remote, db = workspace
    action = decision(client)
    assert client.post("/api/fail", json=action, headers={"Origin": "https://outside.example"}).status_code == 403
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE active_case SET procedure_version = 'av-kit-obsolete'")
    assert client.get("/api/case").json()["status"] == "STALE_VERSION_BLOCKED"
    assert client.post("/api/fail", json=action).status_code == 409
    assert remote.posts == 0


def test_initial_pass_is_a_local_operator_decision(workspace):
    client, remote, _ = workspace
    action = decision(client)
    passed = client.post("/api/pass", json=action).json()
    assert passed["status"] == "CHECK_PASSED"
    assert passed["remote_page_id"] is None
    assert remote.posts == 0


@pytest.mark.parametrize("value", [
    "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "https://notion.example/workspace/EviLoop-bbbbbbbbbbbb4bbb8bbbbbbbbbbbbbbb?pvs=4",
])
def test_notion_page_id_accepts_uuid_or_page_link(value):
    assert parse_page_id(value) == REMOTE
