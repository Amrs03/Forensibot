"""Runs on the Pi: installs every new commit on the GitHub branch, without git.

Every minute (when the Pi is online) it asks GitHub for the newest commit on the branch. When that
changes it downloads the commit as an archive, copies it over the ForensiBot folder, reinstalls
packages or rebuilds the dashboard page if those changed, restarts the affected services, checks
that ForensiBot answers, and raises an alert (dashboard + terminals logged in to the Pi).

Never touched: .env files, the Python environments, out/ (database, reports), team_notes/.
Every file it overwrites or deletes is first saved under ~/Forensibot-backups/.

  python updater.py            # env: MONITOR_REPO (owner/name), MONITOR_BRANCH, MONITOR_POLL_SECONDS
  python updater.py --once     # check once and exit
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import monitor as m

REPO_SLUG = os.environ.get("MONITOR_REPO", "Amrs03/Forensibot")
BRANCH = os.environ.get("MONITOR_BRANCH", "main")
POLL = float(os.environ.get("MONITOR_POLL_SECONDS", "60"))
ROOT = m.REPO
MON = "extras/monitor"
BACKUPS = Path(os.environ.get("MONITOR_BACKUPS", str(ROOT.parent / (ROOT.name + "-backups"))))
KEEP_BACKUPS = 15
UPDATER_STATE = m.STATE / "updater.json"
UNIT_DIR = Path.home() / ".config" / "systemd" / "user"
USER_AGENT = "forensibot-updater"

# Paths the update never overwrites or deletes (rsync patterns; a leading / means "from the repo root").
PROTECTED = [
    "/.env", "/.venv/", "/out/", "/team_notes/",
    "/%s/.env" % MON, "/%s/.venv/" % MON, "/%s/state/" % MON,
    "/%s/web/node_modules/" % MON, "/%s/web/dist/" % MON, "/%s/web/.angular/" % MON,
    "__pycache__/", ".pytest_cache/", "*.pyc",
]

os.environ["PATH"] = "%s/.local/bin:%s" % (Path.home(), os.environ.get("PATH", ""))


class UpdateError(Exception):
    pass


def log(msg: str) -> None:
    print("updater: %s" % msg, flush=True)


def sh(cmd: List[str], cwd: Optional[Path] = None, timeout: int = 1800) -> str:
    try:
        r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("%s: %s" % (cmd[0], exc))
    if r.returncode != 0:
        tail = (r.stderr or r.stdout).strip().splitlines()[-4:]
        raise UpdateError("%s failed: %s" % (" ".join(cmd[:3]), " | ".join(tail)))
    return r.stdout


def notify(level: str, title: str, message: str) -> None:
    """Dashboard alert (through the alert store) and a line on every terminal logged in to the Pi."""
    log("%s: %s. %s" % (level, title, message))
    try:
        m.add_alert(level, "update", title, message)
    except Exception as exc:
        log("could not store the alert: %s" % exc)
    try:
        subprocess.run(["wall", "ForensiBot: %s. %s" % (title, message)], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


# ---------- state ----------

def load_state() -> Dict[str, Any]:
    try:
        return json.loads(UPDATER_STATE.read_text())
    except (OSError, ValueError):
        return {}


def save_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


# ---------- GitHub ----------

def latest_commit(etag: Optional[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(commit, etag). commit is None when nothing changed since `etag`. Unchanged answers do not use up GitHub's hourly quota."""
    req = urllib.request.Request(
        "https://api.github.com/repos/%s/commits/%s" % (REPO_SLUG, BRANCH),
        headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    if etag:
        req.add_header("If-None-Match", etag)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
            c = d["commit"]
            return ({
                "sha": d["sha"],
                "short": d["sha"][:7],
                "subject": (c.get("message") or "").strip().splitlines()[0][:200] if c.get("message") else "",
                "author": (c.get("author") or {}).get("name") or "",
                "date": (c.get("author") or {}).get("date") or "",
            }, r.headers.get("ETag"))
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, etag
        raise


def download(sha: str, dest: Path) -> Path:
    """Fetch the commit as an archive and unpack it; returns the folder holding the repo files."""
    archive = dest / "src.tar.gz"
    req = urllib.request.Request("https://codeload.github.com/%s/tar.gz/%s" % (REPO_SLUG, sha),
                                 headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r, open(archive, "wb") as f:
        shutil.copyfileobj(r, f)
    out = dest / "src"
    with tarfile.open(archive) as t:
        t.extractall(out, filter="data")
    tops = [p for p in out.iterdir() if p.is_dir()]
    if len(tops) != 1 or not (tops[0] / "forensibot").is_dir():
        raise UpdateError("the downloaded archive does not look like the ForensiBot repo")
    return tops[0]


# ---------- install ----------

def sync(src: Path, backup: Path) -> List[str]:
    """Copy the new files over the install; returns the paths whose content changed or that were removed."""
    cmd = ["rsync", "-a", "--checksum", "--delete", "--itemize-changes", "--backup", "--backup-dir=%s" % backup]
    cmd += ["--exclude=%s" % p for p in PROTECTED]
    out = sh(cmd + ["%s/" % src, "%s/" % ROOT], timeout=600)
    changed = []
    for line in out.splitlines():
        if line.startswith(">f"):
            changed.append(line.split(" ", 1)[1].strip())
        elif line.startswith("*deleting"):
            changed.append(line.split(None, 1)[1].strip())
    return changed


def prune_backups() -> None:
    if BACKUPS.is_dir():
        for old in sorted(p for p in BACKUPS.iterdir() if p.is_dir())[:-KEEP_BACKUPS]:
            shutil.rmtree(old, ignore_errors=True)


def run_in_progress() -> bool:
    c = m._db()
    if c is None:
        return False
    try:
        return c.execute("SELECT COUNT(*) FROM runs WHERE status = 'running' AND updated_at > ?",
                         (time.time() - 120,)).fetchone()[0] > 0
    except Exception:
        return False
    finally:
        c.close()


def forensibot_healthy(wait: int = 45) -> bool:
    end = time.time() + wait
    while time.time() < end:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=5) as r:
                if json.load(r).get("ok"):
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(3)
    return False


def apply(commit: Dict[str, Any]) -> None:
    """Install one commit. Raises UpdateError with a short reason on failure."""
    notes: List[str] = []
    with tempfile.TemporaryDirectory(prefix="forensibot-update-") as tmp:
        src = download(commit["sha"], Path(tmp))
        backup = BACKUPS / ("%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), commit["short"]))
        changed = sync(src, backup)
    prune_backups()
    log("%d file(s) changed: %s" % (len(changed), ", ".join(changed[:12])))

    def touched(prefix: str) -> bool:
        return any(p.startswith(prefix) for p in changed)

    web = ROOT / MON / "web"
    if touched("requirements"):
        sh([str(ROOT / ".venv/bin/python"), "-m", "pip", "install", "--quiet", "-r", "requirements-dev.txt"], cwd=ROOT)
        notes.append("packages reinstalled")
    if touched(MON + "/requirements.txt"):
        sh(["uv", "pip", "install", "--quiet", "--python", str(ROOT / MON / ".venv/bin/python"), "-r", "requirements.txt"],
           cwd=ROOT / MON)
    if touched(MON + "/web/") or not (web / "dist/web/browser/index.html").exists():
        if shutil.which("npx"):
            if touched(MON + "/web/package") or not (web / "node_modules").is_dir():
                sh(["npm", "ci", "--no-audit", "--no-fund"], cwd=web)
            env_cmd = ["env", "NG_CLI_ANALYTICS=false", "npx", "ng", "build"]
            sh(env_cmd, cwd=web)
            notes.append("dashboard page rebuilt")
        else:
            notes.append("dashboard page NOT rebuilt (Node.js is not installed on the Pi)")

    units = [p for p in changed if p.startswith(MON + "/server/") and p.endswith(".service")]
    for u in units:
        f = ROOT / u
        if f.exists():
            UNIT_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, UNIT_DIR / f.name)
    if units:
        sh(["systemctl", "--user", "daemon-reload"])

    restart: List[str] = []
    if touched("forensibot/") or touched("requirements"):
        waited = 0
        while run_in_progress() and waited < 600:  # do not cut a run that is working right now
            time.sleep(10)
            waited += 10
        restart.append("forensibot")
    if any(p.startswith(MON + "/server/") and p.endswith(".py") for p in changed) or touched(MON + "/requirements.txt") or units:
        restart += ["forensibot-monitor", "forensibot-publisher"]
    if restart:
        sh(["systemctl", "--user", "restart"] + ["%s.service" % s for s in restart])
        notes.append("restarted " + ", ".join(restart))

    healthy = forensibot_healthy()
    save_json(m.VERSION_FILE, dict(commit, deployed_at=time.time(), healthy=healthy))
    what = '"%s" by %s. %d file(s) changed%s.' % (commit["subject"], commit["author"] or "unknown", len(changed),
                                                 "; " + "; ".join(notes) if notes else "")
    if healthy:
        notify("success", "Updated to %s" % commit["short"], what)
    else:
        notify("error", "Updated to %s, but ForensiBot is not answering" % commit["short"],
               what + " Check: systemctl --user status forensibot. The previous files are in %s." % backup)

    if any(p == MON + "/server/updater.py" or p == MON + "/server/monitor.py" for p in changed):
        log("the updater itself changed; restarting it")
        os.execv(sys.executable, [sys.executable] + sys.argv)


# ---------- loop ----------

def check(state: Dict[str, Any]) -> None:
    commit, etag = latest_commit(state.get("etag"))
    if commit is None:
        return
    state["etag"] = etag
    deployed = (m.deployed_version() or {}).get("sha")
    if commit["sha"] == deployed or commit["sha"] == state.get("failed_sha"):
        save_json(UPDATER_STATE, state)
        return
    log("new commit %s: %s" % (commit["short"], commit["subject"]))
    try:
        state.pop("failed_sha", None)
        save_json(UPDATER_STATE, state)
        apply(commit)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        state["etag"] = None  # network trouble while downloading: try again on the next round
        save_json(UPDATER_STATE, state)
        log("download failed (%s); will retry" % exc)
    except (UpdateError, OSError, tarfile.TarError) as exc:
        state["failed_sha"] = commit["sha"]  # do not retry the same commit every minute
        save_json(UPDATER_STATE, state)
        notify("error", "Update to %s failed" % commit["short"],
               '"%s" by %s. %s. The Pi will try again on the next push.' % (commit["subject"], commit["author"] or "unknown", exc))


def main() -> None:
    once = "--once" in sys.argv
    state = load_state()
    state["etag"] = None  # always look at the branch afresh after a start
    log("watching %s@%s, installing into %s" % (REPO_SLUG, BRANCH, ROOT))
    pause = POLL
    while True:
        try:
            check(state)
            pause = POLL
        except urllib.error.HTTPError as exc:
            pause = 600 if exc.code in (403, 429) else POLL  # rate limited: wait longer
            log("GitHub answered %s; next check in %ds" % (exc.code, pause))
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, KeyError) as exc:
            log("offline or GitHub unreachable (%s)" % exc)
        if once:
            return
        time.sleep(pause)


if __name__ == "__main__":
    main()
