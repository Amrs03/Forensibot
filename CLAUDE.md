# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this folder is

This is a **submission package**, not a working source tree. It is the deliverable for ForensiBot (RoboCraft 2.0.0, Emergency & Crisis Management track): an AI agent that triages the *image quality* of latent fingerprint photos and documents each case. It is not a git repository.

| Item | Role |
|---|---|
| `REPORT.md` / `.docx` / `.pdf` | The same report in three formats. `REPORT.md` is the source; a change to it must be carried into the other two. |
| `ForensiBot_source.zip` | The actual project (`forensibot/`): Python agent, tests, scenarios, notebook, design docs. |
| `poc_notebook/` | A read-only copy of `forensibot/poc/` from the zip (`poc_helpers.py` and the `.ipynb` are byte-identical to the zipped ones). |
| `video/` | Two generated concept videos (Seedance 2.0 and 2.5). |

Consequences:

- **`poc_notebook/` cannot run in place.** `poc_helpers.py` imports the `forensibot` package and resolves `ROOT = parents[1]`, expecting `ai-pipeline/`, `scenarios/` and `poc/` as siblings. To run anything, unzip `ForensiBot_source.zip` and work inside `forensibot/`.
- **Code changes belong in the unzipped tree**, then must be propagated back: re-zip, and re-copy the notebook, HTML, helpers and `live_runs/` into `poc_notebook/` so the copies stay identical.
- Figures quoted in `REPORT.md` (120 tests passed / 6 skipped, 9 of 9 scenarios, 33 of 33 notebook cells, 26 policy rules) come from real runs; re-verify them before editing rather than changing them by hand.

## Commands (inside the unzipped `forensibot/`)

Python 3.11–3.13. Everything runs offline by default; no API key, network or Postgres needed.

```bash
# Setup (uv), from forensibot/
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e "ai-pipeline[dev]" -r poc/requirements.txt

# Tests, from forensibot/ai-pipeline/
pytest                                             # all (testpaths = tests, -q)
pytest tests/a_tools -q                            # tool layer only
pytest tests/b_agent/test_policy_engine.py -q      # one file
pytest tests/b_agent/test_e2e.py -k clean -q       # one test by name

# Run one scenario through the agent, from forensibot/ai-pipeline/
python -m forensibot.run --scenario ../scenarios/clean_case.yaml
#   --check         compare against the scenario's `expect` block; exit 1 on mismatch
#   --llm fake|anthropic   --interactive   --auto-approve   --json

# Notebook, from forensibot/
.venv/bin/jupyter lab poc/ForensiBot_POC.ipynb

# Re-execute headless and refresh the HTML, from forensibot/poc/
../.venv/bin/jupyter nbconvert --to notebook --execute --inplace ForensiBot_POC.ipynb
../.venv/bin/jupyter nbconvert --to html ForensiBot_POC.ipynb
```

Configuration is by environment / `ai-pipeline/.env` (see `.env.example`): `FORENSIBOT_LLM` (`fake` default, or `anthropic`), `ANTHROPIC_API_KEY`, `FORENSIBOT_MODEL`, `DATABASE_URL` (empty → in-memory repository and checkpointer; SQLite or Postgres URL to persist, with `alembic upgrade head` on Postgres), plus the policy thresholds. The 6 skipped tests need PostgreSQL or the optional `real` extras.

## Architecture (the `forensibot` package in `ai-pipeline/`)

The design principle is **a real agent in a simulated world**: the model only sequences work and writes free text; every decision that matters is deterministic code. `docs/architecture.md` and `PLAN.md` in the zip hold the full diagrams.

Layers, outermost first:

1. **Intake** — FastAPI service (`/runs`, `/runs/{id}`, `/runs/{id}/resume`) and the CLI (`forensibot.run`). Both go through `RunManager` (`runner.py`), whose `start_run` / `resume_run` return a `RunView` (run, case record, audit log).
2. **Agent loop** (`agent/`) — LangChain v1 `create_agent` on LangGraph, with eight LLM-facing tools (validate file, score quality, route, request information, update record, generate report, finalize, read status). The model is `ChatAnthropic` or a scripted fake model driven by the scenario.
3. **Policy layer** (`policy/engine.py` + `agent/middleware.py`) — `PolicyEngine` is pure Python with no LangChain dependency; `PolicyMiddleware` adapts it into the agent's `wrap_tool_call` / `after_model` hooks. Denied calls never reach the tool: the model gets a denial `ToolMessage` and a `POLICY_DENIED` audit event with a reason code is written.
4. **Case service** — deterministic orchestration under the tools: calls adapters, updates the `CaseRecord`, appends `AuditEvent`s.
5. **Tool adapters** — protocols `FileStore`, `FileValidator`, `QualityScorer`, `ReportGenerator`, `Notifier`. `sim/` implementations are driven by scenario YAML; `adapters/` holds the real ones (reportlab PDF is real; OpenLQM CLI scorer and OpenCV validator are stubs).
6. **Records and approval gate** (`db/`) — `InMemoryRepository` or `SqlAlchemyRepository`, plus the LangGraph checkpointer.

`contracts.py` holds the shared Pydantic contracts used across all layers.

Invariants that the code and tests enforce — preserve them when changing anything:

- **No identification, ever.** The system judges image quality only. There is no matching tool, and `PolicyEngine.scan_forbidden` blocks identity/source/comparison wording (`FORBIDDEN_CLAIM`) before it can reach the case record, audit log or report. The pattern list is deliberately blunt; false positives are accepted.
- **The queue is computed by policy, not chosen by the model**: score ≥ 60 → specialist review, < 30 → re-capture, otherwise manual review. One retry (two attempts max) after a low or failed score.
- **Only a human can finalize.** `finalize_case` triggers a LangGraph `interrupt()`; the run pauses as `awaiting_approval` and resumes with an `ApprovalDecision`. Finalize must be the only tool call in its turn (`FINALIZE_NOT_SOLE_CALL`) and requires all files handled (`FILES_PENDING`). A rejection yields a revised summary and a new report version; after two rejections the case escalates.
- **Missing authorization means touch nothing**: one information request, then pause.
- **Tool calls in one model turn run sequentially in listed order.** Live Claude batches tool calls; running them concurrently once marked the original file as the duplicate. There is a regression test for this.

### Scenarios

`scenarios/*.yaml` (nine of them) are both the simulated world and the acceptance tests: each defines the case, the scripted adapter responses (scores per attempt, corrupt/duplicate files), scripted model behaviour for the fake LLM, reviewer decisions, and an `expect` block (final status, per-file queue, required audit events, reason codes, report versions, notifications). `--check` and the notebook's scoreboard both evaluate against `expect`. Quality scores are scripted — the synthetic images in the notebook are drawn to *look like* their score; nothing measures pixels.

### Notebook

`poc/ForensiBot_POC.ipynb` drives the real `RunManager` through `poc_helpers.py` (imported as `H`), which provides the case builder (`make_case`), synthetic image generation, tables and charts. Section 7 replays recordings from `poc/live_runs/*.json` unless `USE_LIVE_CLAUDE = True` and an API key is present. The notebook is committed with outputs and must run top to bottom offline with zero errors. Cells marked `JUDGE: CHANGE THIS` are the intended edit points for readers.
