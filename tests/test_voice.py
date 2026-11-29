from base64 import b64encode
from uuid import UUID, uuid4

from case_fixtures import local_client
from verified_loop.app import create_app

from test_first_run import decide, start


class TestSpeech:
    __test__ = False

    def transcribe(self, audio):
        return "check the spare cable" if any(audio) else ""


def note_payload(run):
    return {key: run[key] for key in ("case_id", "revision", "procedure_version")}


def stored_notes(app, run):
    with app.state.runs.get(UUID(run["case_id"])).db() as db:
        return list(db.execute("SELECT confirmed_note FROM evidence WHERE confirmed_note IS NOT NULL"))


def test_voice_review_never_writes_and_confirm_is_idempotent(tmp_path):
    db_path = tmp_path / "cases.sqlite3"
    app = create_app(db_path, use_environment=False)
    with local_client(app) as api:
        app.state.speech = TestSpeech()
        assert api.get("/api/capabilities").json() == {"voice_notes": True}
        run = start(api, "team-handoff", uuid4()).raise_for_status().json()
        invalid_step = {**note_payload(run), "pcm_base64": "AQI="}
        assert api.post("/api/transcribe", json=invalid_step).status_code == 409
        run = decide(api, run, "extra-note")
        payload = note_payload(run)
        assert api.post("/api/transcribe", json={**payload, "pcm_base64": ":bad"}).status_code == 422
        assert api.post("/api/transcribe", json={**payload, "pcm_base64": "AQ=="}).status_code == 422
        assert api.post("/api/transcribe", json={**payload, "pcm_base64": "AAA="}).status_code == 422
        result = api.post("/api/transcribe", json={**payload, "pcm_base64": b64encode(b"1234").decode()})
        assert result.json() == {"text": "check the spare cable"}
        assert result.headers["cache-control"] == "no-store"
        assert not stored_notes(app, run)
        assert api.get(f"/api/runs/{run['case_id']}").json() == run
        event = {**payload, "event_id": str(uuid4())}
        route = "/api/decision/voice-note"
        assert api.post(route, json=event).status_code == 409
        confirmation = {**event, "confirmed_note": result.json()["text"]}
        saved = api.post(route, json=confirmation).raise_for_status().json()
        assert saved["step"]["id"] == "acknowledge"
        assert saved["step_number"] == 3
        assert api.post(route, json=confirmation).json() == saved
        assert api.post(route, json={**confirmation, "confirmed_note": "different content"}).status_code == 409
        assert [row[0] for row in stored_notes(app, run)] == ["check the spare cable"]

    restarted = create_app(db_path, use_environment=False)
    with local_client(restarted) as api:
        assert api.get("/api/capabilities").json() == {"voice_notes": False}
        assert api.get(f"/api/runs/{run['case_id']}").json() == saved
        assert [row[0] for row in stored_notes(restarted, run)] == ["check the spare cable"]


def test_external_note_confirmation_does_not_create_a_note(tmp_path):
    app = create_app(tmp_path / "cases.sqlite3", use_environment=False)
    with local_client(app) as api:
        run = start(api, "team-handoff", uuid4()).raise_for_status().json()
        run = decide(api, run, "extra-note")
        payload = {**note_payload(run), "event_id": str(uuid4()), "confirmed_note": "Should not be saved"}
        assert api.post("/api/decision/note-recorded", json=payload).status_code == 409
        assert decide(api, run, "note-recorded")["step"]["id"] == "acknowledge"
        assert not stored_notes(app, run)


def test_transcription_rejects_oversize_body_without_reflecting_input(tmp_path):
    with local_client(create_app(tmp_path / "cases.sqlite3", use_environment=False)) as api:
        response = api.post("/api/transcribe", json={"pcm_base64": "a" * 650_000})
        assert response.status_code == 413
        assert len(response.content) < 100
