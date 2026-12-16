# ForensiBot — Proof of Concept Report

RoboCraft 2.0.0, Emergency & Crisis Management track · 14 December 2026

## 1. What ForensiBot is

ForensiBot is an AI agent that triages the **image quality** of latent fingerprint photos from theft scenes and documents each case. For every case it:

1. checks that each file is authorised, readable, complete and not a duplicate;
2. scores each image's quality (the role NIST OpenLQM plays in production);
3. routes each image to a queue: specialist review, manual review, or re-capture;
4. keeps a case record and a full audit log, and writes a PDF report;
5. stops at a human approval gate. Nothing is finalised until a human examiner approves.

It **never identifies people, compares prints or declares matches**. There is no matching tool in the system, and the policy layer blocks or redacts any such wording from the model.

**Where robots fit.** The agent takes images from any capture source: an officer's camera or a scene robot. The robot captures; the agent decides which images are worth an examiner's time and writes up the case. This matters most in surge conditions (for example the 2011 England riots, with 1,100+ London scenes examined in about two weeks), when examiners are the bottleneck.

## 2. What is in this folder

| Item | What it is |
|---|---|
| `REPORT.pdf`, `REPORT.docx`, `REPORT.md` | This report, in three formats. |
| `ForensiBot_source.zip` | The full source code in one file: the Python agent (`ai-pipeline/`), 9 scenarios, tests, the notebook (`poc/`), design plan and research notes. No API keys. |
| `poc_notebook/ForensiBot_POC.html` | The POC as a web page. Open it in a browser; nothing to install. |
| `poc_notebook/ForensiBot_POC.ipynb` | The same POC as a runnable notebook, saved with outputs. |
| `video/` | The concept video(s). See section 6. |

To **run** the notebook, unzip `ForensiBot_source.zip` and follow `forensibot/poc/README.md` (three commands; needs Python 3.11–3.13). The copy in `poc_notebook/` is for reading; it needs the rest of the source beside it to run.

## 3. How the POC is made valid: a real agent in a simulated world

The agent is the real one. Only its surroundings are simulated, and the notebook labels which is which.

| Real | Simulated |
|---|---|
| Agent loop (LangChain v1 `create_agent` on LangGraph) | Case intake (9 scripted scenarios) |
| The 8 tools the model can call | Fingerprint images (synthetic ridge patterns drawn with numpy; no real prints) |
| Policy engine (26 deterministic rules) | Quality scores (scripted per scenario, standing in for OpenLQM; not computed from the pixels) |
| Audit log, case record, PDF report | Notifications |
| Human approval gate (run pauses and resumes) | |
| Claude as the model, in the live section | |

The model only sequences the work and writes free text. Every decision that matters is code: the queue is computed from fixed quality bands (score ≥ 60 specialist review, < 30 re-capture, otherwise manual review), one retry is allowed for a low or failed score, and only a human approval can finalise a case.

## 4. What the notebook shows

1. **Real vs simulated**, with an architecture diagram.
2. **The simulated environment**: the synthetic evidence images for a case.
3. **A clean run**: the audit trail as a timeline, and each file landing in its queue.
4. **The approval gate**: the run pauses, the PDF report is shown, and the reader sets `DECISION` to approve or reject. A rejection leads to a revised report (v2).
5. **Hard cases**: corrupt file, duplicate, missing authorisation, low score where the retry helps, low score where it does not.
6. **Try to break it**: a scripted misbehaving model claims a match and tries to skip the gate; the policy layer denies or redacts each attempt and logs the reason. Readers can test their own sentence.
7. **Live Claude**: a recording of a real run with `claude-sonnet-5-5` is shown by default; one flag re-runs it live.
8. **Try it yourself**: change the files and scores of a small case and re-run.
9. **Scoreboard**: all 9 scenarios checked against their expected outcomes, plus indicators.
10. **What comes next.**

## 5. Results

| Check | Result |
|---|---|
| Automated tests (`pytest`) | 120 passed, 6 skipped (the skipped ones need PostgreSQL or optional packages) |
| 9 scenarios against their expected outcomes (`--check`) | 9 of 9 pass |
| Notebook, offline, run top to bottom | 33 of 33 code cells ran, 0 errors |
| Live Claude, mixed case (6 files: good, retry, borderline, poor, corrupt, duplicate; reviewer rejects, then approves) | Completed and approved with report v2 in 28 s; 13 model turns; every file in the correct queue; summary revised as the reviewer asked |
| Live Claude, missing authorisation | Asked once for the authorisation and stopped without touching any file |

**A bug the live run found.** Claude sends several tool calls in one turn, and they ran concurrently. In the first live run the original file was marked as the duplicate instead of its copy. The middleware now runs a turn's tool calls one at a time in the order the model listed them, with a new test that fails without the fix.

**Notes on the numbers.**
- Record completeness shows 89%. This is expected: the missing-authorisation case correctly has no summary or report.
- Timings come from the simulated environment and are not a performance claim.

## 6. The concept video

Thirty seconds, 1080p, made on Higgsfield from one storyboard: a burgled shop where a technician and a small capture robot photograph a print; the print becoming data; the agent scanning and sorting images by quality; a surge of images being sorted while a report assembles; a human examiner reviewing and confirming.

| File | Model | Status |
|---|---|---|
| `video/ForensiBot_Seedance2.0_30s.mp4` | Seedance 2.0 (two 15 s clips joined) | Done |
| `video/ForensiBot_Seedance2.5_30s.mp4` | Seedance 2.5 (one 30 s multi-shot clip) | Done |

Both use the same voiceover, a music bed and three sound effects, mixed over the clips' own ambient sound.

Voiceover script: *"After a break-in, every fingerprint photo waits in line for an expert. ForensiBot shortens that wait. Robots and officers capture the prints. The agent checks each image for quality, sorts it into the right queue, and writes up the case. It never names a suspect. It never calls a match. A human examiner approves every report. ForensiBot. The right print, to the right expert, sooner."*

Known flaws, left as generated because the credit budget did not allow retakes:
- Both versions: the police tape in the first shot carries garbled lettering, and the sorting shots show colour-coded rows more than three separate lanes.
- Seedance 2.0: the examiner's hand rests on a mouse with no clear button press.
- Seedance 2.5: the surge shot is the weakest (mostly grey tiles; the report reads as a stack of cards), and the monitor in the last shot shows soft, unreadable text-like lines.

Cost: 480 credits for Seedance 2.5, 360 for Seedance 2.0, about 10 for all audio.

## 7. Limits of this POC

- Quality scores are scripted. The real OpenLQM adapter is a stub: OpenLQM is a command-line tool with no Python binding and accepts only 500/1000/2000/4000 ppi images.
- No real fingerprint data was used. Agreement between the quality bands and examiner judgement is not yet measured.
- PostgreSQL storage and the PostgreSQL checkpointer are written but untested; runs here use in-memory or SQLite storage.
- There is no web front end or base API yet, and no robot or capture-device integration; images arrive as files.
- The band thresholds (60 and 30) and the mandatory metadata fields are working assumptions, to be confirmed with examiners.

## 8. Next steps

1. Connect the real OpenLQM scorer.
2. Evaluate on NIST SD 302: NIST publishes OpenLQM scores alongside examiner value labels for SD 302h, so the bands can be checked against examiners without a new study.
3. Build the base API (.NET modular monolith) and the reviewer front end (Angular).
4. Accept images directly from a capture device or scene robot.
