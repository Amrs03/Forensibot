"""Runs on the Pi: copies ForensiBot's runs, audit log, the Pi's health and its attached hardware into
Postgres, so the dashboard can be watched from any machine. Reads ForensiBot's SQLite read-only.
It also starts the live camera feed (camera.py), which runs beside it and cannot stop it.

  python publisher.py          # needs MONITOR_PG_URL (environment or .env next to this file)
"""
from __future__ import annotations

import json
import socket
import sys
import time

import psycopg
from psycopg.types.json import Jsonb

import monitor as m

SYSTEM_EVERY = 5.0   # seconds between health updates
LOOP_EVERY = 2.0     # seconds between checks for new runs / audit rows
HARDWARE_EVERY = 30.0  # seconds between looks at what is attached to the Pi
AUDIT_COLS = "id, run_id, ts, actor, event, file_id, reason, message"


def push_system(c: psycopg.Connection) -> None:
    s = m.local_system()
    c.execute("INSERT INTO monitor_system (hostname, updated_at, data) VALUES (%s, now(), %s) "
              "ON CONFLICT (hostname) DO UPDATE SET updated_at = now(), data = EXCLUDED.data",
              (s["hostname"], Jsonb(s)))


def push_hardware(c: psycopg.Connection, last):
    """Sends the list of attached hardware when it has changed; returns the list now stored.

    The list is an extra: nothing here may raise, so a fault in it cannot stop the other reports.
    (If the connection itself has gone, the next health report notices and reconnects.)
    """
    try:
        import hardware
        found = hardware.inventory()
        if found != last:
            c.execute("INSERT INTO monitor_hardware (hostname, updated_at, data) VALUES (%s, now(), %s) "
                      "ON CONFLICT (hostname) DO UPDATE SET updated_at = now(), data = EXCLUDED.data",
                      (socket.gethostname(), Jsonb(found)))
        return found
    except Exception as exc:
        print("publisher: the hardware list was skipped: %s" % (str(exc).strip().splitlines() or [type(exc).__name__])[0], flush=True)
        return last


def push_runs(c: psycopg.Connection) -> None:
    runs = m.local_runs(200)
    with c.cursor() as cur:
        cur.executemany(
            "INSERT INTO monitor_runs (run_id, created_at, updated_at, data) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (run_id) DO UPDATE SET updated_at = EXCLUDED.updated_at, data = EXCLUDED.data "
            "WHERE monitor_runs.updated_at IS DISTINCT FROM EXCLUDED.updated_at",
            [(r["run_id"], r["created_at"], r["updated_at"], Jsonb(r)) for r in runs])
    ids = [r["run_id"] for r in runs]
    c.execute("DELETE FROM monitor_runs WHERE NOT (run_id = ANY(%s))", (ids,))


def push_audit(c: psycopg.Connection, last_id: int) -> int:
    while True:
        rows = m.local_audit(last_id, 500)
        if not rows:
            return last_id
        with c.cursor() as cur:
            cur.executemany(
                "INSERT INTO monitor_audit (%s) VALUES (%%s, %%s, %%s, %%s, %%s, %%s, %%s, %%s) "
                "ON CONFLICT (id) DO NOTHING" % AUDIT_COLS,
                [tuple(r[k] for k in AUDIT_COLS.split(", ")) for r in rows])
        last_id = rows[-1]["id"]


def push_alerts(c: psycopg.Connection, last_id: int) -> int:
    while True:
        rows = m.local_alerts(last_id, 200)
        if not rows:
            return last_id
        with c.cursor() as cur:
            cur.executemany(
                "INSERT INTO monitor_alerts (id, ts, level, kind, title, message) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (id) DO NOTHING",
                [(r["id"], r["ts"], r["level"], r["kind"], r["title"], r["message"]) for r in rows])
        last_id = rows[-1]["id"]


def session() -> None:
    with psycopg.connect(m.PG_URL, autocommit=True, connect_timeout=15) as c:
        c.execute(m.PG_SCHEMA)
        last_id = c.execute("SELECT COALESCE(MAX(id), 0) FROM monitor_audit").fetchone()[0]
        last_alert = c.execute("SELECT COALESCE(MAX(id), 0) FROM monitor_alerts").fetchone()[0]
        sig, next_system = None, 0.0
        hardware, next_hardware = None, 0.0
        print("publisher: connected, audit synced up to id %d" % last_id, flush=True)
        while True:
            if m.local_audit_max() < last_id:
                # ForensiBot's database was replaced: start the copy again
                print("publisher: local database was reset, clearing the copy", flush=True)
                c.execute("TRUNCATE monitor_audit, monitor_runs")
                last_id, sig = 0, None
            last_id = push_audit(c, last_id)
            if m.local_alerts_max() < last_alert:
                c.execute("TRUNCATE monitor_alerts")
                last_alert = 0
            last_alert = push_alerts(c, last_alert)
            new_sig = m.local_signature()
            if new_sig != sig:
                push_runs(c)
                sig = new_sig
            if time.time() >= next_system:
                push_system(c)
                next_system = time.time() + SYSTEM_EVERY
            if time.time() >= next_hardware:
                hardware = push_hardware(c, hardware)
                next_hardware = time.time() + HARDWARE_EVERY
            time.sleep(LOOP_EVERY)


def start_camera() -> None:
    """The live camera feed is an extra: whatever goes wrong in it, the reports above carry on."""
    try:
        import camera
        camera.start_publisher()
    except Exception as exc:
        print("publisher: the camera feed was not started: %s" % exc, flush=True)


def main() -> None:
    if not m.PG_URL:
        sys.exit("publisher: MONITOR_PG_URL is not set")
    start_camera()
    delay = 2
    while True:
        try:
            session()
        except (psycopg.Error, OSError) as exc:
            print("publisher: %s; retrying in %ds" % (str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__, delay), flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 60)
        else:
            delay = 2


if __name__ == "__main__":
    main()
