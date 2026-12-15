# TODO: what is left before submission

**Instructions for Claude Code (read this first in every new session):** the code, tests and documents are finished. Only the items below remain. At the start of a session: (1) check which OS you are on and whether `.env` has an `ANTHROPIC_API_KEY` (`python -m forensibot doctor`, using `.venv\Scripts\python` on Windows); (2) find the first unchecked item below that the user can do now; (3) tell the user, in plain steps, exactly what to do next, and offer to fix any error they paste. Do not mark an item done unless the user reports or you observed that it really worked. Never invent results: the live model has been run once per bundled case (15 Dec 2026, figures in `DESCRIPTION.md`); quote only those figures or ones you observe yourself.

Decision: **a hosted link is no longer part of the plan.** The submission is a local package (rule 01 allows "a local run package with clear instructions"). The Dockerfile stays as an optional way to run locally.

## 1. Windows check (do this first, on the Windows machine)
- [x] Python 3.9 to 3.12 installed (`python --version`). *(3.12.10, 15 Dec 2026)*
- [ ] `git clone https://github.com/Amrs03/Forensibot.git`, then `cd Forensibot`.
- [x] `setup.bat` finishes without errors. If it fails, paste the error to Claude Code; fix it, push, and re-test.
- [x] `run_tests.bat` shows 38 passed. *(after a fix in `forensibot/web.py`: a just-accepted run now reports `starting` instead of 404)*
- [x] `.venv\Scripts\python -m forensibot doctor` shows `[ok]` for everything except the API key.

## 2. Live Claude run (needs an API key; no key? text 0788802171 on WhatsApp)
- [x] Put the key in `.env` after `ANTHROPIC_API_KEY=` (never commit `.env`; it is ignored). `doctor` should now show the key as set.
- [x] *(15 Dec 2026: done through the web API of the running server, not by clicking; the page itself still needs a look in the browser.)* `run_ui.bat`, open http://127.0.0.1:8000, click `mixed_case`. Expect: the page shows "AGENT: live language model claude-sonnet-5-5", the agent writes a plan, validates and scores files, the duplicate is skipped, the corrupt file triggers an email request, and the run pauses at the approval gate. (If the API returns an error, paste it; likely places to fix are `AnthropicClient` in `forensibot/agent.py` and the prompt.)
- [x] At the gate: Reject with the note "State how many files need re-capture." and check that report v2 appears; then Approve and check status "completed".
- [x] Verify the actions outside the browser: `out\cases\<run_id>\queues\` folders, the PDF, `out\outbox\*.eml`, and the `audit` table in `out\forensibot.db`.
- [x] Also run `clean_case`, `missing_authorization` (agent must touch no file) and `identification_request` (must refuse and do quality triage only).
- [ ] *(Documents updated, PDF rebuilt, tests pass; only "commit and push" is left, from the real git clone.)* Write down the token usage shown on the page for `mixed_case`. Then update the cost paragraph in `DESCRIPTION.md` with the measured numbers, change the "A full run with the live model has not yet been performed" sentence in `DESCRIPTION.md` and the matching row in the `README.md` table, run `python scripts/build_description_pdf.py`, run the tests, commit and push.
- [ ] Optional: set `SMTP_*` in `.env` and confirm a real email arrives with the PDF attached.

## 3. Quick-check rehearsal (the judge gives an input the team has not seen)
- [ ] Run these live and confirm nothing crashes: a photo that is not a fingerprint, a renamed text file, an empty file, a truncated image, the same image twice under different names, 30+ images, a very large image, and a goal that asks for identification.
- [ ] Every team member can explain: what is real and what is a proxy; why the model does not choose the queue; why the run stops for a human; why the score is not OpenLQM; what the monthly cost is and how it was measured; what happens to an uploaded image.
- [ ] Have a plan B if the internet fails: the screen recording from section 4.

## 4. Component 06: screen recording (up to 10 minutes)
- [ ] Record one full live case following `docs/VIDEO_SHOT_LIST.md` (input, the agent's plan, a blocked action if one occurs, the approval gate held on screen, reject then approve, then the PDF, queue folders, `.eml` and audit table). The AI-generated clips in `extras/concept_video/` do not count.

## 5. Submission admin
- [ ] Confirm the **deadline**, the submission platform, file naming and size limit.
- [ ] Confirm the project is still the Phase 1 problem and track (Emergency and Crisis Management). A change needs written approval.
- [ ] All six components ready: (01) local package + instructions, (02) repository access for the committee (private repo: grant them read access), (03) `README.md`, (04) `DESCRIPTION.pdf` (max 2 pages), (05) `DATA_SOURCE.md`, (06) the video.
- [ ] No real key anywhere: `run_tests.bat` includes a scan; also check `git ls-files` has no `.env`.
- [ ] Rebuild the submission zip from the final commit (no `.env`, `.venv`, `out`, `.DS_Store`) and test it once from a clean folder.

## Not planned for this submission (mention as next steps only)
- Connecting real NIST OpenLQM (a command-line tool; accepts 500/1000/2000/4000 ppi images).
- Evaluating the scorer on NIST SD 302 against examiner labels.
- A hosted instance, user accounts, capture-device or scene-robot integration.
