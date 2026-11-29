import os
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from contextlib import asynccontextmanager
from hmac import compare_digest
from ipaddress import ip_address
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import Case, CaseView, Decision, Retry, RunSummary, StartRun, TranscriptionRequest, WorkflowSummary
from .notion import NOTION_VERSION, NotionError, NotionProvider, parse_page_id
from .provider import WorkItemProvider
from .runs import RunNotFound, Runs
from .speech import MAX_AUDIO_BYTES, SpeechBusy, SpeechRecognizer
from .workflow import Conflict, WorkflowDefinition, load_workflow

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_WORKFLOW = ROOT / "workflows/event-setup.json"
LOOPBACK_HOSTS = ["localhost", "127.0.0.1"]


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
    if not value:
        return "", LOOPBACK_HOSTS
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if (
            not host or "*" in host or ":" in host
            or url.username is not None or url.password is not None
            or url.path not in {"", "/"} or url.query or url.fragment
            or not (url.scheme == "https" or (url.scheme == "http" and host in LOOPBACK_HOSTS))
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

    password = os.getenv("EVILOOP_ACCESS_PASSWORD", "")
    if password and (len(password) < 24 or not password.isascii() or not password.isprintable()):
        raise RuntimeError("EVILOOP_ACCESS_PASSWORD must have at least 24 printable ASCII characters")
    hosted = any(host not in LOOPBACK_HOSTS for host in hosts)
    auth_secret = b64encode(f"eviloop:{password}".encode()).decode() if password else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        notion_configured = use_environment and (
            provider is not None or (os.getenv("NOTION_TOKEN", "").strip() and
                                     os.getenv("NOTION_PARENT_PAGE_ID", "").strip())
        )
        if (hosted or notion_configured) and not auth_secret:
            raise RuntimeError("Set EVILOOP_ACCESS_PASSWORD for hosted access or Notion integration")
        selected_provider, client = (provider, None)
        if selected_provider is None and use_environment:
            selected_provider, client = notion_from_env()
        path = db_path or Path(
            os.getenv("EVILOOP_DB") or os.getenv("VERIFIED_LOOP_DB") or ROOT / ".local/verified-loop.sqlite3"
        )
        configured_workflow = os.getenv("EVILOOP_WORKFLOW") if use_environment else None
        try:
            if workflow is not None:
                definitions = [workflow]
            else:
                paths = [ROOT / configured_workflow] if configured_workflow else sorted((ROOT / "workflows").glob("*.json"))
                definitions = [load_workflow(path) for path in paths]
            app.state.runs = Runs(path, selected_provider, definitions)
            model = os.getenv("EVILOOP_STT_MODEL", "").strip() if use_environment else ""
            app.state.speech = SpeechRecognizer(Path(model)) if model else None
            yield
        finally:
            if client:
                client.close()

    app = FastAPI(
        title="EviLoop", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts, www_redirect=False)

    @app.middleware("http")
    async def restrict_access(request: Request, call_next):
        try:
            local = request.client is not None and ip_address(request.client.host).is_loopback
        except ValueError:
            local = False
        if not hosted and not local:
            return JSONResponse({"detail": "loopback_required"}, status_code=403)
        if hosted and not local and request.url.scheme != "https":
            return JSONResponse({"detail": "https_required"}, status_code=403)
        if auth_secret is not None:
            scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
            if scheme.lower() != "basic" or not supplied.isascii() or not compare_digest(supplied, auth_secret):
                return JSONResponse({"detail": "authentication_required"}, status_code=401, headers={
                    "WWW-Authenticate": 'Basic realm="EviLoop", charset="UTF-8"', "Cache-Control": "no-store",
                })
        if request.method == "POST":
            if request.url.path == "/api/transcribe":
                length = request.headers.get("content-length", "")
                if not length.isdecimal() or int(length) > 644_000:
                    return JSONResponse({"detail": "audio_body_too_large"}, status_code=413)
            supplied_origin = request.headers.get("origin")
            if supplied_origin and supplied_origin != (origin or str(request.base_url).rstrip("/")):
                return JSONResponse({"detail": "origin_forbidden"}, status_code=403)
            if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                return JSONResponse({"detail": "json_required"}, status_code=415)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        return JSONResponse({"detail": "invalid_request"}, status_code=422, headers={"Cache-Control": "no-store"})

    @app.exception_handler(Conflict)
    async def conflict(request: Request, error: Conflict):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(RunNotFound)
    async def not_found(request: Request, error: RunNotFound):
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.get("/api/capabilities")
    def capabilities(request: Request):
        return {"voice_notes": request.app.state.speech is not None}

    @app.post("/api/transcribe")
    def transcribe(action: TranscriptionRequest, request: Request):
        speech = request.app.state.speech
        if speech is None:
            raise HTTPException(503, detail="voice_unavailable")
        store = request.app.state.runs.get(action.case_id)
        case = store.get()
        store.engine.validate(case, action)
        if case.status != "CHECK_READY" or not any(choice.voice_note for choice in case.step.choices):
            raise Conflict("voice_note_not_available")
        try:
            audio = b64decode(action.pcm_base64, validate=True)
        except Base64Error:
            raise HTTPException(422, detail="invalid_audio") from None
        if not 0 < len(audio) <= MAX_AUDIO_BYTES or len(audio) % 2:
            raise HTTPException(422, detail="invalid_audio")
        try:
            text = speech.transcribe(audio)
        except SpeechBusy:
            raise HTTPException(503, detail="speech_busy") from None
        if not text or len(text) > 1000:
            raise HTTPException(422, detail="speech_unclear")
        return {"text": text}

    @app.get("/api/workflows", response_model=list[WorkflowSummary])
    def workflows(request: Request):
        return request.app.state.runs.workflows()

    @app.get("/api/runs", response_model=list[RunSummary])
    def list_runs(request: Request, unfinished: bool = False):
        return request.app.state.runs.list(unfinished)

    @app.post("/api/runs", response_model=CaseView)
    def start_run(action: StartRun, request: Request) -> Case:
        return request.app.state.runs.start(action.run_id, action.workflow_id)

    @app.get("/api/runs/{run_id}", response_model=CaseView)
    def get_run(run_id: UUID, request: Request) -> Case:
        return request.app.state.runs.get(run_id).get()

    @app.post("/api/decision/{choice_id}", response_model=CaseView)
    def choose(choice_id: str, action: Decision, request: Request) -> Case:
        return request.app.state.runs.get(action.case_id).decide(action, choice_id)

    @app.post("/api/fail", response_model=CaseView)
    def fail(action: Decision, request: Request) -> Case:
        return request.app.state.runs.get(action.case_id).decide(action, "fail")

    @app.post("/api/pass", response_model=CaseView)
    def accept_pass(action: Decision, request: Request) -> Case:
        return request.app.state.runs.get(action.case_id).decide(action, "pass")

    @app.post("/api/retry", response_model=CaseView)
    def retry(action: Retry, request: Request) -> Case:
        return request.app.state.runs.get(action.case_id).retry(action)

    @app.post("/api/refresh", response_model=CaseView)
    def refresh(action: Retry, request: Request) -> Case:
        return request.app.state.runs.get(action.case_id).refresh(action)

    @app.post("/api/recheck-{result}", response_model=CaseView)
    def recheck(result: Literal["pass", "fail"], action: Decision, request: Request) -> Case:
        if action.confirmed_note is not None:
            raise Conflict("confirmation_must_match_choice")
        return request.app.state.runs.get(action.case_id).recheck(action, result == "pass")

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
