# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Start here: pick-up instructions

The code, tests and documents are finished; the remaining work is listed in **`TODO.md`**. At the start of every session, read `TODO.md`, check the OS and whether `.env` has an API key (`python -m forensibot doctor`; on Windows use `.venv\Scripts\python`), then tell the user in plain steps the next unchecked item they can do, and offer to fix any error they paste. Do not mark items done or quote live-model results unless it was actually observed. A hosted link is **not** part of the plan; the submission is a local package.

## What this is

ForensiBot is a RoboCraft Phase 2 submission: an AI agent that triages the **image quality** of latent fingerprint photos and documents each case. The competition's "working model" rules drive the design: the agent must plan with a live model at run time, call real tools (no scripted results), produce an effect outside the chat, and **stop for a human approval**. Fake tools returning fixed results, or a real key in the code, are disqualifying.

## Commands

```bash
./setup.sh                      # Windows: setup.bat. Creates .venv (Python 3.9-3.12), installs pinned deps, writes .env, makes samples/
.venv/bin/python -m forensibot doctor          # check Python, packages, API key, output dir
.venv/bin/python -m forensibot run samples/mixed_case [--goal "..."] [--auto-approve]   # terminal run; needs ANTHROPIC_API_KEY
.venv/bin/python -m forensibot serve --port 8000                                         # web page
.venv/bin/python -m forensibot synth samples [--seed N]                                  # regenerate synthetic sample cases
.venv/bin/python -m forensibot.evaluate [N]                                              # synthetic consistency check of the scorer
.venv/bin/python -m pytest tests -q                    # all tests; one file: tests/test_web.py; one test: -k name
.venv/bin/python scripts/build_description_pdf.py      # DESCRIPTION.md -> DESCRIPTION.pdf (must stay <= 2 pages)
```

No API key is needed for the tests.

## Architecture (`forensibot/`)

`agent.py` is a plain tool-use loop around the Anthropic API. Between the model and every tool sits `policy.py`, pure Python with no model involved. `tools.py` holds the nine model-facing tools and the real actions behind them; `imaging.py` is the validator and the pixel-based quality proxy; `store.py` persists runs and the audit log in SQLite; `web.py` (+ `static/index.html`) and `cli.py` are the entry points.

Invariants to preserve:

- **`finalize_case` pauses the run.** The agent loop stores the whole conversation in SQLite and returns; only `Agent.resume(run_id, "approve"|"reject", note)` continues it (a pause survives a process restart). Rejection clears the report so a new one is required; two rejections escalate and stop.
- **The model never chooses a queue.** `PolicyEngine.queue_for(score)`: >=60 specialist review, <30 re-capture, else manual review. One retry only, only with `preprocess=true`, only for a low or failed score; preprocessing gain is capped (`MAX_PREPROCESS_GAIN`).
- **No identification, ever.** `PolicyEngine.scan_forbidden` blocks identity/source/comparison wording in notes, summaries, plans and requests (`FORBIDDEN_CLAIM`); goals asking for it are flagged. There is no matching tool. The pattern list is deliberately blunt.
- **No scripted tool results in the shipped package.** Validation opens real bytes, the score is computed from pixels, queue routing copies real files, email goes over SMTP or to `out/outbox/*.eml` (and says it was NOT sent). The scripted stand-in model lives only in `tests/fake_model.py`; `tests/test_hygiene.py` fails if the package imports it, if any file contains an `sk-ant-` key, or if `.env` is not ignored.
- **Sonnet 5.5 API rules** (see `AnthropicClient`): pass `thinking` blocks back unchanged (stored as-is in the message history), never send `temperature`/`top_p`/forced `tool_choice` (400 errors), keep the conversation append-only, handle `stop_reason` `refusal` and `max_tokens`. Verified only against a mock HTTP transport (`tests/test_anthropic_client.py`); **no live-model run has been done**.
- The score is a proxy for NIST OpenLQM, not OpenLQM, and unvalidated on real prints. Keep every document and the UI saying so.

`Settings.load()` reads env vars and `.env`; `FORENSIBOT_OUTPUT_DIR` (default `out/`) holds the database, uploads, case folders (queues, PDFs) and the outbox.

## Repo conventions

- `samples/` is generated and committed (synthetic only). `out/`, `.env`, `.venv/` are ignored. `team_notes/` (ignored) holds earlier internal planning notes and the superseded notebook-based proof of concept.
- `extras/concept_video/` holds AI-generated concept clips. They are **not** the required screen recording (component 06); see `docs/VIDEO_SHOT_LIST.md`.
- Documents that must stay consistent: `README.md` ("What is real"), `DESCRIPTION.md`/`.pdf`, `DATA_SOURCE.md`. Re-run the tests and re-read numbers before quoting them.
