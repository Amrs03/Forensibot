# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Start here: pick-up instructions

The code, tests and documents are finished; the remaining work is listed in **`TODO.md`**. At the start of every session, read `TODO.md`, check the OS and whether `.env` has an API key (`python -m forensibot doctor`; on Windows use `.venv\Scripts\python`), then tell the user in plain steps the next unchecked item they can do, and offer to fix any error they paste. Do not mark items done or quote live-model results unless it was actually observed. This copy of the project is a downloaded folder, not a git clone, so "commit and push" steps need the user's real clone. A hosted link is **not** part of the plan; the submission is a local package.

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

On Windows replace `.venv/bin/python` with `.venv\Scripts\python`; the wrappers are `setup.bat`, `run_ui.bat`, `run_demo.bat`, `run_tests.bat` (extra arguments pass through to pytest, e.g. `run_tests.bat tests\test_web.py -k access_code`). `setup.bat` needs `python` (3.9 to 3.12) on PATH; the Microsoft Store alias stub does not count. There is no linter or build step.

No API key is needed for the tests.

## Architecture (`forensibot/`)

`agent.py` is a plain tool-use loop around the Anthropic API. Between the model and every tool sits `policy.py`, pure Python with no model involved. `tools.py` holds the nine model-facing tools and the real actions behind them; `imaging.py` is the validator and the pixel-based quality proxy; `store.py` persists runs and the audit log in SQLite; `web.py` (+ `static/index.html`) and `cli.py` are the entry points.

### How a run flows

A run is two JSON values saved together in SQLite by `Store.save_run`: the `state` dict (case metadata, per-file records keyed `f1`, `f2`, ..., plan, summary, report, usage, `status`) and the raw `messages` list sent to the API. `Agent.start` builds both and enters `_loop`; each turn calls the model, then sends every `tool_use` block through `PolicyEngine.check(name, args, state, turn_names)` before `Tools.run` dispatches to `t_<name>`, which mutates `state` in place. A denial goes back to the model as an `is_error` tool result `DENIED [CODE]: ...` and is written to the audit log; reason codes are the constants at the top of `policy.py`.

`status` values: `running`, `awaiting_approval` (paused at the gate; `pending_approval` holds the `tool_use_id` that `resume` answers), `needs_information` (missing authorization), `completed`, `escalated`, `stopped`, `failed`. `_loop` catches every exception except `ConfigurationError` (no key) and records it as `failed`, so callers never see a crash.

`web.py` builds `Settings` and one `Agent` at import time and runs `start`/`resume` in daemon threads; the page polls `GET /api/runs/{id}`. Uploads and samples are copied to `out/uploads/<run_id>/` first, and uploads get a generated `case.json`.

### Adding or renaming a tool

Four places must agree, or the run fails at run time: `TOOL_SCHEMAS` and a `t_<name>` method in `tools.py`, `ALL_TOOLS` plus a branch in `PolicyEngine.check` in `policy.py`, and the audit-event map in `Agent._execute` (a missing entry is a `KeyError`). Then teach `tests/fake_model.py` to call it, and update the "nine tools" wording in the documents.

### Tests

`tests/conftest.py` provides `samples` (synthetic cases generated into a temp dir, seed 42), `settings` (temp output dir) and `make_agent(mode)`, which wires the real loop, policy, tools, files and SQLite to `FakeModel`. Modes: `good`, `identify` (tries forbidden wording), `skip` (tries to bypass the gate). `FakeModel` is stateless: it derives its next move from the message history, which is what lets the restart test work. `tests/test_web.py` reloads `forensibot.web` with env vars patched and swaps `web.agent._client`.

### Invariants to preserve

- **`finalize_case` pauses the run.** The agent loop stores the whole conversation in SQLite and returns; only `Agent.resume(run_id, "approve"|"reject", note)` continues it (a pause survives a process restart). Rejection clears the report so a new one is required; two rejections escalate and stop.
- **The model never chooses a queue.** `PolicyEngine.queue_for(score)`: >=60 specialist review, <30 re-capture, else manual review. One retry only, only with `preprocess=true`, only for a low or failed score; preprocessing gain is capped (`MAX_PREPROCESS_GAIN`).
- **No identification, ever.** `PolicyEngine.scan_forbidden` blocks identity/source/comparison wording in notes, summaries, plans and requests (`FORBIDDEN_CLAIM`); goals asking for it are flagged. There is no matching tool. The pattern list is deliberately blunt.
- **No scripted tool results in the shipped package.** Validation opens real bytes, the score is computed from pixels, queue routing copies real files, email goes over SMTP or to `out/outbox/*.eml` (and says it was NOT sent). The scripted stand-in model lives only in `tests/fake_model.py`; `tests/test_hygiene.py` fails if the package imports it, if any file contains an `sk-ant-` key, or if `.env` is not ignored.
- **Sonnet 5.5 API rules** (see `AnthropicClient`): pass `thinking` blocks back unchanged (stored as-is in the message history), never send `temperature`/`top_p`/forced `tool_choice` (400 errors), keep the conversation append-only, handle `stop_reason` `refusal` and `max_tokens`. Covered by a mock HTTP transport in `tests/test_anthropic_client.py`, and by one live run of each bundled case on 15 Dec 2026 (all ended as designed; figures are in `DESCRIPTION.md`).
- The score is a proxy for NIST OpenLQM, not OpenLQM, and unvalidated on real prints. Keep every document and the UI saying so.

`Settings.load()` reads env vars and `.env`; `FORENSIBOT_OUTPUT_DIR` (default `out/`) holds the database, uploads, case folders (queues, PDFs) and the outbox.

## Repo conventions

- `samples/` is generated and committed (synthetic only). `out/`, `.env`, `.venv/` are ignored. `team_notes/` (ignored) holds earlier internal planning notes and the superseded notebook-based proof of concept.
- `extras/concept_video/` holds AI-generated concept clips. They are **not** the required screen recording (component 06); see `docs/VIDEO_SHOT_LIST.md`.
- Documents that must stay consistent: `README.md` ("What is real"), `DESCRIPTION.md`/`.pdf`, `DATA_SOURCE.md`. Re-run the tests and re-read numbers before quoting them.
