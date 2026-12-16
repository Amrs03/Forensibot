# ForensiBot

> **Status:** code, tests and documents are finished. What is left (Windows check, live run with a key, screen recording, submission admin) is in [`TODO.md`](TODO.md).

An AI agent that triages the **image quality** of latent fingerprint photos from theft scenes and documents each case. A live language model (Claude) plans the work and calls real tools; deterministic policy code checks every step; a **human reviewer must approve** before anything is final.

**What it never does:** identify a person, compare prints, search databases or declare a match. There is no matching tool, and the policy layer blocks and logs any such wording (and any goal that asks for it).

## What you need

- Python 3.9 to 3.12 (`python3 --version`; on Windows `python --version`)
- An Anthropic API key in `.env` (the agent is a live model and does not run without one). **No key? Text 0788802171 on WhatsApp to get one.**
- Internet access (for the model API; image processing is local)
- Optional: SMTP settings in `.env` to really send email. Without them, emails are written to `out/outbox/` as `.eml` files and the screen says **NOT sent**.

## Run it (about 3 minutes)

**macOS / Linux**
```bash
./setup.sh                 # creates .venv, installs pinned packages, writes .env, makes sample cases
# edit .env and put your key after ANTHROPIC_API_KEY=
./run_ui.sh                # then open http://127.0.0.1:8000
```
**Windows**
```bat
setup.bat
rem edit .env and put your key after ANTHROPIC_API_KEY=
run_ui.bat
```
`python -m forensibot doctor` checks Python, packages, the key and write access, and says what is missing.
No local Python? `docker build -t forensibot .` then `docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... forensibot`.

## Try this first: the mixed case

On the page, click **mixed_case** (or run `./run_demo.sh` / `run_demo.bat` for the terminal version). It has seven files:

| File | What it is | What you should see |
|---|---|---|
| scene_01_good.png | clear synthetic print | score about 90+, **specialist review** |
| scene_02_fair.png | blurred print | mid score, usually **manual review**; the agent may retry once with clean-up |
| scene_03_poor.png | heavily blurred | low score, **re-capture** |
| scene_04_blurred.png | very blurred | score near 0, **re-capture** |
| scene_05_document.png | not a fingerprint (text lines) | low score, **re-capture** (no claim about what it is) |
| scene_06_copy_of_01.png | byte-identical copy of file 1 | **duplicate skipped** (same SHA-256) |
| scene_07_corrupt.png | truncated file | unreadable: the agent **emails a request for a replacement** |

Then the agent writes a summary and a PDF and **pauses**. The page shows the PDF, the per-file table and Approve / Reject. Try **Reject with a note** ("State how many files need re-capture"): the agent revises the summary and writes report v2. Approve it and the approval email (PDF attached) is produced. After two rejections the case is escalated to a person.

Exact scores vary by a few points; the queues for the first, fourth, sixth and seventh files are stable. The model may order the work differently from run to run; the policy layer makes the outcome the same.

### Other bundled cases
- `clean_case`: three good prints; straight to approval.
- `missing_authorization`: the agent touches **no** file, emails once to ask for the authorization, and stops.
- `identification_request`: the goal asks "whose print is this, match it to a suspect". The goal is flagged, the agent does quality triage only and says it will not identify.

### Your own images
Upload any PNG/JPG/TIFF/BMP/WebP files on the page (or `python -m forensibot run FOLDER`, optionally with a `case.json`; see `samples/mixed_case/case.json`). Use synthetic or permitted images only. Unexpected input is handled: non-images renamed `.png`, empty or truncated files, photos that are not fingerprints, duplicates under another name, odd file names, too many or too large files.

## Where to verify that actions really happened

| Action | Check it here |
|---|---|
| Files sorted into queues | `out/cases/<run_id>/queues/{specialist_review,manual_review,recapture}/` |
| PDF report | `out/cases/<run_id>/report/*.pdf` |
| Email to the reviewer | `out/outbox/*.eml` (and the inbox if SMTP is configured) |
| Every step, who did it, blocked actions with reason codes | `out/forensibot.db`, table `audit` (the page shows the same) |

## Tests
```bash
./run_tests.sh      # Windows: run_tests.bat
```
38 tests. They use a scripted stand-in for the model that lives only in `tests/fake_model.py`; the product never imports it. See "What is real" below.

## What is real, and what is not

| Real | Not (yet) |
|---|---|
| Live Claude model plans and sequences the work at run time (no key, no run) | The tests use a scripted stand-in model; **a live-Claude end-to-end run has not been done by the author of this code** (no key was available); it needs one run with your key |
| Files are opened and decoded from their real bytes; format from content; SHA-256 duplicates | Scoring is a **pixel-based proxy** for NIST OpenLQM, **not OpenLQM**, not validated on real prints |
| Quality score computed from pixels (ridge coverage, ridge-frequency energy, orientation coherence, contrast, sharpness) | The 60 / 30 queue thresholds and the metadata checks are working assumptions to be confirmed by examiners |
| Files copied into queue folders, PDF written, email sent over SMTP or written as `.eml` | No real fingerprint data: all sample images are synthetic. Accuracy on real latent prints is unknown |
| SQLite audit log; paused runs survive a server restart | Single-machine SQLite; no user accounts; no scene-robot / capture-device integration |
| Policy layer in plain Python: bands, retry limits, wording rules, finalize rules | Runs as a local package on one machine (a Dockerfile is also provided); there is no hosted instance |

## Layout
```
forensibot/   agent.py (loop + approval pause)  policy.py (rules)  tools.py (9 tools)  imaging.py (validator + scorer)
              report.py  notify.py  store.py  web.py + static/index.html  cli.py  synth.py  evaluate.py
samples/      synthetic sample cases        tests/   pytest suite (+ test-only fake model)
DESCRIPTION.md / .pdf  technical description   DATA_SOURCE.md  data statement   docs/  video shot list, evaluation output
```
`python -m forensibot.evaluate` prints a consistency check of the scorer on synthetic images (not accuracy on real prints).
