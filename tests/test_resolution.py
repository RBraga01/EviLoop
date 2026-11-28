import json
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from notion_mock import PARENT, REMOTE, NotionHTTPMock
from test_first_workflow import decision, retry
from verified_loop.app import create_app
from verified_loop.notion import NotionProvider

SUPERVISOR = UUID("bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
COMMENT = "bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaab"
BLOCK = "bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaac"


class ResolutionHTTPMock(NotionHTTPMock):
    def __init__(self):
        super().__init__()
        self.comments = []
        self.author_type = "person"
        self.block = None
        self.refuse_readback = False
        self.patches = 0

    def propose(self, comment=COMMENT, moment="2026-11-28T18:00:00.000Z"):
        self.comments.append({
            "object": "comment", "id": comment, "created_time": moment,
            "last_edited_time": moment, "parent": {"type": "page_id", "page_id": str(REMOTE)},
            "created_by": {"object": "user", "id": str(SUPERVISOR)},
            "discussion_id": comment, "rich_text": [{"plain_text": "Resolution: Replace HDMI adapter."}],
        })

    def handle(self, request):
        path = request.url.path
        if path == "/v1/comments":
            assert request.url.params.get("block_id") == str(REMOTE)
            return httpx.Response(200, json={"results": self.comments, "has_more": False})
        if path == f"/v1/users/{SUPERVISOR}":
            return httpx.Response(200, json={
                "object": "user", "id": str(SUPERVISOR), "type": self.author_type,
            })
        if path == f"/v1/blocks/{BLOCK}":
            if request.method == "PATCH":
                self.patches += 1
                self.block = json.loads(request.content)["paragraph"]
                return httpx.Response(200, json={"id": BLOCK})
            if self.block is not None and self.refuse_readback:
                return httpx.Response(503)
            return httpx.Response(200, json={
                "id": BLOCK, "type": "paragraph", "parent": {"type": "page_id", "page_id": str(REMOTE)},
                "paragraph": self.block or self.created["children"][0]["paragraph"],
            })
        response = super().handle(request)
        if path == f"/v1/blocks/{REMOTE}/children":
            payload = response.json()
            payload["results"][0]["id"] = BLOCK
            if self.block is not None:
                payload["results"][0]["paragraph"] = self.block
            return httpx.Response(200, json=payload)
        return response


def action(case, event=False):
    result = {key: case[key] for key in ("case_id", "revision", "procedure_version")}
    if event:
        result["event_id"] = str(uuid4())
    return result


@pytest.fixture
def workflow(tmp_path):
    remote = ResolutionHTTPMock()
    with remote.client() as http:
        provider = NotionProvider(http, PARENT, supervisor_ids={SUPERVISOR})
        app = create_app(tmp_path / "live.db", provider, use_environment=False)
        with TestClient(app, base_url="http://localhost") as api:
            case = api.post("/api/fail", json=decision(api)).json()
            yield api, remote, case


def test_direct_close_without_resolution_is_rejected(workflow):
    api, remote, case = workflow
    assert api.post("/api/recheck-pass", json=action(case, True)).status_code == 409
    assert remote.patches == 0


@pytest.mark.parametrize("origin", ["bot", "unlisted"])
def test_refresh_ignores_unauthorized_resolution(workflow, origin):
    api, remote, case = workflow
    remote.propose()
    if origin == "bot":
        remote.author_type = "bot"
    else:
        remote.comments[0]["created_by"]["id"] = str(uuid4())
    assert api.post("/api/refresh", json=action(case)).json()["status"] == "WAITING_RESOLUTION"


def test_pass_requires_remote_readback_then_reuses_the_same_write(workflow):
    api, remote, case = workflow
    remote.propose()
    ready = api.post("/api/refresh", json=action(case)).json()
    assert ready["status"] == "RECHECK_REQUIRED"
    assert ready["resolution"]["summary"] == "Replace HDMI adapter."
    assert ready["resolution"]["origin"] == "authorized_supervisor"
    assert remote.patches == 0
    remote.refuse_readback = True
    event = action(ready, True)
    pending = api.post("/api/recheck-pass", json=event).json()
    assert pending["status"] == "SYNC_PENDING_CLOSE"
    remote.refuse_readback = False
    closed = retry(api, pending).json()
    assert closed["status"] == "CLOSED"
    assert remote.patches == 1
    assert api.post("/api/recheck-pass", json=event).json()["status"] == "CLOSED"
    evidence = remote.block["rich_text"][0]["text"]["content"]
    assert "Status: Closed" in evidence and "Recheck: PASS" in evidence
    assert event["event_id"] in evidence and COMMENT in evidence


def test_recheck_failure_requires_a_fresh_resolution(workflow):
    api, remote, case = workflow
    remote.propose()
    ready = api.post("/api/refresh", json=action(case)).json()
    waiting = api.post("/api/recheck-fail", json=action(ready, True)).json()
    assert waiting["status"] == "WAITING_RESOLUTION"
    assert "Recheck: FAIL" in remote.block["rich_text"][0]["text"]["content"]
    assert api.post("/api/refresh", json=action(waiting)).json()["status"] == "WAITING_RESOLUTION"
    remote.propose("bbbbbbbb-aaaa-4aaa-8aaa-aaaaaaaaaaad", "2026-11-28T18:01:00.000Z")
    assert api.post("/api/refresh", json=action(waiting)).json()["status"] == "RECHECK_REQUIRED"


def test_edited_resolution_invalidates_an_in_flight_pass(workflow):
    api, remote, case = workflow
    remote.propose()
    ready = api.post("/api/refresh", json=action(case)).json()
    remote.comments[0]["rich_text"][0]["plain_text"] = "Resolution: Use a different monitor."
    result = api.post("/api/recheck-pass", json=action(ready, True)).json()
    assert result["status"] == "RECHECK_REQUIRED"
    assert result["resolution"]["summary"] == "Use a different monitor."
    assert remote.patches == 0
