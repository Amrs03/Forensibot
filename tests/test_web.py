import io
import os
import time
from pathlib import Path

import pytest

from fake_model import FakeModel


@pytest.fixture()
def client(tmp_path, monkeypatch, samples):
    monkeypatch.setenv("FORENSIBOT_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-real-key")
    monkeypatch.delenv("FORENSIBOT_ACCESS_CODE", raising=False)
    import importlib
    from forensibot import web
    web = importlib.reload(web)
    web.agent._client = FakeModel("good")
    web.SAMPLES = samples
    from fastapi.testclient import TestClient
    return TestClient(web.app), web


def wait_for(c, rid, statuses, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = c.get("/api/runs/%s" % rid).json()
        if v["status"] in statuses:
            return v
        time.sleep(0.1)
    raise AssertionError("timeout, last status %s" % v["status"])


def test_sample_run_pause_and_approve_over_http(client):
    c, web = client
    assert c.get("/api/health").json()["live_model_ready"] is True
    rid = c.post("/api/runs/sample/mixed_case").json()["run_id"]
    v = wait_for(c, rid, {"awaiting_approval", "failed"})
    assert v["status"] == "awaiting_approval" and v["pending_approval"]["report_version"] == 1
    r = c.get("/api/runs/%s/report" % rid)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert c.get("/api/runs/%s/files/f1/thumb" % rid).headers["content-type"] == "image/png"
    assert c.get("/api/runs/%s/files/f7/thumb" % rid).status_code == 404       # corrupt file: no preview
    assert c.post("/api/runs/%s/decision" % rid, json={"decision": "approve", "note": ""}).status_code == 200
    v = wait_for(c, rid, {"completed", "failed"})
    assert v["status"] == "completed"
    assert c.post("/api/runs/%s/decision" % rid, json={"decision": "approve"}).status_code == 409


def png_bytes(arr):
    import cv2
    ok, buf = cv2.imencode(".png", arr)
    return buf.tobytes()


def test_upload_unexpected_inputs_do_not_crash(client):
    from forensibot import synth
    c, web = client
    good = png_bytes(synth.make_print(5, "good"))
    files = [("files", ("../../evil.png", io.BytesIO(good), "image/png")),                      # path traversal in the name
             ("files", ("face_photo.png", io.BytesIO(png_bytes(synth.make_non_print(3, "photo"))), "image/png")),
             ("files", ("empty.png", io.BytesIO(b""), "image/png")),
             ("files", ("notes.png", io.BytesIO(b"this is text, not an image"), "image/png")),
             ("files", ("same.png", io.BytesIO(good), "image/png"))]                            # identical bytes, other name
    rid = c.post("/api/runs", files=files, data={"goal": "Triage these", "authorized": "true"}).json()["run_id"]
    v = wait_for(c, rid, {"awaiting_approval", "failed"})
    assert v["status"] == "awaiting_approval"
    by = {f["name"]: f for f in v["files"]}
    assert "evil.png" in by and not any("/" in n for n in by)                                  # name was sanitised
    assert by["same.png"]["disposition"] == "duplicate_skipped"
    assert by["empty.png"]["disposition"] == "replacement_requested"
    assert by["notes.png"]["disposition"] == "replacement_requested"
    assert by["face_photo.png"]["queue"] == "recapture"
    assert by["evil.png"]["queue"] == "specialist_review"
    assert not (Path(web.settings.output_dir).parent / "evil.png").exists()


def test_zero_files_and_too_many(client):
    c, web = client
    assert c.post("/api/runs", data={"goal": "x"}).status_code == 400
    web.settings.max_files = 1
    files = [("files", ("a.png", io.BytesIO(b"x"), "image/png")), ("files", ("b.png", io.BytesIO(b"x"), "image/png"))]
    assert c.post("/api/runs", files=files).status_code == 400


def test_oversize_upload_rejected(client):
    c, web = client
    web.settings.max_file_mb = 1
    big = io.BytesIO(b"\0" * (2 * 1024 * 1024))
    r = c.post("/api/runs", files=[("files", ("big.png", big, "image/png"))])
    assert r.status_code == 413


def test_sample_path_traversal_blocked(client):
    c, web = client
    assert c.post("/api/runs/sample/..%2F..%2Fetc").status_code in (404, 422)
    assert c.post("/api/runs/sample/nope").status_code == 404


def test_no_api_key_gives_a_clear_503(client):
    c, web = client
    web.settings.api_key = ""
    r = c.post("/api/runs/sample/clean_case")
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"] and "0788802171" in r.json()["detail"]


def test_access_code_enforced(client):
    c, web = client
    web.settings.access_code = "secret"
    assert c.post("/api/runs/sample/clean_case").status_code == 401
    r = c.post("/api/runs/sample/clean_case", headers={"X-Access-Code": "secret"})
    assert r.status_code == 200


def test_daily_cap(client):
    c, web = client
    web.settings.daily_run_cap = 0
    assert c.post("/api/runs/sample/clean_case").status_code == 429


def test_index_page_is_served(client):
    c, web = client
    r = c.get("/")
    assert r.status_code == 200 and "ForensiBot" in r.text and "awaiting_approval" in r.text
