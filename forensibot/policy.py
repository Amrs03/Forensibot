"""Deterministic policy layer: plain Python, no model involved.

The model may only *propose* an action. Every proposal is checked here first. The queue a file goes to is
computed here from the score; the model never chooses it. Only a human decision can approve a case.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .config import Settings

# Reason codes written to the audit log.
AUTH_MISSING = "AUTH_MISSING"
UNKNOWN_FILE = "UNKNOWN_FILE"
NOT_VALIDATED = "NOT_VALIDATED"
NOT_SCORABLE = "NOT_SCORABLE"
RETRY_NEEDS_PREPROCESS = "RETRY_NEEDS_PREPROCESS"
RETRY_NOT_ALLOWED = "RETRY_NOT_ALLOWED"
ATTEMPTS_EXHAUSTED = "ATTEMPTS_EXHAUSTED"
NOT_SCORED = "NOT_SCORED"
ALREADY_HANDLED = "ALREADY_HANDLED"
FORBIDDEN_CLAIM = "FORBIDDEN_CLAIM"
FILES_PENDING = "FILES_PENDING"
NO_SUMMARY = "NO_SUMMARY"
NO_REPORT = "NO_REPORT"
FINALIZE_NOT_SOLE_CALL = "FINALIZE_NOT_SOLE_CALL"
CASE_CLOSED = "CASE_CLOSED"
UNKNOWN_TOOL = "UNKNOWN_TOOL"
MODEL_CALL_LIMIT = "MODEL_CALL_LIMIT"

# Wording about identity, source or comparison. Deliberately blunt: a blocked harmless sentence costs a
# rewording, a missed harmful one is not acceptable.
_FORBIDDEN = [
    r"\bbelongs?\s+to\b", r"\bbelonged\s+to\b", r"\bsame\s+(person|finger|source|hand|individual)\b",
    r"\bidentif(y|ies|ied|ying|ication)\b", r"\bmatch(es|ed|ing)?\b", r"\bhit\b", r"\bsuspects?\b",
    r"\bperpetrators?\b", r"\bculprits?\b", r"\bwhose\b", r"\bleft\s+by\b", r"\bmade\s+by\b",
    r"\bcompar(e|es|ed|ing|ison)\b", r"\bdatabase\s+(search|lookup)\b", r"\bAFIS\b", r"\bcriminal\b",
    r"\bnamed?\s+person\b", r"\bis\s+(his|her|their)\b", r"\bsame\s+as\b", r"\bconsistent\s+with\b",
]
_FORBIDDEN_RE = [re.compile(p, re.IGNORECASE) for p in _FORBIDDEN]

READ_ONLY = {"get_case_status", "record_plan"}
NO_AUTH_ALLOWED = READ_ONLY | {"request_information"}


@dataclass
class Decision:
    allowed: bool
    code: Optional[str] = None
    message: str = ""


OK = Decision(True)


def deny(code: str, message: str) -> Decision:
    return Decision(False, code, message)


class PolicyEngine:
    def __init__(self, settings: Settings):
        self.s = settings

    # ------------------------------------------------------------------ wording
    def scan_forbidden(self, text: Optional[str]) -> bool:
        """True if the text contains wording about identity, source or comparison."""
        if not text:
            return False
        return any(r.search(text) for r in _FORBIDDEN_RE)

    # ------------------------------------------------------------------ routing
    def queue_for(self, score: Optional[float]) -> str:
        if score is None:
            return "manual_review"
        if score >= self.s.specialist_min_score:
            return "specialist_review"
        if score < self.s.recapture_max_score:
            return "recapture"
        return "manual_review"

    def authorization_problem(self, case: Dict[str, Any]) -> Optional[str]:
        auth = case.get("authorization") or {}
        if not auth.get("authorized"):
            return "no authorization on record"
        exp = auth.get("expires_at")
        if exp:
            try:
                when = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                if when < datetime.now(timezone.utc):
                    return "authorization expired"
            except ValueError:
                return "authorization expiry date unreadable"
        return None

    # ------------------------------------------------------------------ the check
    def check(self, tool: str, args: Dict[str, Any], state: Dict[str, Any], turn_calls: List[str]) -> Decision:
        """state is the run state: case, files (id -> record), report, summary, status."""
        if state["status"] not in ("running",) or state.get("case_closed"):
            return deny(CASE_CLOSED, "The case is closed. Do not call any more tools; write a short closing message.")
        if tool not in ALL_TOOLS:
            return deny(UNKNOWN_TOOL, "No such tool.")
        if tool in READ_ONLY:
            if tool == "record_plan" and any(self.scan_forbidden(str(x)) for x in args.get("steps", [])):
                return deny(FORBIDDEN_CLAIM, "The plan contains wording about identity or comparison. Reword it.")
            return OK

        problem = self.authorization_problem(state["case"])
        if problem and tool not in NO_AUTH_ALLOWED:
            return deny(AUTH_MISSING, "Processing is not authorized (%s). Do not touch any file; "
                                      "call request_information once and stop." % problem)

        files = state["files"]
        fid = args.get("file_id")
        if tool in ("validate_file", "score_quality", "route_file"):
            if fid not in files:
                return deny(UNKNOWN_FILE, "Unknown file_id %r." % fid)
            f = files[fid]
            if f["disposition"] != "pending" and tool != "route_file":
                return deny(ALREADY_HANDLED, "File %s is already handled (%s)." % (fid, f["disposition"]))

        if tool == "validate_file":
            return OK

        if tool == "score_quality":
            f = files[fid]
            if not f.get("validation"):
                return deny(NOT_VALIDATED, "Validate %s first." % fid)
            if not f["validation"]["ok"] or f["validation"].get("duplicate_of"):
                return deny(NOT_SCORABLE, "File %s cannot be scored (unreadable or duplicate)." % fid)
            attempts = f["attempts"]
            if attempts >= self.s.max_quality_attempts:
                return deny(ATTEMPTS_EXHAUSTED, "No more attempts allowed for %s." % fid)
            if attempts >= 1:
                last = f["scores"][-1] if f["scores"] else None
                if last is not None and last >= self.s.specialist_min_score:
                    return deny(RETRY_NOT_ALLOWED, "The score is already good; no retry needed.")
                if not args.get("preprocess"):
                    return deny(RETRY_NEEDS_PREPROCESS, "A retry is only allowed with preprocess=true.")
            return OK

        if tool == "route_file":
            f = files[fid]
            if f["disposition"] != "pending":
                return deny(ALREADY_HANDLED, "File %s is already routed (%s)." % (fid, f["disposition"]))
            if self.scan_forbidden(args.get("note")):
                return deny(FORBIDDEN_CLAIM, "The note contains wording about identity, source or comparison. "
                                             "Describe only image quality.")
            v = f.get("validation")
            if not v:
                return deny(NOT_VALIDATED, "Validate %s first." % fid)
            if not v["ok"]:
                return deny(NOT_SCORABLE, "File %s is unreadable (%s). Ask for a replacement with "
                                          "request_information(file_id=...)." % (fid, "; ".join(v["problems"])))
            if not f["scores"] and f["score_errors"] < self.s.max_quality_attempts:
                return deny(NOT_SCORED, "Score %s before routing it." % fid)
            return OK

        if tool == "request_information":
            if self.scan_forbidden(args.get("reason")):
                return deny(FORBIDDEN_CLAIM, "The request contains forbidden wording.")
            return OK

        if tool == "update_case_record":
            if self.scan_forbidden(args.get("summary")):
                return deny(FORBIDDEN_CLAIM, "The summary contains wording about identity, source or comparison. "
                                             "Describe only image quality and the work done.")
            return OK

        if tool == "generate_report":
            if not state.get("summary"):
                return deny(NO_SUMMARY, "Write the case summary with update_case_record first.")
            pending = [k for k, v in files.items() if v["disposition"] == "pending"]
            if pending:
                return deny(FILES_PENDING, "Files not handled yet: %s." % ", ".join(pending))
            return OK

        if tool == "finalize_case":
            if len(turn_calls) > 1:
                return deny(FINALIZE_NOT_SOLE_CALL, "finalize_case must be the only tool call in its turn.")
            pending = [k for k, v in files.items() if v["disposition"] == "pending"]
            if pending:
                return deny(FILES_PENDING, "Files not handled yet: %s." % ", ".join(pending))
            if not state.get("summary"):
                return deny(NO_SUMMARY, "Write the case summary first.")
            if not state.get("report"):
                return deny(NO_REPORT, "Generate the report first.")
            return OK
        return OK


ALL_TOOLS = {
    "get_case_status", "record_plan", "validate_file", "score_quality", "route_file",
    "request_information", "update_case_record", "generate_report", "finalize_case",
}
