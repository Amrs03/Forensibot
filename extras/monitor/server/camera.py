"""Live camera feed for the monitor.

The Pi cannot be reached from outside its own network, so pictures travel like everything else on the dashboard:

  Pi camera --rpicam-vid--> publisher.py --> Postgres (one row: the newest picture) --> monitor.py --> the page

The camera only runs while a dashboard is showing the feed. A dashboard says so by keeping its row in
monitor_camera_viewers fresh; the Pi reads that table every few seconds, starts rpicam-vid when it finds a
viewer and stops it soon after the last one has gone. The picture is removed from the database when it stops.

Both tables are UNLOGGED: pictures never reach the database's write-ahead log or its history, and a database
restart simply empties them.

This file is an extra. monitor.py and publisher.py load it inside try/except and it keeps its own database
connections, so a fault here cannot stop the health reports, the dashboard or the updater. Keep it that way.

  Pi side:    start_publisher()            called once by publisher.py
  page side:  router (/api/camera/...)     added to the app by monitor.py

Settings (environment or .env; all optional):
  MONITOR_CAMERA             on the Pi: "off" leaves the camera alone                            (on)
  MONITOR_CAMERA_WIDTH, MONITOR_CAMERA_HEIGHT    picture size in pixels                          (640, 360)
  MONITOR_CAMERA_FPS         pictures sent each second                                           (2)
  MONITOR_CAMERA_QUALITY     JPEG quality, 1 to 100                                              (50)
  MONITOR_CAMERA_CMD         on the Pi: another command that writes JPEG pictures to its output  (rpicam-vid)
  MONITOR_CAMERA_ALLOW_LAN   on the dashboard: "1" shows the feed to other devices too           (localhost only)
"""
from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse


def _number(name: str, default: float, low: float, high: float) -> float:
    try:
        return min(high, max(low, float(os.environ.get(name, "").strip() or default)))
    except ValueError:
        return default


def _flag(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip().lower()
    return default if not value else value not in ("0", "off", "no", "false")


def _pg_url() -> str:
    return os.environ.get("MONITOR_PG_URL", "")


def _short(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0][:200] if text else type(exc).__name__


def log(msg: str) -> None:
    print("camera: %s" % msg, flush=True)


def _connect():
    """A database connection that gives up on a dead network within about half a minute.

    Without these limits a statement sent into a network that has just gone away can wait many minutes,
    and on the Pi the camera would stay on for all of that time.
    """
    import psycopg

    return psycopg.connect(_pg_url(), autocommit=True, connect_timeout=15, keepalives=1, keepalives_idle=15,
                           keepalives_interval=5, keepalives_count=3, tcp_user_timeout=20000)


WIDTH = int(_number("MONITOR_CAMERA_WIDTH", 640, 64, 4608))
HEIGHT = int(_number("MONITOR_CAMERA_HEIGHT", 360, 64, 2592))
FPS = _number("MONITOR_CAMERA_FPS", 2, 0.2, 10)
QUALITY = int(_number("MONITOR_CAMERA_QUALITY", 50, 1, 100))
CAPTURE_FPS = 10          # what the camera itself runs at; the newest picture is sent FPS times a second

VIEWER_BEAT = 4.0         # a dashboard refreshes its viewer row this often (seconds)
VIEWER_TTL = 15           # the Pi ignores viewer rows older than this
VIEWER_POLL = 3.0         # the Pi counts viewers this often
GRACE = 6.0               # the camera keeps running this long after the last viewer, in case the page reloads
RETRY = 8.0               # wait before starting a camera command that has just failed
STALL = 12.0              # a running camera that sends nothing for this long is started again
HUB_POLL = 0.3            # a dashboard asks the database for a new picture this often
LINGER = 3.0              # a dashboard stops watching this long after its last page closed the feed
PI_SILENT = 20.0          # the Pi's camera row older than this means the Pi is not answering
STALE = 6.0               # a "live" feed whose newest picture is older than this is shown as waiting

SCHEMA = """
CREATE UNLOGGED TABLE IF NOT EXISTS monitor_camera (
  hostname TEXT PRIMARY KEY, seq BIGINT NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  state TEXT NOT NULL DEFAULT 'idle', message TEXT, width INT, height INT, frame_at TIMESTAMPTZ, frame BYTEA);
CREATE UNLOGGED TABLE IF NOT EXISTS monitor_camera_viewers (
  viewer TEXT PRIMARY KEY, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
"""
_FRESH_VIEWERS = "SELECT count(*) FROM monitor_camera_viewers WHERE updated_at > now() - interval '%d seconds'" % VIEWER_TTL


# ---------- JPEG pictures in a byte stream ----------

SOI, EOI = b"\xff\xd8", b"\xff\xd9"
MAX_PICTURE = 8 * 1024 * 1024
_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}   # the markers that carry the picture size


def _picture_end(buf: bytearray) -> Tuple[int, Optional[Tuple[int, int]]]:
    """Where the JPEG picture at the start of `buf` ends, and its (width, height).

    Returns (end, size) with end > 0, (0, None) when more bytes are needed, or (-1, None) when `buf`
    does not start with a picture. The header is walked segment by segment because a header may hold
    the bytes FF D9 (a thumbnail, for one); the compressed data after it cannot.
    """
    i, n, size = 2, len(buf), None
    while True:
        if i + 4 > n:
            return 0, None
        if buf[i] != 0xFF:
            return -1, None
        marker = buf[i + 1]
        if marker == 0xFF:                                           # padding
            i += 1
            continue
        if marker in (0x00, 0xD9):
            return -1, None
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:          # markers without a length
            i += 2
            continue
        length = (buf[i + 2] << 8) | buf[i + 3]
        if length < 2:
            return -1, None
        if marker in _SOF:
            if i + 9 > n:
                return 0, None
            size = ((buf[i + 7] << 8) | buf[i + 8], (buf[i + 5] << 8) | buf[i + 6])
        if marker == 0xDA:                                           # start of the compressed data
            end = buf.find(EOI, i + 2 + length)
            return (end + 2, size) if end >= 0 else (0, None)
        i += 2 + length


def take_pictures(buf: bytearray) -> List[Tuple[bytes, Optional[Tuple[int, int]]]]:
    """Cut the complete JPEG pictures out of `buf` (the camera writes them one after another).

    What is left in `buf` is the start of a picture that has not fully arrived yet.
    """
    out: List[Tuple[bytes, Optional[Tuple[int, int]]]] = []
    while True:
        start = buf.find(SOI)
        if start < 0:
            del buf[:-1]                 # the last byte may be the first half of a start marker
            return out
        if start:
            del buf[:start]
        end, size = _picture_end(buf)
        if end > 0:
            out.append((bytes(buf[:end]), size))
            del buf[:end]
        elif end < 0 or len(buf) > MAX_PICTURE:
            del buf[:2]                  # not a picture after all: look for the next start
        else:
            return out


# ---------- Pi side: the camera command ----------

def camera_command(simple: bool = False) -> Optional[List[str]]:
    """The command that writes JPEG pictures to its output, or None when the Pi has no camera program."""
    custom = os.environ.get("MONITOR_CAMERA_CMD", "").strip()
    if custom:
        return shlex.split(custom)
    exe = shutil.which("rpicam-vid") or shutil.which("libcamera-vid")
    if not exe:
        return None
    cmd = [exe, "-t", "0", "-n", "--codec", "mjpeg", "--width", str(WIDTH), "--height", str(HEIGHT), "-o", "-"]
    if not simple:
        cmd += ["--framerate", str(CAPTURE_FPS), "-q", str(QUALITY), "--flush"]
    return cmd


class Capture:
    """Runs the camera command and remembers the newest picture it wrote."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._picture: Optional[bytes] = None
        self._size: Optional[Tuple[int, int]] = None
        self._count = 0
        self._errors: Deque[str] = deque(maxlen=6)
        self._readers: Tuple[threading.Thread, ...] = ()
        self.started_at = 0.0
        self.picture_at = 0.0            # 0 until the command has written its first picture
        self.simple = False              # True while the shortest option list is in use (the full one failed)

    @property
    def started(self) -> bool:
        return self._proc is not None

    def running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def start(self) -> None:
        cmd = camera_command(self.simple)
        if cmd is None:
            raise OSError("no camera program (rpicam-vid) was found on the Pi")
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with self._lock:
            self._proc, self._picture, self._size = proc, None, None
            self._errors.clear()
            self.started_at, self.picture_at = time.monotonic(), 0.0
        self._readers = (
            threading.Thread(target=self._read_pictures, args=(proc,), name="camera-out", daemon=True),
            threading.Thread(target=self._read_errors, args=(proc,), name="camera-err", daemon=True))
        for reader in self._readers:
            reader.start()

    def stop(self) -> None:
        with self._lock:
            proc, self._proc, self._picture = self._proc, None, None
            readers, self._readers = self._readers, ()
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=4)
            for reader, pipe in zip(readers, (proc.stdout, proc.stderr)):
                reader.join(timeout=2)
                if not reader.is_alive():        # never close a pipe that is still being read
                    pipe.close()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    def newest(self) -> Tuple[int, Optional[bytes], Optional[Tuple[int, int]]]:
        with self._lock:
            return self._count, self._picture, self._size

    def problem(self) -> str:
        """Why the command ended, in the command's own words."""
        proc, readers = self._proc, self._readers
        code = proc.poll() if proc is not None else None
        if code is not None and readers:
            readers[1].join(timeout=1)           # let the command's last lines arrive
        with self._lock:
            lines = list(self._errors)
        text = " | ".join(lines[-3:]) or "the camera program wrote no error message"
        return ("%s (exit code %s)" % (text, code) if code is not None else text)[:500]

    def _read_pictures(self, proc: subprocess.Popen) -> None:
        buf = bytearray()
        try:
            while True:
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    return
                buf += chunk
                for picture, size in take_pictures(buf):
                    with self._lock:
                        if self._proc is not proc:
                            return
                        self._picture, self._size = picture, size
                        self._count += 1
                        self.picture_at = time.monotonic()
        except (OSError, ValueError):
            return

    def _read_errors(self, proc: subprocess.Popen) -> None:
        try:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    with self._lock:
                        if self._proc is proc:
                            self._errors.append(line[:240])
        except (OSError, ValueError):
            return


# ---------- Pi side: sending pictures ----------

_REPORT = (
    "INSERT INTO monitor_camera (hostname, updated_at, state, message) VALUES (%s, now(), %s, %s) "
    "ON CONFLICT (hostname) DO UPDATE SET updated_at = now(), state = EXCLUDED.state, message = EXCLUDED.message, "
    "frame = NULL, frame_at = NULL")
_SEND = (
    "INSERT INTO monitor_camera (hostname, seq, updated_at, frame_at, width, height, state, message, frame) "
    "VALUES (%s, (extract(epoch FROM clock_timestamp()) * 1000)::bigint, now(), now(), %s, %s, 'live', NULL, %b) "
    "ON CONFLICT (hostname) DO UPDATE SET seq = EXCLUDED.seq, updated_at = now(), frame_at = now(), "
    "width = EXCLUDED.width, height = EXCLUDED.height, state = 'live', message = NULL, frame = EXCLUDED.frame "
    "RETURNING (" + _FRESH_VIEWERS + ")")


def _publisher_session(capture: Capture) -> None:
    host = socket.gethostname()
    interval = 1.0 / FPS
    with _connect() as c:
        c.execute(SCHEMA)
        c.execute("ALTER TABLE monitor_camera ALTER COLUMN frame SET STORAGE EXTERNAL")   # JPEG does not compress
        c.execute("DELETE FROM monitor_camera_viewers WHERE updated_at < now() - interval '1 hour'")

        def report(state: str, message: Optional[str]) -> None:
            c.execute(_REPORT, (host, state, message))

        report("idle", None)
        log("ready; the camera starts when a dashboard shows the feed")
        viewers, checked, seen = 0, 0.0, 0.0     # fresh viewer rows, when they were counted, when one was last seen
        sent, reported, retry_at = 0, 0.0, 0.0   # newest picture sent, last status written, earliest restart
        trouble = ""                             # the last failure, repeated while waiting to retry
        while True:
            now = time.monotonic()
            if now - checked >= VIEWER_POLL:
                viewers, checked = c.execute(_FRESH_VIEWERS).fetchone()[0], now
            if viewers:
                seen = now
            else:
                if capture.started and now - seen > GRACE:
                    capture.stop()
                    report("idle", None)         # also removes the last picture from the database
                    log("stopped: nobody is watching")
                time.sleep(interval if capture.started else VIEWER_POLL)
                continue

            if not _flag("MONITOR_CAMERA", True):
                state, note = "off", "The camera feed is switched off on the Pi (MONITOR_CAMERA=off)."
            elif camera_command() is None:
                state, note = "unavailable", "The Pi has no camera program: rpicam-vid was not found."
            else:
                state, note = "", ""
            if state:
                if now - reported >= VIEWER_POLL:
                    report(state, note)
                    reported = now
                time.sleep(1)
                continue

            if not capture.started:
                if now >= retry_at:
                    try:
                        capture.start()
                    except OSError as exc:
                        trouble, retry_at = "The camera program could not be started: %s" % _short(exc), now + RETRY
                        report("error", trouble)
                    else:
                        report("starting", None)
                        log("started for %d viewer(s)" % viewers)
                    reported = now
                elif now - reported >= VIEWER_POLL:
                    report("error", trouble)
                    reported = now
            elif not capture.running():          # the command ended by itself
                trouble = capture.problem()
                quick = capture.picture_at == 0 and now - capture.started_at < 6
                capture.stop()
                if quick and not capture.simple and not os.environ.get("MONITOR_CAMERA_CMD", "").strip():
                    capture.simple, retry_at = True, now       # once more at once, with the shortest option list
                else:
                    if quick:
                        capture.simple = False                 # the options were not the reason
                    retry_at = now + RETRY
                report("error", trouble)
                reported = now
                log("the camera program ended: %s" % trouble)
            else:
                count, picture, size = capture.newest()
                if picture is not None and count != sent:
                    w, h = size or (None, None)
                    viewers = c.execute(_SEND, (host, w, h, picture)).fetchone()[0]
                    sent, checked, reported = count, now, now
                elif now - max(capture.started_at, capture.picture_at) > STALL:
                    trouble, retry_at = "The camera stopped sending pictures; starting it again.", now + 2
                    capture.stop()
                    report("error", trouble)
                    reported = now
                    log(trouble)
                elif capture.picture_at == 0 and now - reported >= VIEWER_POLL:
                    report("starting", None)
                    reported = now
            time.sleep(max(0.05, interval - (time.monotonic() - now)))


def _publisher_main() -> None:
    capture = Capture()
    delay = 5.0
    while True:
        began = time.monotonic()
        try:
            _publisher_session(capture)
        except Exception as exc:                 # the feed is an extra: log, wait, try again
            log("%s; trying again in %ds" % (_short(exc), delay))
        finally:
            try:
                capture.stop()
            except Exception:
                pass
        if time.monotonic() - began > 120:
            delay = 5.0
        time.sleep(delay)
        delay = min(delay * 2, 60.0)


def start_publisher() -> None:
    """Pi side, called once by publisher.py: watch for viewers in a background thread and return at once."""
    if not _pg_url():
        return
    threading.Thread(target=_publisher_main, name="camera", daemon=True).start()


# ---------- dashboard side: fetching pictures ----------

_POLL = (
    "SELECT seq, state, message, width, height, "
    "extract(epoch FROM (now() - updated_at))::float8, extract(epoch FROM (now() - frame_at))::float8, "
    "CASE WHEN seq <> %s AND frame_at > now() - interval '30 seconds' THEN frame END "
    "FROM monitor_camera ORDER BY updated_at DESC LIMIT 1")


class Hub:
    """One per dashboard process. While a page shows the feed it keeps this dashboard's viewer row fresh
    and fetches each new picture once, however many pages are open."""

    def __init__(self) -> None:
        self.viewer = "%s-%d-%s" % (socket.gethostname(), os.getpid(), os.urandom(3).hex())
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._touched = 0.0                                   # when a page last asked for pictures
        self._since = 0.0                                     # when this spell of watching began
        self.picture: Optional[Tuple[int, bytes]] = None      # (number, JPEG) of the newest picture
        self._row: Dict[str, Any] = {}                        # what the Pi last said
        self._row_at = 0.0
        self._error: Optional[str] = None
        self._recent: Deque[Tuple[float, int]] = deque()      # (time, bytes) of the pictures of the last 10 s

    def touch(self) -> None:
        """A page is showing the feed right now."""
        with self._lock:
            self._touched = time.monotonic()
            if self._thread is None:
                self._since = self._touched
                self._thread = threading.Thread(target=self._run, name="camera-hub", daemon=True)
                self._thread.start()

    def _wanted(self) -> bool:
        return time.monotonic() - self._touched < LINGER

    def _run(self) -> None:
        while True:
            try:
                self._watch()                    # returns when no page has asked for a while
            except Exception as exc:
                self._error = _short(exc)
                time.sleep(2)
            with self._lock:
                if not self._wanted():
                    self._thread, self.picture, self._row, self._error = None, None, {}, None
                    self._recent.clear()
                    return

    def _watch(self) -> None:
        with _connect() as c:
            c.execute(SCHEMA)
            # a Pi that lost power in the middle of a feed could not remove its last picture: do it for it
            c.execute("UPDATE monitor_camera SET frame = NULL, frame_at = NULL "
                      "WHERE frame IS NOT NULL AND frame_at < now() - interval '1 minute'")
            try:
                beat, last = 0.0, 0
                while self._wanted():
                    now = time.monotonic()
                    if now - beat >= VIEWER_BEAT:
                        c.execute("INSERT INTO monitor_camera_viewers (viewer, updated_at) VALUES (%s, now()) "
                                  "ON CONFLICT (viewer) DO UPDATE SET updated_at = now()", (self.viewer,))
                        beat = now
                    row = c.execute(_POLL, (last,), binary=True).fetchone()
                    now = time.monotonic()
                    self._error = None
                    if row is None:
                        self._row = {}
                    else:
                        seq, state, message, width, height, pi_age, picture_age, picture = row
                        self._row = {"state": state, "message": message, "width": width, "height": height,
                                     "pi_age": pi_age, "picture_age": picture_age}
                        if picture is not None:
                            last = seq
                            self.picture = (seq, bytes(picture))
                            with self._lock:
                                self._recent.append((now, len(picture)))
                        elif state != "live":
                            self.picture = None
                    self._row_at = now
                    with self._lock:
                        while self._recent and now - self._recent[0][0] > 10:
                            self._recent.popleft()
                    time.sleep(HUB_POLL)
            finally:
                try:
                    c.execute("DELETE FROM monitor_camera_viewers WHERE viewer = %s", (self.viewer,))
                except Exception:
                    pass

    def status(self) -> Dict[str, Any]:
        """What the page should show. Never touches the database."""
        now = time.monotonic()
        out: Dict[str, Any] = {"state": "off", "message": None, "width": None, "height": None,
                               "picture_age": None, "fps": None, "kb_s": None}
        if not self._wanted():
            return out
        row, lag, waited = self._row, now - self._row_at, now - self._since
        out.update(state="waiting", width=row.get("width"), height=row.get("height"))
        if self._error:
            out.update(state="error", message="The dashboard cannot reach the cloud database (%s)." % self._error)
        elif not row or (row.get("pi_age") or 0) + lag > PI_SILENT:
            out["message"] = ("Waiting for the Pi to answer." if waited < 15 else
                              "The Pi is not answering. It may be off, off the network, "
                              "or not yet updated to a version with the camera feed.")
        elif row["state"] == "live":
            age = None if row.get("picture_age") is None else row["picture_age"] + lag
            if age is None or age > STALE:
                out["message"] = "No new picture for %d seconds. The Pi's connection may be slow." % round(age or 0)
            else:
                with self._lock:
                    recent = list(self._recent)
                span = max(1.0, now - recent[0][0]) if recent else 1.0
                out.update(state="live", picture_age=round(age, 1), fps=round(len(recent) / span, 1),
                           kb_s=round(sum(size for _, size in recent) / 1024 / span))
        elif row["state"] == "starting":
            out.update(state="starting", message="Starting the camera on the Pi.")
        elif row["state"] == "idle":
            out["message"] = "Waiting for the Pi to start the camera."
        else:
            out.update(state=row["state"], message=row.get("message") or "The camera is not available on the Pi.")
        return out


hub = Hub()
router = APIRouter()
_LOCAL = frozenset(("127.0.0.1", "::1", "localhost"))


def _host_name(header: str) -> str:
    """The host part of a Host header: "localhost:8090" -> "localhost", "[::1]:8090" -> "::1"."""
    host = header.strip().lower()
    if host.startswith("["):
        return host[1:host.index("]")] if "]" in host else host
    return host.split(":", 1)[0]


def refusal(client: str, host_header: str, fetch_site: str) -> Optional[str]:
    """Why this visitor may not see the feed, or None.

    The Pi's dashboard is open to its whole network and has no password. The camera is kept to pages opened
    on the machine itself (http://localhost, also through `ssh pi`) unless MONITOR_CAMERA_ALLOW_LAN is set.
    """
    if not _pg_url():
        return "no_database"
    if fetch_site not in ("", "same-origin", "none"):
        return "lan"                             # another website is asking through the visitor's browser
    if _flag("MONITOR_CAMERA_ALLOW_LAN", False):
        return None
    if client not in _LOCAL or _host_name(host_header) not in _LOCAL:
        return "lan"
    return None


def _refusal(request: Request) -> Optional[str]:
    return refusal(request.client.host if request.client else "", request.headers.get("host", ""),
                   request.headers.get("sec-fetch-site", ""))


@router.get("/api/camera/status")
def camera_status(request: Request) -> Dict[str, Any]:
    reason = _refusal(request)
    if reason:
        return {"enabled": False, "reason": reason}
    return dict(hub.status(), enabled=True)


@router.get("/api/camera/stream")
async def camera_stream(request: Request):
    """The feed as a never-ending multipart response, which an <img> shows picture after picture."""
    if _refusal(request):
        return Response("The camera feed is only shown on http://localhost pages.", status_code=403,
                        media_type="text/plain")

    async def pictures():
        last = None
        yield b"--picture\r\n"
        while not await request.is_disconnected():
            hub.touch()                          # watching lasts only as long as this loop keeps saying so
            newest = hub.picture
            if newest is not None and newest[0] != last:
                last = newest[0]
                # the closing boundary goes out with the picture: a browser shows a part once it sees its end
                yield (b"Content-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(newest[1])
                       + newest[1] + b"\r\n--picture\r\n")
            await asyncio.sleep(0.1)

    return StreamingResponse(pictures(), media_type="multipart/x-mixed-replace; boundary=picture",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
