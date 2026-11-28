import re
from collections.abc import Iterator
from datetime import datetime
from uuid import UUID

import httpx

from pydantic import ValidationError

from .models import Failure, RecheckRecord, Resolution
from .provider import IntegrationError

NOTION_VERSION = "2026-03-11"
OPEN_STATUS = "Status: Open - awaiting resolution"


NotionError = IntegrationError


def parse_page_id(value: str) -> UUID:
    if value.startswith("https://"):
        match = re.search(r"([0-9a-fA-F]{32}|[0-9a-fA-F-]{36})/?(?:[?#].*)?$", value)
        if match:
            return UUID(match[1])
    return UUID(value)


def failure_title(failure: Failure) -> str:
    return f"{failure.title} - {failure.event_id}"


def failure_lines(failure: Failure) -> list[str]:
    step_label = "Check" if failure.workflow_id is None else "Step"
    lines = [
        OPEN_STATUS,
        f"Result: {failure.decision_label.upper()} (operator self-report)",
        f"{step_label}: {failure.step_id}",
        f"Case: {failure.case_id}",
        f"Event: {failure.event_id}",
        f"Procedure: {failure.procedure_version}",
        f"Recorded at (UTC): {failure.timestamp_utc}",
    ]
    if failure.workflow_id is not None:
        lines.extend([f"Workflow: {failure.workflow_id}", f"Assigned role: {failure.assigned_role}"])
    return lines


def rich_text(value: str) -> list[dict]:
    return [{"type": "text", "text": {"content": value}}]


def read_text(items: object) -> str:
    if not isinstance(items, list):
        return ""
    parts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        part = item.get("plain_text")
        if not part and isinstance(item.get("text"), dict):
            part = item["text"].get("content")
        if isinstance(part, str):
            parts.append(part)
    return "".join(parts)


def paragraph_text(block: dict) -> str:
    paragraph = block.get("paragraph")
    if block.get("type") != "paragraph" or block.get("archived") or block.get("in_trash"):
        return ""
    return read_text(paragraph.get("rich_text", [])) if isinstance(paragraph, dict) else ""


class NotionProvider:
    open_status = OPEN_STATUS

    def encode_recheck(self, record: RecheckRecord) -> str:
        return "\n".join([
            "Status: Closed" if record.passed else self.open_status,
            f"Recheck: {'PASS' if record.passed else 'FAIL'} (operator self-report)",
            f"Recheck event: {record.event_id}",
            f"Resolution comment: {record.resolution_reference}",
            f"Procedure: {record.procedure_version}",
            f"Rechecked at (UTC): {record.timestamp_utc}",
        ])

    def __init__(
        self, client: httpx.Client, parent_id: UUID, *,
        supervisor_ids: set[UUID] | None = None, demo_roles: bool = False,
    ):
        self.client = client
        self.parent_id = parent_id
        self.supervisor_ids = frozenset(supervisor_ids or ())
        self.demo_roles = demo_roles

    def request(self, method: str, path: str, **kwargs) -> dict:
        writing = method in {"POST", "PATCH"}
        try:
            response = self.client.request(method, path, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise NotionError("notion_connect") from None
        except httpx.RequestError:
            raise NotionError("notion_transport", ambiguous=writing) from None
        if not response.is_success:
            status = response.status_code
            throttled = status in {429, 529}
            retry_after = response.headers.get("retry-after", "")
            raise NotionError(
                f"notion_http_{status}",
                ambiguous=writing and not throttled and (status >= 500 or status == 409 or status < 400),
                retry_after=int(retry_after) if throttled and retry_after.isascii()
                and retry_after.isdecimal() and len(retry_after) <= 10 else None,
            )
        try:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
        except ValueError:
            pass
        raise NotionError("notion_invalid_response", ambiguous=writing)

    def pages(self, path: str, **filters: str) -> Iterator[dict]:
        params = {"page_size": "100", **filters}
        cursors = set()
        while True:
            page = self.request("GET", path, params=params)
            if not isinstance(page.get("results"), list) or not all(
                isinstance(item, dict) for item in page["results"]
            ):
                raise NotionError("notion_invalid_response")
            yield from page["results"]
            if page.get("has_more") is False:
                return
            cursor = page.get("next_cursor")
            if page.get("has_more") is not True or not isinstance(cursor, str) or cursor in cursors:
                raise NotionError("notion_invalid_cursor")
            cursors.add(cursor)
            params["start_cursor"] = cursor

    def blocks(self, remote_id: UUID) -> Iterator[dict]:
        return self.pages(f"/v1/blocks/{remote_id}/children")

    def check_access(self) -> None:
        page = self.request("GET", f"/v1/pages/{self.parent_id}")
        if page.get("object") != "page" or page.get("id") != str(self.parent_id) or page.get("in_trash"):
            raise NotionError("notion_parent_mismatch")
        next(self.blocks(self.parent_id), None)

    def find_failure(self, failure: Failure) -> UUID | None:
        matches = [
            block.get("id")
            for block in self.blocks(self.parent_id)
            if block.get("type") == "child_page"
            and (block.get("child_page") or {}).get("title") == failure_title(failure)
        ]
        if not matches:
            return None
        if len(matches) != 1:
            raise NotionError("notion_duplicate_marker")
        try:
            return UUID(matches[0])
        except (ValueError, TypeError, AttributeError):
            raise NotionError("notion_invalid_response") from None

    def create_failure(self, failure: Failure) -> UUID:
        page = self.request(
            "POST", "/v1/pages",
            json={
                "parent": {"type": "page_id", "page_id": str(self.parent_id)},
                "properties": {"title": {"type": "title", "title": rich_text(failure_title(failure))}},
                "children": [
                    {"type": "paragraph", "paragraph": {"rich_text": rich_text(line)}}
                    for line in failure_lines(failure)
                ],
            },
        )
        try:
            return UUID(page.get("id"))
        except (ValueError, TypeError, AttributeError):
            raise NotionError("notion_invalid_response", ambiguous=True) from None

    def matches_case_page(self, remote_id: UUID, failure: Failure) -> bool:
        page = self.request("GET", f"/v1/pages/{remote_id}")
        parent = page.get("parent") or {}
        properties = page.get("properties") or {}
        if (
            page.get("object") != "page" or page.get("id") != str(remote_id)
            or page.get("archived") or page.get("in_trash")
            or parent.get("type") != "page_id" or parent.get("page_id") != str(self.parent_id)
            or not any(
                prop.get("type") == "title" and read_text(prop.get("title", [])) == failure_title(failure)
                for prop in properties.values()
            )
        ):
            return False
        return True

    def confirm_failure(self, remote_id: UUID, failure: Failure) -> bool:
        if not self.matches_case_page(remote_id, failure):
            return False
        lines = {paragraph_text(block) for block in self.blocks(remote_id)}
        return set(failure_lines(failure)).issubset(lines)

    def get_resolution(self, remote_id: UUID, newer_than: datetime | None) -> Resolution | None:
        candidates = []
        for comment in self.pages("/v1/comments", block_id=str(remote_id)):
            if comment.get("object") != "comment" or comment.get("parent") != {
                "type": "page_id", "page_id": str(remote_id),
            }:
                continue
            prefix, separator, body = read_text(comment.get("rich_text", [])).partition(":")
            summary = " ".join(body.split())
            if not separator or prefix.strip().casefold() != "resolution" or not summary:
                continue
            author_ref = comment.get("created_by")
            if not isinstance(author_ref, dict):
                continue
            try:
                candidate = Resolution(
                    reference_id=comment.get("id"),
                    author_id=author_ref.get("id"),
                    summary=summary,
                    created_at=comment.get("created_time"),
                    edited_at=comment.get("last_edited_time"),
                    origin="demo_supervisor" if self.demo_roles else "authorized_supervisor",
                )
            except ValidationError:
                continue
            if candidate.author_id not in self.supervisor_ids or candidate.created_at.utcoffset() is None:
                continue
            if newer_than is None or candidate.created_at > newer_than:
                candidates.append(candidate)

        for match in sorted(candidates, key=lambda item: (item.created_at, item.reference_id), reverse=True):
            author = self.request("GET", f"/v1/users/{match.author_id}")
            if author.get("id") == str(match.author_id) and author.get("type") == "person":
                return match
        return None

    def status_block(self, remote_id: UUID, failure: Failure | None = None) -> UUID:
        if failure and not self.matches_case_page(remote_id, failure):
            raise NotionError("notion_case_mismatch")
        blocks = [(block, paragraph_text(block)) for block in self.blocks(remote_id)]
        if failure:
            lines = {line for _, line in blocks}
            versions = {line for line in lines if line.startswith("Procedure: ")}
            if versions != {f"Procedure: {failure.procedure_version}"}:
                raise NotionError("notion_procedure_changed")
            if not set(failure_lines(failure)[1:]).issubset(lines):
                raise NotionError("notion_case_mismatch")
        matches = [
            block for block, line in blocks if line.startswith("Status: ")
        ]
        if len(matches) != 1:
            raise NotionError("notion_status_block_mismatch")
        try:
            return UUID(matches[0]["id"])
        except (KeyError, ValueError, TypeError):
            raise NotionError("notion_invalid_response") from None

    def read_status(self, remote_id: UUID, block_id: UUID) -> str:
        block = self.request("GET", f"/v1/blocks/{block_id}")
        if (
            block.get("id") != str(block_id) or block.get("type") != "paragraph"
            or block.get("archived") or block.get("in_trash")
            or block.get("parent") != {"type": "page_id", "page_id": str(remote_id)}
        ):
            raise NotionError("notion_status_block_mismatch")
        return paragraph_text(block)

    def publish_recheck(self, block_id: UUID, status: str) -> None:
        self.request(
            "PATCH", f"/v1/blocks/{block_id}",
            json={"paragraph": {"rich_text": rich_text(status)}},
        )
