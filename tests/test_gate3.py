import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import httpx
import pytest

from case_fixtures import case_app, case_state, local_client
from notion_mock import FAKE_TOKEN, PARENT
from test_first_workflow import decision, retry
from test_resolution import BLOCK, SUPERVISOR, ResolutionHTTPMock, action
from verified_loop.notion import NotionProvider


class UnstableNotion(ResolutionHTTPMock):
    patch_error = None
    retry_after = None
    drop_patch_reply = False

    def handle(self, request):
        if request.method == "PATCH" and request.url.path == f"/v1/blocks/{BLOCK}":
            if self.patch_error:
                self.patches += 1
                headers = {"Retry-After": str(self.retry_after)} if self.retry_after is not None else {}
                return httpx.Response(self.patch_error, headers=headers, json={"message": FAKE_TOKEN})
            response = super().handle(request)
            if self.drop_patch_reply:
                raise httpx.ReadTimeout("upstream reply lost after commit", request=request)
            return response
        return super().handle(request)


@pytest.fixture
def setup(tmp_path):
    remote = UnstableNotion()
    db = tmp_path / "cases.sqlite3"
    with remote.client() as http:
        provider = NotionProvider(http, PARENT, supervisor_ids={SUPERVISOR})

        def open_app(**kwargs):
            app = case_app(db, provider, use_environment=False, **kwargs)
            return local_client(app, base_url="http://localhost")

        yield remote, db, open_app


def prepare_review(api, remote):
    pending = api.post("/api/fail", json=decision(api)).json()
    remote.propose()
    return api.post("/api/refresh", json=action(pending)).json()


def test_trusted_host_and_origin_are_both_required(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIFIED_LOOP_ORIGIN", "https://demo.example")
    monkeypatch.setenv("EVILOOP_ACCESS_PASSWORD", "test-fixture-password-24-characters")
    app = case_app(tmp_path / "cases.sqlite3", use_environment=False)
    with local_client(app, base_url="https://demo.example",
                      auth=("eviloop", "test-fixture-password-24-characters")) as api:
        payload = decision(api)
        assert api.get("/api/runs", headers={"Host": "unrelated.example"}).status_code == 400
        reply = api.post("/api/pass", json=payload, headers={"Origin": "https://unrelated.example"})
        assert reply.status_code == 403
        assert "access-control-allow-origin" not in reply.headers
        preflight = api.options("/api/pass", headers={
            "Origin": "https://unrelated.example",
            "Access-Control-Request-Method": "POST",
        })
        assert "access-control-allow-origin" not in preflight.headers
        assert api.post("/api/pass", json=payload, headers={"Origin": "https://demo.example"}).status_code == 200


def test_resolution_author_id_stays_in_service_state(setup):
    remote, db, open_app = setup
    with open_app() as api:
        review = prepare_review(api, remote)
        assert review["resolution"]["origin"] == "authorized_supervisor"
        assert str(SUPERVISOR) not in json.dumps(review)
    with closing(sqlite3.connect(db)) as sql:
        assert str(SUPERVISOR) in sql.execute("SELECT resolution FROM active_case").fetchone()[0]


def test_notion_procedure_change_blocks_recheck(setup):
    remote, _, open_app = setup
    with open_app() as api:
        review = prepare_review(api, remote)
        for child in remote.created["children"]:
            entry = child["paragraph"]["rich_text"][0]["text"]
            if entry["content"] == f"Procedure: {review['procedure_version']}":
                entry["content"] = "Procedure: av-kit-obsolete"
        reply = api.post("/api/recheck-pass", json=action(review, True)).json()
        assert reply["status"] == "STALE_VERSION_BLOCKED"
        assert remote.patches == 0


def test_stale_procedure_blocks_pending_replay_after_restart(setup):
    remote, db, open_app = setup
    with open_app() as api:
        review = prepare_review(api, remote)
        result = action(review, True)
        remote.patch_error = 503
        pending = api.post("/api/recheck-pass", json=result).json()
        assert pending["status"] == "SYNC_PENDING_CLOSE"
    with closing(sqlite3.connect(db)) as sql, sql:
        sql.execute("UPDATE active_case SET procedure_version = 'av-kit-obsolete'")
    with open_app() as api:
        assert case_state(api).json()["status"] == "STALE_VERSION_BLOCKED"
        assert api.post("/api/recheck-pass", json=result).status_code == 409
        assert retry(api, pending).status_code == 409
    assert remote.patches == 1


@pytest.mark.parametrize("result", ["pass", "fail"])
def test_lost_recheck_response_reconciles_once_after_restart(setup, result):
    remote, db, open_app = setup
    with open_app() as api:
        review = prepare_review(api, remote)
        remote.drop_patch_reply = True
        pending = api.post(f"/api/recheck-{result}", json=action(review, True)).json()
        assert pending["status"] == ("SYNC_PENDING_CLOSE" if result == "pass" else "SYNC_PENDING_RECHECK")
    with open_app() as api:
        assert case_state(api).json()["status"] == pending["status"]
        with ThreadPoolExecutor(max_workers=2) as executor:
            replies = list(executor.map(lambda _: retry(api, pending), range(2)))
        assert sorted(reply.status_code for reply in replies) == [200, 409]
        final = case_state(api).json()
        assert final["status"] == ("CLOSED" if result == "pass" else "WAITING_RESOLUTION")
    assert remote.posts == remote.patches == 1
    with closing(sqlite3.connect(db)) as sql:
        assert sql.execute(
            "SELECT count(*) FROM evidence WHERE kind = ? AND remote_ack = 1",
            (f"recheck_{result}",),
        ).fetchone()[0] == 1


@pytest.mark.parametrize("status", [429, 529])
def test_rate_limit_cooldown_survives_restart(setup, monkeypatch, status):
    remote, _, open_app = setup
    clock = [2_000_000_000]
    monkeypatch.setattr("verified_loop.store.epoch_seconds", lambda: clock[0], raising=False)
    with open_app() as api:
        review = prepare_review(api, remote)
        remote.patch_error = status
        remote.retry_after = 60
        first = api.post("/api/recheck-pass", json=action(review, True))
        pending = first.json()
        assert pending["status"] == "SYNC_PENDING_CLOSE"
        assert FAKE_TOKEN not in first.text
    remote.patch_error = None
    with open_app() as api:
        assert retry(api, pending).json()["status"] == "SYNC_PENDING_CLOSE"
        assert remote.patches == 1
        clock[0] += 61
        assert retry(api, pending).json()["status"] == "CLOSED"
    assert remote.patches == 2 and remote.posts == 1


def test_missing_identity_and_foreign_page_do_not_authorize(setup):
    remote, _, open_app = setup
    with open_app() as api:
        waiting = api.post("/api/fail", json=decision(api)).json()
        remote.propose()
        remote.comments[0].pop("created_by")
        remote.propose("bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaad")
        remote.comments[1]["parent"]["page_id"] = str(PARENT)
        assert api.post("/api/refresh", json=action(waiting)).json()["status"] == "WAITING_RESOLUTION"
        assert api.post("/api/recheck-pass", json=action(waiting, True)).status_code == 409
        assert remote.patches == 0


def test_moved_page_cannot_be_written_outside_configured_parent(setup):
    remote, _, open_app = setup
    with open_app() as api:
        review = prepare_review(api, remote)
        remote.created["parent"]["page_id"] = str(uuid4())
        pending = api.post("/api/recheck-pass", json=action(review, True)).json()
        assert pending["status"] == "SYNC_PENDING_CLOSE"
        assert pending["sync_issue"] == "notion_case_mismatch"
    assert remote.patches == 0


def test_recheck_recovers_from_503_before_write(setup):
    remote, _, open_app = setup
    with open_app() as api:
        review = prepare_review(api, remote)
        remote.patch_error = 503
        pending = api.post("/api/recheck-pass", json=action(review, True)).json()
        assert pending["status"] == "SYNC_PENDING_CLOSE"
        assert remote.block is None
        remote.patch_error = None
        assert retry(api, pending).json()["status"] == "CLOSED"
        assert remote.patches == 2 and remote.posts == 1
