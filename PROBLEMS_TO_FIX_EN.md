# ForensiBot: problems to fix before submission

The project compared against the RoboCraft Phase 2 rules ("what counts as a working model"). Each problem shows its status in the new version I have been building.

**Status key:** ✅ fixed and tested · ⚠️ partly fixed · ❌ still open (needs work from your team) · ❓ I need information from you

> Note: the fixes are in my working copy (132 tests pass, 9 of 9 scenarios pass, the notebook runs 36 code cells with no errors). The final submission zip has not been assembled yet.

---

## A. Problems that affect the "working model" conditions (risk of disqualification or lost points)

| # | Problem | Why it matters | Status |
|---|---|---|---|
| 1 | **The quality score is scripted per scenario** (`sim/scorer.py`), not computed from the image | Not allowed: "fake tool calls that return fixed results written in the code" | ✅ Added `pixel_scorer.py`, which computes the score from the pixels (ridge coverage, contrast, orientation coherence, sharpness) |
| 2 | **The judge gives a new image** and the system could not score it | 10 points in the quick check | ✅ `run --images FOLDER` plus a browser upload page; the result follows the image |
| 3 | **The default mode `fake` is not a language model**, it is if/else code | "Splits the goal into steps by itself" (8 points) | ⚠️ With `ANTHROPIC_API_KEY` set, Claude is used automatically; without it the screen prints "OFFLINE scripted driver" |
| 4 | **Live Claude on the real pipeline was never run** (no API key was available) | We do not know it works end to end | ❌ Run it with your own key before submitting and before the quick check |
| 5 | **Notifications were simulated** (only logged) | "Action with an effect outside the chat" | ✅ Real `.eml` files are written to `out/outbox` (not sent over a network) |
| 6 | **Only one verifiable action** (the PDF) | More evidence is better | ✅ PDF + `.eml` files + a SQLite database with the audit log |
| 7 | **The real OpenLQM adapter is still a stub** (it has a TODO) | The "real" tool is not connected | ❌ Still a stub. A pixel-based proxy stands in for it, labelled "not OpenLQM, not validated" |
| 8 | **The proxy was calibrated on synthetic images only** | Accuracy on real prints is unknown | ❌ Evaluate it on NIST SD 302 or other permitted real data |

## B. Setup and instructions problems ("works with the delivered instructions")

| # | Problem | Status |
|---|---|---|
| 9 | `poc/README.md` only had Linux/Mac commands and `uv`; Windows needs different ones | ✅ `setup.bat`, `run_demo.bat`, `run_ui.bat`, `run_tests.bat`, `.sh` equivalents and a new README |
| 10 | The notebook in `poc_notebook/` cannot run alone (it needs the rest of the code) | ✅ Stated in the README and the report: it is for reading; run from `ForensiBot_source.zip` |
| 11 | OpenCV was an optional extra (`real`), so installs could be incomplete | ✅ Now a core dependency in `pyproject.toml` |
| 12 | **The `.bat` scripts were not run on Windows** (I ran the `.sh` versions on Linux) | ❌ Try `setup.bat` then `run_demo.bat` on a clean Windows machine |
| 13 | No test from a **clean machine** using the final zip | ❌ I will run a clean-install test in my sandbox, but a second team member's machine should also try it |
| 14 | `__MACOSX` and `.DS_Store` inside the original zip | ⚠️ Will be removed when the final package is assembled |

## C. Documentation and honesty problems (10 points for code quality and documentation)

| # | Problem | Status |
|---|---|---|
| 15 | The old report said "scores scripted" and "no real image measured", which is no longer true | ✅ Report rewritten (`REPORT.md/.docx/.pdf`) with the same level of honesty |
| 16 | No indication of which mode is running (real or simulated) | ✅ The terminal, the browser page and the notebook print "AGENT: ..." and there is a real vs simulated table |
| 17 | Possible API key in the code | ✅ Checked: no key in the code or notebook; `.env.example` is empty |
| 18 | Preprocessing (CLAHE) rescued blurry images unrealistically | ✅ Its gain is capped (×3), so heavily blurred photos stay in "re-capture" |

## D. Limits that cannot be fixed before submission (must be stated openly)

| # | Limit | Note |
|---|---|---|
| 19 | No real fingerprint data | All images are synthetic. Safer, but much cleaner than real latent prints |
| 20 | PostgreSQL storage and checkpointer are written but untested | Runs use SQLite or memory |
| 21 | The interface is one minimal page | No login, case list, reviewer queue or robot integration |
| 22 | The 60 and 30 thresholds and the required metadata fields are assumptions | Need confirmation from fingerprint examiners |
| 23 | The concept video has known flaws (garbled lettering on the police tape, etc.) | Listed in the report; regenerate if you want to fix them |

## E. Information I am missing (❓)

1. **The six mandatory submission components** and the **deadline**. A missing component means direct disqualification.
2. **The Phase 1 description**, to confirm the project has not changed track.
3. Submission details (file naming, platform, maximum size).

## F. Pre-submission checklist

- [ ] Put `ANTHROPIC_API_KEY` in `ai-pipeline/.env` and run `run_demo` once end to end with live Claude (and screen-record it as a backup)
- [ ] Make sure `.env` is **not** inside the zip
- [ ] Test on a clean machine: `setup.bat`, then `run_demo.bat`, then `run_ui.bat`
- [ ] Prepare a folder of "new" images for the quick check (`python -m forensibot.synth FOLDER 42`), plus real photos from your own capture if you can
- [ ] Every team member can explain: what is real, what is a proxy, and why the approval stop exists
- [ ] Prepare an answer to "why is the score not OpenLQM?" (in the report: it is a command-line tool that accepts 500/1000/2000/4000 ppi images, and integration is the next step)
- [ ] Re-check the deadline and the six mandatory components
