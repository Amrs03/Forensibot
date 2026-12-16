"""The nine tools the model can call, and the real actions behind them.

Every tool does real work: it opens real files, computes a score from real pixels, copies files into
queue folders, writes a PDF, sends or writes an email, and records the result in SQLite.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List

from . import imaging, notify
from .config import Settings
from .policy import PolicyEngine
from .report import build_report
from .store import Store

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {"name": "get_case_status",
     "description": "Read the case: authorization, goal, each file (id, name, handled or not, score, queue) and the "
                    "report state. Always call this first. Read-only.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "record_plan",
     "description": "Write down your plan as a short ordered list of steps before you start working. "
                    "Describe only the work to be done, never identity or comparison.",
     "input_schema": {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"}}},
                      "required": ["steps"]}},
    {"name": "validate_file",
     "description": "Open one file for real: format from its bytes, readable, complete, size, SHA-256 (duplicate "
                    "detection), capture metadata. Duplicates are skipped automatically.",
     "input_schema": {"type": "object", "properties": {"file_id": {"type": "string"}}, "required": ["file_id"]}},
    {"name": "score_quality",
     "description": "Compute the image-quality score (0-100) from the pixels. A second attempt is allowed once, only "
                    "with preprocess=true (contrast clean-up), and only if the first score was below the specialist "
                    "threshold or the scorer failed.",
     "input_schema": {"type": "object", "properties": {"file_id": {"type": "string"},
                                                       "preprocess": {"type": "boolean"}}, "required": ["file_id"]}},
    {"name": "route_file",
     "description": "Send a scored file to its queue. The queue is computed by the policy engine from the score; you "
                    "do not choose it. Give a short factual note about image quality only.",
     "input_schema": {"type": "object", "properties": {"file_id": {"type": "string"}, "note": {"type": "string"}},
                      "required": ["file_id", "note"]}},
    {"name": "request_information",
     "description": "Send a real email asking for something missing: a replacement for an unreadable file "
                    "(give file_id) or the missing authorization.",
     "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}, "file_id": {"type": "string"}},
                      "required": ["reason"]}},
    {"name": "update_case_record",
     "description": "Write the case summary: counts per queue, what needs a human, what was requested. "
                    "Image quality and work done only.",
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}},
    {"name": "generate_report",
     "description": "Write the PDF report for the case. Needs a summary and every file handled.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "finalize_case",
     "description": "Ask the human reviewer to approve the report. The run pauses until a person decides. "
                    "Must be the only tool call in its turn.",
     "input_schema": {"type": "object", "properties": {}}},
]


def public_file(fid: str, f: Dict[str, Any]) -> Dict[str, Any]:
    v = f.get("validation") or {}
    return {"file_id": fid, "name": f["name"], "disposition": f["disposition"],
            "validated": bool(f.get("validation")), "readable": v.get("ok"),
            "problems": v.get("problems"), "duplicate_of": v.get("duplicate_of"),
            "scores": f["scores"], "attempts": f["attempts"], "queue": f.get("queue")}


class Tools:
    def __init__(self, settings: Settings, store: Store, policy: PolicyEngine):
        self.s, self.store, self.policy = settings, store, policy

    def run(self, name: str, args: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
        return getattr(self, "t_" + name)(args, state)

    # ------------------------------------------------------------------ read
    def t_get_case_status(self, args, state):
        case = state["case"]
        problem = self.policy.authorization_problem(case)
        return {"case_id": case["case_id"], "goal": state["goal"], "authorized": problem is None,
                "authorization_problem": problem, "reviewer": case.get("reviewer_email"),
                "thresholds": {"specialist_review_min": self.s.specialist_min_score,
                               "recapture_below": self.s.recapture_max_score},
                "files": [public_file(k, v) for k, v in state["files"].items()],
                "summary_written": bool(state.get("summary")),
                "report_version": (state.get("report") or {}).get("version"),
                "revisions_requested_by_reviewer": state["revisions"]}

    def t_record_plan(self, args, state):
        state["plan"] = [str(x) for x in args.get("steps", [])]
        return {"recorded": True, "steps": len(state["plan"])}

    # ------------------------------------------------------------------ files
    def t_validate_file(self, args, state):
        fid = args["file_id"]
        f = state["files"][fid]
        seen = {v["validation"]["sha256"]: k for k, v in state["files"].items()
                if v.get("validation") and v["validation"].get("sha256") and v["validation"]["ok"] and k != fid}
        v = imaging.validate(Path(f["path"]), seen, fid, self.s.min_side_px, self.s.max_file_mb)
        f["validation"] = v
        if v["ok"] and v.get("duplicate_of"):
            f["disposition"] = "duplicate_skipped"
            f["note"] = "Duplicate of %s (identical SHA-256); not scored again." % v["duplicate_of"]
        return {"file_id": fid, "readable": v["ok"], "problems": v["problems"], "format": v.get("format"),
                "size": "%sx%s" % (v.get("width"), v.get("height")) if v.get("width") else None,
                "dpi": v.get("dpi"), "duplicate_of": v.get("duplicate_of"),
                "next": ("skipped as duplicate" if v.get("duplicate_of") else
                         "score it" if v["ok"] else "unreadable: ask for a replacement with request_information")}

    def t_score_quality(self, args, state):
        fid = args["file_id"]
        f = state["files"][fid]
        pre = bool(args.get("preprocess"))
        f["attempts"] += 1
        try:
            res = imaging.score_file(Path(f["path"]), preprocess_first=pre,
                                     previous=f["scores"][-1] if f["scores"] else None)
        except Exception as exc:  # the scorer failing on one file must not stop the case
            f["score_errors"] += 1
            return {"file_id": fid, "error": "scorer failed: %s" % exc, "attempts_used": f["attempts"],
                    "can_retry": f["attempts"] < self.s.max_quality_attempts}
        f["scores"].append(res["score"])
        f["details"].append(res)
        return {"file_id": fid, "score": res["score"], "preprocessed": res["preprocessed"],
                "components": res["components"], "scorer": res["scorer"], "attempts_used": f["attempts"],
                "can_retry": f["attempts"] < self.s.max_quality_attempts and res["score"] < self.s.specialist_min_score}

    def t_route_file(self, args, state):
        fid = args["file_id"]
        f = state["files"][fid]
        score = f["scores"][-1] if f["scores"] else None
        queue = self.policy.queue_for(score)
        dest = Path(state["case_dir"]) / "queues" / queue
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f["path"], dest / f["name"])      # a real, checkable file action
        f["queue"], f["disposition"], f["note"] = queue, "routed", args.get("note", "")
        return {"file_id": fid, "queue": queue, "decided_by": "policy engine",
                "score_used": score, "copied_to": str(dest / f["name"])}

    # ------------------------------------------------------------------ outbound
    def t_request_information(self, args, state):
        case = state["case"]
        fid = args.get("file_id")
        to = case.get("reviewer_email") or "reviewer@localhost"
        subject = "[ForensiBot] %s: information needed" % case["case_id"]
        body = ("Case %s\n\n%s\n\n%s\n\n-- ForensiBot (image-quality triage only; no identification)\n" % (
            case["case_id"], args["reason"],
            ("File: %s" % state["files"][fid]["name"]) if fid in state["files"] else ""))
        res = notify.send_email(self.s, to, subject, body, run_id=state["run_id"])
        state["notifications"].append({"kind": "information_request", **res})
        if fid in state["files"]:
            f = state["files"][fid]
            f["disposition"], f["note"] = "replacement_requested", "Replacement requested: %s" % args["reason"]
        if self.policy.authorization_problem(case):
            state["waiting_for_authorization"] = True
        return {"sent": res["sent"], "mode": res["mode"], "to": to, "note": res["note"]}

    # ------------------------------------------------------------------ record + report
    def t_update_case_record(self, args, state):
        state["summary"] = args["summary"].strip()
        return {"saved": True, "characters": len(state["summary"])}

    def t_generate_report(self, args, state):
        version = state["report_version"] + 1
        path = build_report(state, Path(state["case_dir"]) / "report", version, self.s.model, imaging.SCORER_NAME)
        state["report_version"] = version
        state["report"] = {"path": str(path), "version": version}
        return {"report_version": version, "path": str(path), "bytes": path.stat().st_size}

    def t_finalize_case(self, args, state):  # handled by the agent loop (it pauses); never executed directly
        raise RuntimeError("finalize_case is handled by the agent loop")
