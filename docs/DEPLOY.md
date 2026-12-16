# Hosted link (component 01 allows "a direct run link")

The judge cannot be expected to own an API key, so host one instance and give the committee its URL plus an access code. The key stays in the host's environment, never in the repo.

1. Create a web service from this repository using the Dockerfile (`render.yaml` is a ready blueprint for Render; Fly.io, Railway or any Docker host works the same).
2. Set environment variables on the host: `ANTHROPIC_API_KEY` (use a key with a low spending limit and revoke it after judging), `FORENSIBOT_ACCESS_CODE` (any string; the page asks for it), `FORENSIBOT_DAILY_RUN_CAP` (limits spend), optionally the `SMTP_*` variables to really send email.
3. Mount a small persistent disk at `/data` so the audit log and paused runs survive restarts.
4. Open the URL, enter the access code in the page, click `mixed_case`, and confirm it reaches the approval gate. Do this an hour before judging and again right before the quick-check session.
5. Put the URL and the access code in the submission form, and keep the local-package instructions in `README.md` as the fallback.

Uploaded images are stored on the host's disk for the audit trail; say so on the submission and delete `/data/uploads` and `/data/cases` after judging.
