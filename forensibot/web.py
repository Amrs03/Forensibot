"""Web page and JSON API: upload images, watch the agent work, approve or reject at the gate."""
from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from . import imaging
from .agent import Agent, ConfigurationError
from .config import KEY_HELP, ROOT, Settings

settings = Settings.load()
agent = Agent(settings)
app = FastAPI(title="ForensiBot", version="0.2.0")
_locks: Dict[str, threading.Lock] = {}
SAMPLES = ROOT / "samples"


def _need_code(code: Optional[str]) -> None:
    if settings.access_code and code != settings.access_code:
        raise HTTPException(401, "Access code required or wrong.")


def _lock(run_id: str) -> threading.Lock:
    return _locks.setdefault(run_id, threading.Lock())


_accepted: set = set()   # run ids handed to a worker; the worker may not have written anything yet


def _bg(fn, *a) -> None:
    threading.Thread(target=fn, args=a, daemon=True).start()


def _start_worker(case_dir: Path, goal: Optional[str], run_id: str) -> None:
    try:
        agent.start(case_dir, goal=goal, run_id=run_id)
    except Exception as exc:  # record, never lose the reason
        agent.store.add_audit(run_id, "system", "RUN_FAILED", "%s: %s" % (type(exc).__name__, exc))


def _check_ready() -> None:
    if not settings.api_key:
        raise HTTPException(503, "The server has no ANTHROPIC_API_KEY, so the live agent cannot run. "
                                 "Set it in .env and restart (see README). " + KEY_HELP)
    if agent.store.runs_today() >= settings.daily_run_cap:
        raise HTTPException(429, "Daily run limit reached (%d)." % settings.daily_run_cap)


@app.get("/api/health")
def health():
    return {"ok": True, "model": settings.model, "live_model_ready": bool(settings.api_key), "key_help": KEY_HELP,
            "email": "smtp" if settings.smtp_host else "outbox-only (not sent)",
            "access_code_required": bool(settings.access_code),
            "samples": sorted(p.name for p in SAMPLES.iterdir() if p.is_dir()) if SAMPLES.exists() else []}


@app.post("/api/runs")
async def create_run(files: List[UploadFile] = File(default=[]), goal: str = Form(""), reviewer_email: str = Form("reviewer@example.org"),
                     authorized: str = Form("true"), authorization_ref: str = Form("AUTH-UPLOAD"),
                     x_access_code: Optional[str] = Header(default=None)):
    _need_code(x_access_code)
    _check_ready()
    if not files:
        raise HTTPException(400, "Add at least one image.")
    if len(files) > settings.max_files:
        raise HTTPException(400, "Too many files (limit %d)." % settings.max_files)
    run_id = agent.store.new_run_id()
    folder = settings.output_dir / "uploads" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    limit = settings.max_file_mb * 1024 * 1024
    seen = set()
    for uf in files:
        name = Path(uf.filename or "upload").name.replace("\x00", "")[:120] or "upload"
        if name in seen or name == "case.json":
            name = "%d_%s" % (len(seen) + 1, name)
        seen.add(name)
        size = 0
        with open(folder / name, "wb") as out:
            while True:
                chunk = await uf.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    out.close()
                    shutil.rmtree(folder, ignore_errors=True)
                    raise HTTPException(413, "%s is larger than %d MB." % (name, settings.max_file_mb))
                out.write(chunk)
    import json
    ok = authorized.lower() in ("true", "1", "on", "yes")
    (folder / "case.json").write_text(json.dumps({
        "case_id": "UPLOAD-" + run_id[4:].upper(), "incident_type": "theft", "submitted_by": "web-user",
        "reviewer_email": reviewer_email.strip() or "reviewer@example.org",
        "authorization": {"authorized": ok, "reference": authorization_ref if ok else None,
                          "authorized_by": "web-form" if ok else None, "expires_at": "2099-01-01T00:00:00Z"}}), encoding="utf-8")
    _accepted.add(run_id)
    _bg(_start_worker, folder, goal.strip() or None, run_id)
    return {"run_id": run_id}


@app.post("/api/runs/sample/{name}")
def run_sample(name: str, x_access_code: Optional[str] = Header(default=None)):
    _need_code(x_access_code)
    _check_ready()
    src = (SAMPLES / name).resolve()
    if SAMPLES.resolve() not in src.parents or not src.is_dir():
        raise HTTPException(404, "No such sample.")
    run_id = agent.store.new_run_id()
    folder = settings.output_dir / "uploads" / run_id
    shutil.copytree(src, folder)
    _accepted.add(run_id)
    _bg(_start_worker, folder, None, run_id)
    return {"run_id": run_id}


def _view(run_id: str) -> Dict[str, Any]:
    rec = agent.store.load_run(run_id)
    audit = agent.store.audit(run_id)
    if not rec:
        if audit or run_id in _accepted:
            return {"run_id": run_id, "status": "starting", "audit": audit, "files": []}
        raise HTTPException(404, "Unknown run.")
    st = rec["state"]
    return {"run_id": run_id, "status": st["status"], "case_id": st["case"]["case_id"], "goal": st["goal"], "plan": st["plan"],
            "model": st["model"], "model_calls": st["model_calls"], "usage": st["usage"], "error": st["error"],
            "final_message": st["final_message"], "summary": st["summary"], "report": st["report"],
            "pending_approval": st["pending_approval"], "notifications": st["notifications"],
            "files": [{"file_id": k, "name": v["name"], "disposition": v["disposition"], "scores": v["scores"],
                       "queue": v.get("queue"), "note": v.get("note"), "readable": (v.get("validation") or {}).get("ok")}
                      for k, v in st["files"].items()], "audit": audit}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, x_access_code: Optional[str] = Header(default=None)):
    _need_code(x_access_code)
    return _view(run_id)


class Decision(BaseModel):
    decision: str
    note: str = ""
    reviewer: str = "web-reviewer"


@app.post("/api/runs/{run_id}/decision")
def decide(run_id: str, d: Decision, x_access_code: Optional[str] = Header(default=None)):
    _need_code(x_access_code)
    rec = agent.store.load_run(run_id)
    if not rec:
        raise HTTPException(404, "Unknown run.")
    if rec["state"]["status"] != "awaiting_approval":
        raise HTTPException(409, "This run is not waiting for a decision.")
    if not _lock(run_id).acquire(blocking=False):
        raise HTTPException(409, "A decision is already being processed.")

    def work():
        try:
            agent.resume(run_id, d.decision, d.note, d.reviewer)
        except Exception as exc:
            agent.store.add_audit(run_id, "system", "RUN_FAILED", "%s: %s" % (type(exc).__name__, exc))
        finally:
            _lock(run_id).release()
    # mark immediately so the page does not offer the buttons twice
    _bg(work)
    return {"accepted": True}


@app.get("/api/runs/{run_id}/report")
def report(run_id: str, x_access_code: Optional[str] = Header(default=None), code: Optional[str] = None):
    _need_code(x_access_code or code)
    rec = agent.store.load_run(run_id)
    pa = rec and (rec["state"].get("pending_approval") or rec["state"].get("report"))
    path = pa and (pa.get("report_path") or pa.get("path"))
    if not path or not Path(path).exists():
        raise HTTPException(404, "No report yet.")
    return FileResponse(path, media_type="application/pdf", filename=Path(path).name)


@app.get("/api/runs/{run_id}/files/{fid}/thumb")
def thumb(run_id: str, fid: str, x_access_code: Optional[str] = Header(default=None), code: Optional[str] = None):
    _need_code(x_access_code or code)
    rec = agent.store.load_run(run_id)
    f = rec and rec["state"]["files"].get(fid)
    if not f or not (f.get("validation") or {}).get("ok"):
        raise HTTPException(404, "No preview.")
    img = imaging.load_gray(Path(f["path"]))
    s = 220.0 / max(img.shape)
    small = cv2.resize(img, (max(int(img.shape[1] * s), 1), max(int(img.shape[0] * s), 1)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", small)
    return Response(buf.tobytes(), media_type="image/png")


@app.get("/", response_class=HTMLResponse)
def index():
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
