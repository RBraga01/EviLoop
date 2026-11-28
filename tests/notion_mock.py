"""HTTP transport fixture. It only runs from tests."""
import json
from uuid import UUID

import httpx

from verified_loop.notion import NOTION_VERSION, NotionProvider

PARENT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
REMOTE = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
FAKE_TOKEN = "fixture-secret-only-in-mock-transport"


class NotionHTTPMock:
    def __init__(self):
        self.create_status = 200
        self.read_status = 200
        self.hide_status = False
        self.drop_create_reply = False
        self.created = None
        self.calls = []

    def client(self):
        return httpx.Client(
            base_url="https://api.notion.com",
            transport=httpx.MockTransport(self.handle),
            headers={"Authorization": f"Bearer {FAKE_TOKEN}", "Notion-Version": NOTION_VERSION},
        )

    def handle(self, request):
        assert request.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
        assert request.headers["Notion-Version"] == NOTION_VERSION
        path = request.url.path
        self.calls.append((request.method, path))
        if request.method == "POST":
            assert path == "/v1/pages"
            if self.create_status != 200:
                return httpx.Response(self.create_status, json={"message": FAKE_TOKEN})
            body = json.loads(request.content)
            assert body["parent"] == {"type": "page_id", "page_id": str(PARENT)}
            self.created = body
            if self.drop_create_reply:
                raise httpx.ReadTimeout("mock lost the create response", request=request)
            return httpx.Response(200, json={"object": "page", "id": str(REMOTE)})
        if path == f"/v1/blocks/{PARENT}/children":
            child_pages = []
            if self.created:
                child_pages.append({"id": str(REMOTE), "type": "child_page", "child_page": {
                    "title": self.created["properties"]["title"]["title"][0]["text"]["content"],
                }})
            return httpx.Response(200, json={"results": child_pages, "has_more": False})
        if path == f"/v1/pages/{REMOTE}" and self.created:
            return httpx.Response(self.read_status, json={
                "object": "page", "id": str(REMOTE), "parent": self.created["parent"],
                "properties": self.created["properties"],
            })
        assert path == f"/v1/blocks/{REMOTE}/children" and self.created is not None
        children = self.created["children"]
        if self.hide_status:
            children = children[1:]
        return httpx.Response(200, json={"results": children, "has_more": False})

    @property
    def posts(self):
        return self.calls.count(("POST", "/v1/pages"))

    def provider(self, client):
        return NotionProvider(client, PARENT)
