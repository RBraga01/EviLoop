import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import Case, CaseView, Decision, Retry
from .notion import NOTION_VERSION, NotionError, NotionProvider, parse_page_id
from .provider import WorkItemProvider
from .store import CaseStore
from .workflow import Conflict, WorkflowDefinition, load_workflow

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_WORKFLOW = ROOT / "workflows/event-setup.json"


def notion_from_env() -> tuple[NotionProvider | None, httpx.Client | None]:
    token = os.getenv("NOTION_TOKEN", "").strip()
    parent = os.getenv("NOTION_PARENT_PAGE_ID", "").strip()
    if not token or not parent:
        return None, None
    try:
        parent_id = parse_page_id(parent)
    except ValueError:
        raise RuntimeError("NOTION_PARENT_PAGE_ID must be a Notion page UUID or link") from None
    try:
        supervisors = {
            UUID(item.strip()) for item in os.getenv("NOTION_SUPERVISOR_IDS", "").split(",")
            if item.strip()
        }
    except ValueError:
        raise RuntimeError("NOTION_SUPERVISOR_IDS must contain comma-separated Notion user UUIDs") from None
    client = httpx.Client(
        base_url="https://api.notion.com",
        headers={"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION},
        timeout=httpx.Timeout(5.0, connect=3.0),
    )
    return NotionProvider(
        client, parent_id, supervisor_ids=supervisors,
        demo_roles=os.getenv("NOTION_DEMO_ROLES", "").strip() == "1",
    ), client


def configured_origin() -> tuple[str, list[str]]:
    value = (os.getenv("EVILOOP_ORIGIN") or os.getenv("VERIFIED_LOOP_ORIGIN") or "").strip()
    loopback_hosts = ["localhost", "127.0.0.1"]
    if not value:
        return "", loopback_hosts
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if (
            not host or "*" in host or ":" in host
            or url.username is not None or url.password is not None
            or url.path not in {"", "/"} or url.query or url.fragment
            or not (url.scheme == "https" or (url.scheme == "http" and host in loopback_hosts))
        ):
            raise ValueError
    except ValueError:
        raise RuntimeError("EVILOOP_ORIGIN must be an HTTPS origin or an HTTP loopback origin") from None
    standard_port = 443 if url.scheme == "https" else 80
    authority = f"{host}:{port}" if port is not None and port != standard_port else host
    return f"{url.scheme}://{authority}", [host]


def create_app(
    db_path: Path | None = None,
    provider: WorkItemProvider | None = None,
    *,
    workflow: WorkflowDefinition | None = None,
    use_environment: bool = True,
    serve_frontend: bool = True,
) -> FastAPI:
    if use_environment:
        load_dotenv(ROOT / ".env")
    origin, hosts = configured_origin()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        selected_provider, client = (provider, None)
        if selected_provider is None and use_environment:
            selected_provider, client = notion_from_env()
        path = db_path or Path(
            os.getenv("EVILOOP_DB") or os.getenv("VERIFIED_LOOP_DB") or ROOT / ".local/verified-loop.sqlite3"
        )
        workflow_path = Path(os.getenv("EVILOOP_WORKFLOW", str(DEFAULT_WORKFLOW))) if use_environment else DEFAULT_WORKFLOW
        try:
            app.state.store = CaseStore(path, selected_provider, workflow or load_workflow(ROOT / workflow_path))
            yield
        finally:
            if client:
                client.close()

    app = FastAPI(
        title="EviLoop", lifespan=lifespan, docs_url=None, redoc_url=None,
        openapi_url=None,
    )

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts, www_redirect=False)

    @app.middleware("http")
    async def restrict_writes(request: Request, call_next):
        if request.method == "POST":
            supplied_origin = request.headers.get("origin")
            if supplied_origin and supplied_origin != (origin or str(request.base_url).rstrip("/")):
                return JSONResponse({"detail": "origin_forbidden"}, status_code=403)
            if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                return JSONResponse({"detail": "json_required"}, status_code=415)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/case", response_model=CaseView)
    def get_case(request: Request) -> Case:
        return request.app.state.store.get()

    @app.post("/api/decision/{choice_id}", response_model=CaseView)
    def choose(choice_id: str, action: Decision, request: Request) -> Case:
        try:
            return request.app.state.store.decide(action, choice_id)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/fail", response_model=CaseView)
    def fail(action: Decision, request: Request) -> Case:
        try:
            return request.app.state.store.decide(action, "fail")
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/pass", response_model=CaseView)
    def accept_pass(action: Decision, request: Request) -> Case:
        try:
            return request.app.state.store.decide(action, "pass")
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/retry", response_model=CaseView)
    def retry(action: Retry, request: Request) -> Case:
        try:
            return request.app.state.store.retry(action)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/refresh", response_model=CaseView)
    def refresh(action: Retry, request: Request) -> Case:
        try:
            return request.app.state.store.refresh(action)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/recheck-{result}", response_model=CaseView)
    def recheck(result: Literal["pass", "fail"], action: Decision, request: Request) -> Case:
        try:
            return request.app.state.store.recheck(action, result == "pass")
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    dist = ROOT / "apps/glasses/dist"
    if serve_frontend and dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


def main() -> int:
    load_dotenv(ROOT / ".env")
    try:
        provider, client = notion_from_env()
        if provider is None or client is None:
            print("BLOCKED: set NOTION_TOKEN and NOTION_PARENT_PAGE_ID locally")
            return 2
        with client:
            provider.check_access()
    except (ValueError, RuntimeError, NotionError) as error:
        print(f"BLOCKED: {error}")
        return 2
    print(f"PASS: authenticated Notion parent and block reads ({NOTION_VERSION}); write not tested")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
