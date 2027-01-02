"""Read-only live monitor for a ForensiBot install.

Serves the Angular dashboard and one Server-Sent-Events stream with:
  - system health of the Pi (temperature, CPU, memory, disk, services, addresses)
  - the list of runs
  - audit rows as they are written
  - the hardware attached to the Pi (hardware.py)
The live camera feed has its own routes and database connections (camera.py).

Two data sources:
  local     read the Pi directly (ForensiBot's SQLite database, opened read-only, and /proc). Only works on the Pi.
  postgres  read what publisher.py on the Pi pushed into Postgres. Works from any machine.
The source is "postgres" when MONITOR_PG_URL is set (in the environment or in .env next to this file).

It never writes to ForensiBot's database and never talks to the model.

updater.py and publisher.py import this file, so it must always load: a fault here stops the Pi from
updating itself. camera.py and hardware.py are extras and are only loaded inside try/except.

  python monitor.py     # env: MONITOR_PG_URL, MONITOR_SOURCE, MONITOR_DB, MONITOR_STATIC, MONITOR_HOST, MONITOR_PORT
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent


def _load_env() -> None:
    """KEY=VALUE lines from .env beside this file (or one level up); real environment variables win."""
    for f in (HERE / ".env", HERE.parent / ".env"):
        if f.is_file():
            for line in f.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())


_load_env()
PG_URL = os.environ.get("MONITOR_PG_URL", "")
SOURCE = os.environ.get("MONITOR_SOURCE") or ("postgres" if PG_URL else "local")
REPO = HERE.parents[2]  # extras/monitor/server -> the ForensiBot folder
DB = Path(os.environ.get("MONITOR_DB") or os.environ.get("FORENSIBOT_OUTPUT_DIR", str(REPO / "out"))).expanduser()
if DB.is_dir() or DB.suffix != ".db":
    DB = DB / "forensibot.db"
STATIC = Path(os.environ.get("MONITOR_STATIC", str(HERE.parent / "web" / "dist" / "web" / "browser")))
SERVICES = [s for s in os.environ.get("MONITOR_SERVICES", "forensibot,forensibot-publisher,forensibot-monitor,forensibot-updater").split(",") if s]
AUDIT_BACKLOG = 300
STATE = Path(os.environ.get("MONITOR_STATE", str(HERE.parent / "state")))  # written on the Pi, not committed
ALERTS_DB = STATE / "alerts.db"
VERSION_FILE = STATE / "deployed.json"
ALERT_BACKLOG = 50

app = FastAPI(title="ForensiBot monitor")


# ---------- database (read-only) ----------

def _db() -> Optional[sqlite3.Connection]:
    if not DB.exists():
        return None
    c = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=2)
    c.row_factory = sqlite3.Row
    return c


def _run_summary(row: sqlite3.Row) -> Dict[str, Any]:
    try:
        st = json.loads(row["state_json"] or "{}")
    except ValueError:
        st = {}
    files = []
    for fid, f in (st.get("files") or {}).items():
        scores = f.get("scores") or []
        files.append({
            "id": fid,
            "name": f.get("name"),
            "disposition": f.get("disposition"),
            "queue": f.get("queue"),
            "score": scores[-1] if scores else None,
            "attempts": f.get("attempts"),
            "problems": (f.get("validation") or {}).get("problems") or [],
        })
    return {
        "run_id": row["run_id"],
        "case_id": row["case_id"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "goal": st.get("goal"),
        "model": st.get("model"),
        "model_calls": st.get("model_calls"),
        "usage": st.get("usage"),
        "plan": st.get("plan") or [],
        "summary": st.get("summary"),
        "report_version": st.get("report_version"),
        "revisions": st.get("revisions"),
        "awaiting_approval": bool(st.get("pending_approval")),
        "error": st.get("error"),
        "files": files,
    }


def local_runs(limit: int = 50) -> List[Dict[str, Any]]:
    c = _db()
    if c is None:
        return []
    try:
        rows = c.execute(
            "SELECT run_id, case_id, status, state_json, created_at, updated_at "
            "FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [_run_summary(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        c.close()


def local_signature() -> str:
    c = _db()
    if c is None:
        return "none"
    try:
        r = c.execute("SELECT COUNT(*), COALESCE(MAX(updated_at), 0) FROM runs").fetchone()
        return "%s:%s" % (r[0], r[1])
    except sqlite3.Error:
        return "error"
    finally:
        c.close()


def local_audit(after_id: int, limit: int = 500) -> List[Dict[str, Any]]:
    c = _db()
    if c is None:
        return []
    try:
        if after_id < 0:  # backlog: the newest rows, returned oldest first
            rows = c.execute(
                "SELECT id, run_id, ts, actor, event, file_id, reason, message FROM audit "
                "ORDER BY id DESC LIMIT ?", (AUDIT_BACKLOG,)).fetchall()[::-1]
        else:
            rows = c.execute(
                "SELECT id, run_id, ts, actor, event, file_id, reason, message FROM audit "
                "WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        c.close()


# ---------- alerts (written by updater.py on the Pi) ----------

_ALERT_COLS = "id, ts, level, kind, title, message"


def _alerts_db(create: bool = False) -> Optional[sqlite3.Connection]:
    if not ALERTS_DB.exists():
        if not create:
            return None
        STATE.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(ALERTS_DB), timeout=5)
    c.row_factory = sqlite3.Row
    if create:
        c.execute("CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, "
                  "level TEXT, kind TEXT, title TEXT, message TEXT)")
    return c


def add_alert(level: str, kind: str, title: str, message: str = "") -> None:
    """level: info | success | warning | error."""
    c = _alerts_db(create=True)
    try:
        c.execute("INSERT INTO alerts (ts, level, kind, title, message) VALUES (?, ?, ?, ?, ?)",
                  (time.time(), level, kind, title, message))
        c.commit()
    finally:
        c.close()


def local_alerts(after_id: int, limit: int = 200) -> List[Dict[str, Any]]:
    c = _alerts_db()
    if c is None:
        return []
    try:
        if after_id < 0:
            rows = c.execute("SELECT %s FROM alerts ORDER BY id DESC LIMIT ?" % _ALERT_COLS, (ALERT_BACKLOG,)).fetchall()[::-1]
        else:
            rows = c.execute("SELECT %s FROM alerts WHERE id > ? ORDER BY id LIMIT ?" % _ALERT_COLS,
                             (after_id, limit)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        c.close()


def local_alerts_max() -> int:
    c = _alerts_db()
    if c is None:
        return 0
    try:
        return c.execute("SELECT COALESCE(MAX(id), 0) FROM alerts").fetchone()[0]
    except sqlite3.Error:
        return 0
    finally:
        c.close()


def deployed_version() -> Optional[Dict[str, Any]]:
    try:
        return json.loads(VERSION_FILE.read_text())
    except (OSError, ValueError):
        return None


# ---------- system health ----------

_cpu_prev: Optional[tuple] = None
_slow_cache: Dict[str, Any] = {"at": 0.0, "value": {}}


def _cpu_percent() -> Optional[float]:
    global _cpu_prev
    try:
        parts = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    except (OSError, ValueError):
        return None
    idle, total = parts[3] + parts[4], sum(parts)
    prev, _cpu_prev = _cpu_prev, (idle, total)
    if not prev or total == prev[1]:
        return None
    return round(100.0 * (1 - (idle - prev[0]) / (total - prev[1])), 1)


def _cmd(args: List[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _slow() -> Dict[str, Any]:
    """Things that cost a subprocess: refreshed every 10 s."""
    if time.time() - _slow_cache["at"] > 10:
        states = _cmd(["systemctl", "--user", "is-active"] + SERVICES).splitlines()
        _slow_cache["value"] = {
            "services": {n: (states[i] if i < len(states) else "unknown") for i, n in enumerate(SERVICES)},
            "addresses": _cmd(["hostname", "-I"]).split(),
            "wifi": _cmd(["iwgetid", "-r"]) or None,
        }
        _slow_cache["at"] = time.time()
    return _slow_cache["value"]


def local_system() -> Dict[str, Any]:
    out: Dict[str, Any] = {"time": time.time(), "hostname": socket.gethostname()}
    try:
        out["temp_c"] = round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000.0, 1)
    except (OSError, ValueError):
        out["temp_c"] = None
    out["cpu_percent"] = _cpu_percent()
    try:
        out["load"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        out["load"] = None
    try:
        mem = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines()}
        out["mem_total_mb"] = mem["MemTotal"] // 1024
        out["mem_used_mb"] = (mem["MemTotal"] - mem["MemAvailable"]) // 1024
    except (OSError, KeyError, ValueError, IndexError):
        out["mem_total_mb"] = out["mem_used_mb"] = None
    du = shutil.disk_usage(str(DB.parent if DB.parent.exists() else Path.home()))
    out["disk_total_gb"] = round(du.total / 1e9, 1)
    out["disk_used_gb"] = round(du.used / 1e9, 1)
    try:
        out["uptime_s"] = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError):
        out["uptime_s"] = None
    out["db_found"] = DB.exists()
    out["version"] = deployed_version()
    out.update(_slow())
    return out


# ---------- Postgres source (filled by publisher.py on the Pi) ----------

PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitor_system (
  hostname TEXT PRIMARY KEY, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), data JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS monitor_runs (
  run_id TEXT PRIMARY KEY, created_at DOUBLE PRECISION, updated_at DOUBLE PRECISION, data JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS monitor_audit (
  id BIGINT PRIMARY KEY, run_id TEXT, ts DOUBLE PRECISION, actor TEXT, event TEXT,
  file_id TEXT, reason TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS monitor_alerts (
  id BIGINT PRIMARY KEY, ts DOUBLE PRECISION, level TEXT, kind TEXT, title TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS monitor_hardware (
  hostname TEXT PRIMARY KEY, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), data JSONB NOT NULL);
"""
_AUDIT_COLS = "id, run_id, ts, actor, event, file_id, reason, message"
_pg_conn = None
_pg_lock = threading.Lock()


def pg_query(sql: str, params: tuple = ()) -> List[tuple]:
    """One query on a shared connection; reconnects once if the connection has gone away."""
    global _pg_conn
    import psycopg
    with _pg_lock:
        for attempt in (1, 2):
            try:
                if _pg_conn is None or _pg_conn.closed:
                    _pg_conn = psycopg.connect(PG_URL, autocommit=True, connect_timeout=15)
                    _pg_conn.execute(PG_SCHEMA)
                cur = _pg_conn.execute(sql, params)
                return cur.fetchall() if cur.description else []
            except psycopg.Error:
                try:
                    if _pg_conn is not None:
                        _pg_conn.close()
                except psycopg.Error:
                    pass
                _pg_conn = None
                if attempt == 2:
                    raise
    return []


def pg_runs(limit: int = 50) -> List[Dict[str, Any]]:
    return [r[0] for r in pg_query("SELECT data FROM monitor_runs ORDER BY created_at DESC LIMIT %s", (limit,))]


def pg_signature() -> str:
    r = pg_query("SELECT COUNT(*), COALESCE(MAX(updated_at), 0) FROM monitor_runs")[0]
    return "%s:%s" % (r[0], r[1])


def pg_audit(after_id: int, limit: int = 500) -> List[Dict[str, Any]]:
    if after_id < 0:
        rows = pg_query("SELECT %s FROM monitor_audit ORDER BY id DESC LIMIT %%s" % _AUDIT_COLS, (AUDIT_BACKLOG,))[::-1]
    else:
        rows = pg_query("SELECT %s FROM monitor_audit WHERE id > %%s ORDER BY id LIMIT %%s" % _AUDIT_COLS,
                        (after_id, limit))
    keys = _AUDIT_COLS.split(", ")
    return [dict(zip(keys, r)) for r in rows]


def pg_alerts(after_id: int, limit: int = 200) -> List[Dict[str, Any]]:
    if after_id < 0:
        rows = pg_query("SELECT %s FROM monitor_alerts ORDER BY id DESC LIMIT %%s" % _ALERT_COLS, (ALERT_BACKLOG,))[::-1]
    else:
        rows = pg_query("SELECT %s FROM monitor_alerts WHERE id > %%s ORDER BY id LIMIT %%s" % _ALERT_COLS,
                        (after_id, limit))
    keys = _ALERT_COLS.split(", ")
    return [dict(zip(keys, r)) for r in rows]


def pg_alerts_max() -> int:
    return pg_query("SELECT COALESCE(MAX(id), 0) FROM monitor_alerts")[0][0]


def pg_system() -> Optional[Dict[str, Any]]:
    rows = pg_query("SELECT data FROM monitor_system ORDER BY updated_at DESC LIMIT 1")
    return rows[0][0] if rows else None


def pg_hardware() -> Optional[Dict[str, Any]]:
    rows = pg_query("SELECT data FROM monitor_hardware ORDER BY updated_at DESC LIMIT 1")
    return rows[0][0] if rows else None


def local_hardware() -> Dict[str, Any]:
    import hardware  # an extra: loaded here so that a fault in it cannot stop this file from loading
    return hardware.inventory()


# ---------- source switch ----------

def _safe(fn, default, *args):
    try:
        return fn(*args)
    except Exception as exc:  # a database hiccup must not kill the stream
        print("monitor: %s failed: %s" % (fn.__name__, exc), flush=True)
        return default


def read_runs() -> List[Dict[str, Any]]:
    return _safe(pg_runs if SOURCE == "postgres" else local_runs, [])


def runs_signature() -> str:
    return _safe(pg_signature if SOURCE == "postgres" else local_signature, "error")


def read_audit(after_id: int) -> List[Dict[str, Any]]:
    return _safe(pg_audit if SOURCE == "postgres" else local_audit, [], after_id)


def local_audit_max() -> int:
    c = _db()
    if c is None:
        return 0
    try:
        return c.execute("SELECT COALESCE(MAX(id), 0) FROM audit").fetchone()[0]
    except sqlite3.Error:
        return 0
    finally:
        c.close()


def pg_audit_max() -> int:
    return pg_query("SELECT COALESCE(MAX(id), 0) FROM monitor_audit")[0][0]


def audit_max_id() -> int:
    return _safe(pg_audit_max if SOURCE == "postgres" else local_audit_max, 1 << 62)


def read_alerts(after_id: int) -> List[Dict[str, Any]]:
    return _safe(pg_alerts if SOURCE == "postgres" else local_alerts, [], after_id)


def alerts_max_id() -> int:
    return _safe(pg_alerts_max if SOURCE == "postgres" else local_alerts_max, 1 << 62)


def read_hardware() -> Optional[Dict[str, Any]]:
    return _safe(pg_hardware if SOURCE == "postgres" else local_hardware, None)


def read_system() -> Optional[Dict[str, Any]]:
    s = _safe(pg_system if SOURCE == "postgres" else local_system, None)
    if s is not None:
        s = dict(s, source=SOURCE, server_time=time.time())
    return s


# ---------- API ----------

POLL_SECONDS = 2.0 if SOURCE == "postgres" else 1.0


def _sse(event: str, data: Any) -> str:
    return "event: %s\ndata: %s\n\n" % (event, json.dumps(data, separators=(",", ":")))


@app.get("/api/snapshot")
def snapshot():
    return {"system": read_system(), "runs": read_runs(), "audit": read_audit(-1), "alerts": read_alerts(-1),
            "hardware": read_hardware()}


@app.get("/api/stream")
async def stream(request: Request):
    async def gen():
        call = asyncio.to_thread  # database reads may be network calls; keep them off the event loop
        yield "retry: 3000\n\n"
        backlog = await call(read_audit, -1)
        last_id = backlog[-1]["id"] if backlog else 0
        sig = await call(runs_signature)
        system = await call(read_system)
        if system:
            yield _sse("system", system)
        yield _sse("runs", await call(read_runs))
        yield _sse("audit", {"reset": True, "rows": backlog})
        alerts = await call(read_alerts, -1)
        last_alert = alerts[-1]["id"] if alerts else 0
        yield _sse("alerts", {"reset": True, "rows": alerts})
        hardware = await call(read_hardware)
        yield _sse("hardware", hardware)
        tick = 0
        while True:
            await asyncio.sleep(POLL_SECONDS)
            if await request.is_disconnected():
                return
            tick += 1
            rows = await call(read_audit, last_id)
            if rows:
                last_id = rows[-1]["id"]
                yield _sse("audit", {"reset": False, "rows": rows})
            alerts = await call(read_alerts, last_alert)
            if alerts:
                last_alert = alerts[-1]["id"]
                yield _sse("alerts", {"reset": False, "rows": alerts})
            elif tick % 30 == 0 and await call(alerts_max_id) < last_alert:  # the alert store was reset
                alerts = await call(read_alerts, -1)
                last_alert = alerts[-1]["id"] if alerts else 0
                yield _sse("alerts", {"reset": True, "rows": alerts})
            new_sig = await call(runs_signature)
            if new_sig != sig and new_sig != "error":
                # ForensiBot's database was reset (ids start again): reload the log from scratch
                if await call(audit_max_id) < last_id:
                    backlog = await call(read_audit, -1)
                    last_id = backlog[-1]["id"] if backlog else 0
                    yield _sse("audit", {"reset": True, "rows": backlog})
                sig = new_sig
                yield _sse("runs", await call(read_runs))
            if tick % 30 == 0:  # something may have been plugged in or pulled out
                fresh = await call(read_hardware)
                if fresh != hardware:
                    hardware = fresh
                    yield _sse("hardware", hardware)
            if tick % 2 == 0 or SOURCE == "postgres":
                system = await call(read_system)
                if system:
                    yield _sse("system", system)
            else:
                yield ": keep-alive\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- live camera feed (an extra: the dashboard must start without it) ----------

try:
    import camera
    app.include_router(camera.router)
except Exception as exc:
    print("monitor: the camera feed is not available: %s" % exc, flush=True)


if STATIC.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC), html=True), name="static")


if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("MONITOR_HOST", "127.0.0.1"),
                port=int(os.environ.get("MONITOR_PORT", "8080")), log_level="warning")
