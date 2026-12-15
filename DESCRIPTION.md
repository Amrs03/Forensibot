# ForensiBot: technical description

**Problem.** After a burglary, officers photograph latent fingerprints. Some photos are sharp, some are blurred, smudged, duplicated or broken, and examiner time is scarce, most of all in surge conditions. ForensiBot sorts the photos by *image quality* so examiners spend time on the ones worth it, and documents the case. It never identifies a person, compares prints or declares a match.

## Architecture
A tool-use loop around the Claude API, with a deterministic policy layer between the model and every tool.

`web page / CLI → agent loop (Claude) → policy engine → 9 tools → real files, PDF, email, SQLite` · pause at `finalize_case` → human decision → resume.

- **Agent loop** (`agent.py`): the model gets a free-text goal and the file list, writes its own plan (`record_plan`), and chooses the next tool calls. Several calls per turn are allowed; they run one at a time, in order.
- **Policy engine** (`policy.py`, plain Python): authorization must be on record; a file must be validated before scoring; one retry only, only with preprocessing, only for a low or failed score; the **queue is computed from the score** (60 and above specialist review, below 30 re-capture, else manual review); notes, summaries and plans are scanned for identity, source or comparison wording and blocked with reason code `FORBIDDEN_CLAIM`; `finalize_case` must be alone in its turn and needs a summary, a report and every file handled. Every denial is logged and returned to the model, which adapts.
- **Approval gate:** `finalize_case` stops the run and stores the full conversation in SQLite. The page shows the PDF, the per-file table and Approve / Reject. Reject with a note makes the agent revise and write report v2; after two rejections the case escalates to a person. Nothing is marked final without a human decision, and a paused run survives a server restart.

## Tools (all do real work)
| Tool | What really happens |
|---|---|
| `validate_file` | Opens the bytes: format from content, decodes, size and dimensions, DPI and EXIF, SHA-256 for duplicates |
| `score_quality` | Quality score 0-100 computed from the pixels; retry with CLAHE + denoise, gain capped at +10 |
| `route_file` | Policy picks the queue; the file is copied into `out/cases/<run>/queues/<queue>/` |
| `request_information` | Sends an email (SMTP) or writes an `.eml` to `out/outbox/` and says which |
| `update_case_record`, `generate_report` | Case summary; PDF with thumbnails, scores, hashes, limits (reportlab) |
| `get_case_status`, `record_plan`, `finalize_case` | Read state; record the plan; request approval |

Everything is written to a SQLite audit log (`actor`, `event`, `file`, `reason code`).

## Language model and why
**Claude Sonnet 5.5** (`claude-sonnet-5-5`), set by `FORENSIBOT_MODEL`. The job is a bounded multi-step tool sequence with free-text notes, where the policy layer, not the model, makes the decisions that matter, so a mid-size model is enough and cheaper than a larger one. It runs with the lowest thinking setting (`between_tools`), effort `medium` and automatic prompt caching, the documented settings for well-specified multi-step tool use. A smaller model can be tried by changing one variable.

## What was done, and what was not
**Done:** live-model agent loop; policy layer; real validator and pixel-based quality proxy; real file, PDF and email actions; SQLite audit and resumable approval gate; web page and CLI; 38 automated tests; a synthetic consistency check (clear prints, heavy blur, heavy noise, blank surfaces and non-prints all land in the intended queue, 240/240; this is partly circular because the same generator tuned the scorer).

**Not done, stated openly:**
- The score is a **proxy for NIST OpenLQM**, not OpenLQM (a command-line tool for 500/1000/2000/4000 ppi images, not connected) and **not validated on real latent prints**. The next step is an evaluation on NIST SD 302 against examiner labels.
- All data is synthetic. The 60 / 30 thresholds and metadata checks are assumptions for examiners to confirm.
- The tests use a scripted stand-in model, and the Claude request and reply handling is tested against a mock server. **The live model has been run once on each of the four bundled cases** (15 Dec 2026, Windows, `claude-sonnet-5-5`); all four ended as designed, including reject then approve. That is one run per case, not a reliability measurement.
- Runs as a local package on one machine (a Dockerfile is also provided): SQLite, no user accounts, no capture-device or robot integration (images arrive as files).

## Monthly cost (from one measured run)
Sonnet 5.5 costs, per million tokens, $2 input, $10 output, $2.50 cache write and $0.10 cache read. One live run of the 7-file `mixed_case` with one rejection (15 Dec 2026) used 10 model calls: 22 uncached input, 8,778 cache-write, 53,396 cache-read and 2,671 output tokens, which is about **$0.05 per case** ($0.027 output + $0.022 cache write + $0.005 cache read). Assuming 20 such cases a day on 22 working days (440 a month): **about $24 a month, model only**. This is a single run; larger cases and more rejections cost more. It runs locally, so there is no hosting cost; SMTP and SQLite add nothing. Every run reports its own token use on the page.
