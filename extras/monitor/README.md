# ForensiBot monitor

A read-only live dashboard for the ForensiBot install on the Raspberry Pi. It is an operations add-on:
not part of the product in `forensibot/`, never imported by it, and it never writes to ForensiBot's database or talks to the model.

```
Pi:  ForensiBot (SQLite) --publisher.py--> Postgres (Neon) --monitor.py--> Angular page (live, Server-Sent Events)
```

- `web/` Angular page (one component: Pi health tiles, runs, files of the selected run, live audit log).
- `server/monitor.py` serves the page and `/api/stream`. Reads Postgres when `MONITOR_PG_URL` is set, otherwise the Pi directly.
- `server/publisher.py` runs on the Pi and copies health, runs and audit rows into Postgres (tables `monitor_*`).
- `.env` holds `MONITOR_PG_URL=postgresql://...` (not committed; see `.env.example`).
- Needs `uv` (Python 3.12 environment) and, to build the page, Node.js. The built page is not committed; `deploy.sh` builds it and copies it to the Pi.

## Use

| What | How |
|---|---|
| Watch from this computer, any network | `./run_local.sh`, then http://localhost:8090 |
| Watch on the Pi's local network | http://<pi-address>:8080 from any device on the same Wi-Fi |
| Reach the ForensiBot page itself | `ssh pi`, then http://localhost:8000 |
| Rebuild and reinstall on the Pi | `./deploy.sh` (needs the home Wi-Fi) |

On the Pi everything runs as user services that start on boot:
`forensibot` (port 8000), `forensibot-monitor` (port 8080), `forensibot-publisher`.
The dashboard (8080) is open to the local network and has no password; it is read-only.
ForensiBot (8000) listens on the Pi itself only.

```
systemctl --user status forensibot forensibot-monitor forensibot-publisher
systemctl --user restart forensibot      # after changing ~/Forensibot
```

The service files are in `server/`; they expect this repo at `~/Forensibot` on the Pi.

If the page says "Pi not reporting", the Pi is off or has no internet; the figures shown are its last known state.
