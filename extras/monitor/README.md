# ForensiBot monitor

A live dashboard for the ForensiBot install on the Raspberry Pi. It only reads, with one exception: it can switch the Pi's camera feed on and off.
It is an operations add-on: not part of the product in `forensibot/`, never imported by it, and it never writes to ForensiBot's database or talks to the model.

```
Pi:  ForensiBot (SQLite) --publisher.py--> Postgres (Neon) --monitor.py--> Angular page (live, Server-Sent Events)
```

- `web/` Angular page (Pi health tiles, alerts, camera, attached hardware, runs, files of the selected run, live audit log).
- `server/monitor.py` serves the page and `/api/stream`. Reads Postgres when `MONITOR_PG_URL` is set, otherwise the Pi directly.
- `server/publisher.py` runs on the Pi and copies health, runs, audit rows, alerts and the hardware list into Postgres (tables `monitor_*`).
- `server/camera.py` is the live camera feed and `server/hardware.py` the list of what is attached to the Pi (see below).
- `server/updater.py` runs on the Pi and installs every new commit on `main` (see below).
- `.env` holds `MONITOR_PG_URL=postgresql://...` (not committed; see `.env.example`).
- Needs `uv` (Python 3.12 environment) and Node.js (to build the page). The built page is not committed.

## Automatic updates

Push to `main` on GitHub and the Pi installs it within about a minute, as long as it is online. No git is needed on the Pi.

1. `updater.py` asks GitHub for the newest commit every 60 seconds.
2. It downloads that commit and copies it over `~/Forensibot`. Every file it overwrites or deletes is saved first under `~/Forensibot-backups/` (the last 15 updates are kept).
3. It reinstalls packages if a `requirements` file changed, rebuilds the page if `extras/monitor/web/` changed, and restarts the services whose code changed. It waits (up to 10 minutes) for a run that is working right now before restarting ForensiBot.
4. It checks that ForensiBot answers, then raises an alert: a panel and pop-up on every open dashboard, and a line on every terminal logged in to the Pi. A failed update raises a red alert and is not retried until the next push.

Never touched by an update: `.env` files, the Python environments, `out/` (database, reports, outbox), `team_notes/`.
Do not edit code directly on the Pi: the next update replaces it (your version goes to the backups folder).
Desktop notifications only work on `http://localhost` pages; over the local network the page shows the pop-up instead.

## Camera and attached hardware

**Camera.** The Camera panel shows live pictures from the Pi's camera. The Pi cannot be reached from outside its own network, so the pictures travel through Postgres like everything else:

```
Pi camera --rpicam-vid--> publisher.py --> Postgres (one row: the newest picture) --> monitor.py --> the page
```

- **It runs only while someone is watching.** "Start camera" makes the dashboard keep a row fresh in `monitor_camera_viewers`. The Pi reads that table every 3 seconds, starts `rpicam-vid` when it finds a viewer, and stops it about 10 seconds after the last page has closed the feed. The page stops by itself after 30 minutes, and 20 seconds after its tab is hidden.
- **What to expect:** 640 x 360 pixels and up to two pictures a second. It is a way to look at the robot, not a video stream. On its first real run (2 January 2027) the camera was live 6 seconds after "Start camera", and the feed showed 1.5 to 1.7 pictures a second, 0.2 to 1.2 seconds behind.
- **Data:** each picture is stored once and fetched once by each dashboard that is watching. On that run a finely detailed scene took about 50 KB a picture and 70 to 85 KB a second, which is roughly 270 MB an hour; a plain test picture took 17 KB a second. If the database is on a metered plan, this counts as data transfer. The panel shows the rate while the feed is live; a lower `MONITOR_CAMERA_QUALITY` or `MONITOR_CAMERA_FPS` reduces it.
- **Where the pictures are kept:** one row of `monitor_camera`, replaced by every new picture and emptied when the camera stops. The table is `UNLOGGED`, so pictures never enter the database's history. If the Pi loses power in the middle of a feed, its last picture stays in that row until the Pi starts again or someone next opens the feed.
- **Who can see it:** only a page opened on the machine that runs the dashboard: `http://localhost:8090` here, or `http://localhost:8080` through `ssh pi`. Other devices on the network get the rest of the dashboard without the camera, and another website cannot start it through your browser. `MONITOR_CAMERA_ALLOW_LAN=1` in a dashboard's `.env` shows the feed to every device that can open that dashboard; the Pi's dashboard has no password, so think before setting it there.
- While the feed is on, no other program on the Pi can use the camera.
- "The Pi is not answering" means the Pi is off, offline, or still on a version without the feed. Whatever `rpicam-vid` complains about (no camera found, camera busy) is shown in the panel in its own words, and the Pi tries again every few seconds.

Settings, all optional. In the Pi's `.env`: `MONITOR_CAMERA=off` (never start the camera), `MONITOR_CAMERA_WIDTH` and `MONITOR_CAMERA_HEIGHT`, `MONITOR_CAMERA_FPS` (pictures sent each second, at most 10), `MONITOR_CAMERA_QUALITY` (JPEG quality, 1 to 100), and `MONITOR_CAMERA_CMD` (another command that writes JPEG pictures to its output, for example the `rpicam-vid` line with `--rotation 180` added, or a command for a USB camera). After changing them: `systemctl --user restart forensibot-publisher`.

**Attached to the Pi.** The second panel lists what Linux on the Pi knows is attached: cameras, USB devices, serial ports, chips that have a driver (I2C, SPI, 1-wire, IIO), PWM outputs, and the hardware lines of `/boot/firmware/config.txt`. `hardware.py` only reads lists the system already keeps; it never probes a bus or opens a device. It cannot see anything wired to another board: an ESP32 appears as a USB device and a serial port, and the motors and sensors on its pins are known only to its firmware. Plain GPIO wiring and I2C chips without a driver do not appear either. On the Pi, `.venv/bin/python server/hardware.py` prints the same list.

**Keep the extras fenced off.** `updater.py` and `publisher.py` import `monitor.py`, so a `monitor.py` that fails to load would stop the Pi from updating itself, and away from the home Wi-Fi there is no other way in. `camera.py` and `hardware.py` are therefore loaded only inside `try/except`, and the camera keeps its own database connections: a fault in them cannot stop the health reports, the dashboard or the updater.

```
.venv/bin/python -m unittest discover -s tests -v     # the monitor's tests; no camera, Pi or key needed
```

## Use

| What | How |
|---|---|
| Watch from this computer, any network | `./run_local.sh`, then http://localhost:8090 |
| Look through the Pi's camera | "Start camera" on that page |
| Watch on the Pi's local network | http://<pi-address>:8080 from any device on the same Wi-Fi |
| Reach the ForensiBot page itself | `ssh pi`, then http://localhost:8000 |
| Rebuild and reinstall on the Pi | `./deploy.sh` (needs the home Wi-Fi) |

On the Pi everything runs as user services that start on boot:
`forensibot` (port 8000), `forensibot-monitor` (port 8080), `forensibot-publisher`, `forensibot-updater`.
The dashboard (8080) is open to the local network and has no password; it is read-only, and it does not show the camera to other devices.
ForensiBot (8000) listens on the Pi itself only.

```
systemctl --user status forensibot forensibot-monitor forensibot-publisher forensibot-updater
systemctl --user restart forensibot      # after changing ~/Forensibot
```

The service files are in `server/`; they expect this repo at `~/Forensibot` on the Pi.

If the page says "Pi not reporting", the Pi is off or has no internet; the figures shown are its last known state.
