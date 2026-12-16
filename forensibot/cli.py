"""Command line: run a case folder, serve the web page, make sample cases, check the setup."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import Agent, ConfigurationError
from .config import KEY_HELP, Settings, ROOT


def _print_run(agent: Agent, run_id: str) -> None:
    rec = agent.store.load_run(run_id)
    st = rec["state"]
    print("\n%-3s %-7s %-20s %-6s %-22s %s" % ("#", "actor", "event", "file", "reason", "message"))
    for e in agent.store.audit(run_id):
        print("%-3d %-7s %-20s %-6s %-22s %s" % (e["seq"], e["actor"], e["event"], e["file_id"] or "-",
                                                 e["reason"] or "-", (e["message"] or "")[:110]))
    print("\nrun %s: %s" % (run_id, st["status"]))
    for fid, f in st["files"].items():
        print("  %-4s %-28s %-22s score=%s queue=%s" % (fid, f["name"], f["disposition"], f["scores"] or "-", f.get("queue") or "-"))
    if st.get("report"):
        print("report: %s" % st["report"]["path"])
    for n in st["notifications"]:
        print("email: %s -> %s (%s)" % (n["kind"], n["to"], n["note"]))
    u = st["usage"]
    print("model: %s, %d call(s), %d in / %d out tokens (cache read %d)" % (
        st["model"], st["model_calls"], u["input_tokens"], u["output_tokens"], u["cache_read"]))
    if st.get("error"):
        print("error: %s" % st["error"])


def cmd_run(args) -> int:
    s = Settings.load()
    agent = Agent(s)
    try:
        agent.client  # fail early and clearly if there is no API key
    except ConfigurationError as exc:
        print("\nCannot start: %s\n" % exc)
        return 2
    print("AGENT: live language model %s (policy layer active)\n" % s.model)
    run_id = agent.start(Path(args.case), goal=args.goal)
    st = agent.store.load_run(run_id)["state"]
    while st["status"] == "awaiting_approval":
        pa = st["pending_approval"]
        print("\n=== HUMAN APPROVAL NEEDED (run %s) ===" % run_id)
        print("Report v%d: %s\nSummary: %s" % (pa["report_version"], pa["report_path"], pa["summary"]))
        for f in pa["files"]:
            print("  %-4s %-28s %-20s score=%s queue=%s" % (f["file_id"], f["name"], f["disposition"], f["scores"] or "-", f["queue"] or "-"))
        if args.auto_approve:
            ans = "a"
        else:
            ans = ""
            while ans[:1] not in ("a", "r"):
                ans = input("approve or reject [a/r]? ").strip().lower()
        note = "" if ans.startswith("a") else (input("note for the agent: ").strip() if not args.auto_approve else "")
        st = agent.resume(run_id, "approve" if ans.startswith("a") else "reject", note, reviewer="cli-reviewer")
    _print_run(agent, run_id)
    return 0 if st["status"] in ("completed", "needs_information") else 1


def cmd_serve(args) -> int:
    import uvicorn
    uvicorn.run("forensibot.web:app", host=args.host, port=args.port, log_level="info")
    return 0


def cmd_synth(args) -> int:
    from . import synth
    out = Path(args.out)
    synth.write_all_samples(out, seed=args.seed)
    print("Sample cases written to %s: %s" % (out, ", ".join(sorted(p.name for p in out.iterdir() if p.is_dir()))))
    return 0


def cmd_doctor(args) -> int:
    import platform
    s = Settings.load()
    ok = True
    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("[ok]   " if good else "[FAIL] ") + text)
    line(sys.version_info >= (3, 9), "Python %s" % platform.python_version())
    for mod in ("anthropic", "cv2", "numpy", "PIL", "reportlab", "fastapi", "uvicorn", "multipart"):
        try:
            __import__(mod)
            line(True, "package %s" % mod)
        except ImportError:
            line(False, "package %s is missing (run the setup script)" % mod)
    line(bool(s.api_key), "ANTHROPIC_API_KEY is set" if s.api_key else
         "ANTHROPIC_API_KEY is missing: copy .env.example to .env and put your key in it. " + KEY_HELP)
    try:
        s.output_dir.mkdir(parents=True, exist_ok=True)
        (s.output_dir / ".write_test").write_text("x")
        (s.output_dir / ".write_test").unlink()
        line(True, "output folder %s is writable" % s.output_dir)
    except OSError as exc:
        line(False, "cannot write to %s: %s" % (s.output_dir, exc))
    print("[info] email: %s" % ("SMTP %s:%d" % (s.smtp_host, s.smtp_port) if s.smtp_host else
                                "SMTP not configured; emails are written to out/outbox/ and NOT sent"))
    print("[info] model: %s" % s.model)
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="forensibot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the agent on a case folder (images + optional case.json)")
    r.add_argument("case")
    r.add_argument("--goal", default=None, help="free-text goal; default comes from case.json")
    r.add_argument("--auto-approve", action="store_true", help="approve at the gate without asking (for scripts)")
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("serve", help="start the web page")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(fn=cmd_serve)
    y = sub.add_parser("synth", help="write synthetic sample cases")
    y.add_argument("out", nargs="?", default=str(ROOT / "samples"))
    y.add_argument("--seed", type=int, default=42)
    y.set_defaults(fn=cmd_synth)
    d = sub.add_parser("doctor", help="check the setup")
    d.set_defaults(fn=cmd_doctor)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
