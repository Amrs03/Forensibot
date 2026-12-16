# Component 06: screen-recording shot list (up to 10 minutes)

The rules ask for a **real screen recording** of one full case, from input to action, with the human approval point clearly visible. The AI-generated concept clips in `extras/concept_video/` do **not** satisfy this; do not submit them as component 06.

Record after one successful live run with a real API key. macOS: Shift-Cmd-5; Windows: Win-G or OBS. Show the terminal and the browser.

1. (0:00) Say what ForensiBot is and what it never does. Show `README.md` "What is real" table.
2. Terminal: `python -m forensibot doctor` (all `[ok]`, key present). Start `./run_ui.sh`.
3. Browser: banner "AGENT: live language model claude-sonnet-5-5". Click `mixed_case`.
4. Narrate the live audit table: the **plan the model wrote**, validate / score / route calls, the duplicate skipped, the corrupt file and the emailed request, the **policy-denied** action with its reason code (if the model triggers one), retries.
5. Show the files table: scores, queues, thumbnails. Say the queue comes from policy, not from the model.
6. **Approval gate (hold here, 20+ seconds):** the status says "awaiting approval", the PDF is on screen, the run is paused. Optionally stop and restart the server to show the pause survives, then reload the page.
7. Click **Reject with note** ("State how many files need re-capture."). Show the agent revising and report v2 appearing.
8. Click **Approve**. Show status "completed".
9. Prove the action outside the browser: open `out/cases/<run_id>/queues/` in the file manager, open the PDF, open the `.eml` in `out/outbox/` (or the real inbox if SMTP is set), and run `sqlite3 out/forensibot.db "select seq,actor,event,reason from audit"`.
10. Run a **second, different input** (upload a few images of your own, or `identification_request`) to show it is not a one-case demo.
11. Close with the limits: proxy scorer, synthetic data only, thresholds are assumptions.
