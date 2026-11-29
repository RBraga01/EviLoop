"""The existing regression suite exercises an explicitly seeded legacy case."""
from fastapi.testclient import TestClient

from verified_loop.app import DEFAULT_WORKFLOW, create_app
from verified_loop.store import CaseStore
from verified_loop.workflow import load_workflow


def case_app(db, provider=None, *, workflow=None, **options):
    if not db.exists():
        CaseStore(db, provider, workflow or load_workflow(DEFAULT_WORKFLOW))
    return create_app(db, provider, workflow=workflow, **options)


def local_client(app, base_url="http://localhost", auth=None, **options):
    client = TestClient(app, base_url=base_url, client=("127.0.0.1", 54321), **options)
    if auth:
        client.auth = auth
    return client


def case_state(client):
    run = client.get("/api/runs").raise_for_status().json()[0]
    return client.get("/api/runs/" + run["run_id"])
