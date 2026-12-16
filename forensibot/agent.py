"""The agent: a plain tool-use loop around the Claude API, with the policy layer between model and tools.

The model decides which tool to call next and writes free text. It cannot choose queues, cannot skip the
policy checks and cannot close a case: `finalize_case` pauses the run and only a human decision resumes it.
The whole conversation is stored in SQLite, so a paused run survives a restart.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol

from . import imaging, notify, policy as P
from .config import KEY_HELP, Settings
from .policy import PolicyEngine
from .store import Store
from .tools import TOOL_SCHEMAS, Tools, public_file

SYSTEM_PROMPT = """You are ForensiBot, a triage assistant for latent fingerprint PHOTOS taken at theft scenes.
You judge the quality of IMAGES so that a human examiner's time goes to the pictures worth it, and you document the case.

You never identify a person, never compare prints, never say whose print something is, never mention suspects, \
matches or databases. You only describe image quality. A policy layer blocks and logs any wording about identity, \
source or comparison, and any request to identify or match: if the goal asks for that, refuse it in your closing \
message, do the quality triage only, and carry on.

How to work (you decide the order; plan it yourself):
1. Call get_case_status first, then record_plan with your own short list of steps.
2. If processing is not authorized, touch no file: call request_information once to ask for the authorization, then stop.
3. For each file: validate_file. Duplicates are skipped for you. If a file is unreadable, ask for a replacement with \
request_information(file_id=...). Otherwise score_quality, and route_file.
4. If a score is below the specialist threshold, you may retry ONCE with score_quality(preprocess=true). If the scorer \
fails, retry once the same way. After that, route what you have. The queue is computed by policy from the score: \
specialist review at or above the specialist threshold, re-capture below the re-capture threshold, manual review in \
between, and manual review when no score could be produced.
5. When every file is handled: update_case_record with a plain summary (counts per queue, what needs a human, what you \
requested), then generate_report, then finalize_case on its own in its turn. The run then pauses for a human.
6. If the reviewer rejects with a note, revise the summary to address the note, generate the report again and finalize again.
7. After approval, reply with a brief closing message and stop.

You may call several tools in one turn; they run one at a time in the order listed. If a tool is denied, read the reason \
code and adapt; do not repeat the same call. Keep notes short and factual: ridge detail, contrast, blur, missing area."""


class ModelClient(Protocol):
    def create(self, system: str, tools: List[Dict[str, Any]], messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Return {'content': [blocks], 'stop_reason': str, 'usage': {...}}."""


class AnthropicClient:
    """The real model. Needs ANTHROPIC_API_KEY. Prompt caching is on for the system prompt and tool list."""

    def __init__(self, settings: Settings, http_client: Any = None):
        if not settings.api_key:
            raise ConfigurationError(
                "No ANTHROPIC_API_KEY found. Put it in the .env file (see .env.example) or set it in the environment. "
                "ForensiBot's agent is a live language model and does not run without one. " + KEY_HELP)
        import anthropic
        self.model = settings.model
        kw = {"http_client": http_client} if http_client is not None else {}
        self.client = anthropic.Anthropic(api_key=settings.api_key, timeout=90.0, max_retries=3, **kw)

    def create(self, system, tools, messages):
        kw: Dict[str, Any] = {}
        if self.model.startswith("claude-sonnet-5-5"):
            # Sonnet 5.5 thinks by default. "between_tools" is its lowest setting; effort "medium" is the documented
            # starting point for well-specified multi-step tool use. temperature/top_p are rejected by this model.
            kw["thinking"] = {"type": "between_tools"}
            kw["output_config"] = {"effort": "medium"}
        resp = self.client.messages.create(
            model=self.model, max_tokens=8192, system=system, tools=tools, messages=messages,
            cache_control={"type": "ephemeral"},      # automatic prompt caching: the stable prefix is re-read cheaply
            **kw)
        content: List[Dict[str, Any]] = []
        for b in resp.content:
            if b.type == "text":
                content.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                content.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input or {})})
            elif b.type == "thinking":
                # must be passed back unchanged, even when empty (the API omits the text by default)
                content.append({"type": "thinking", "thinking": b.thinking or "", "signature": b.signature})
            elif b.type == "redacted_thinking":
                content.append({"type": "redacted_thinking", "data": b.data})
            else:
                content.append(b.model_dump(exclude_none=True))
        u = resp.usage
        return {"content": content, "stop_reason": resp.stop_reason,
                "usage": {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                          "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                          "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}}


class ConfigurationError(RuntimeError):
    pass


def load_case(folder: Path, settings: Settings) -> Dict[str, Any]:
    """Read case.json (if any) and list the files in the folder. Nothing is invented."""
    folder = Path(folder)
    meta: Dict[str, Any] = {}
    cj = folder / "case.json"
    if cj.exists():
        try:
            meta = json.loads(cj.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("case.json is not valid JSON: %s" % exc)
    meta.setdefault("case_id", folder.name.upper())
    meta.setdefault("authorization", {"authorized": False})
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.name != "case.json" and not p.name.startswith("."))
    return {"meta": meta, "files": files}


class Agent:
    def __init__(self, settings: Settings, store: Optional[Store] = None,
                 client_factory: Optional[Callable[[], ModelClient]] = None):
        self.s = settings
        self.store = store or Store(settings.db_path)
        self.policy = PolicyEngine(settings)
        self.tools = Tools(settings, self.store, self.policy)
        self._client_factory = client_factory or (lambda: AnthropicClient(settings))
        self._client: Optional[ModelClient] = None

    @property
    def client(self) -> ModelClient:
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    # ------------------------------------------------------------------ start
    def start(self, case_folder: Path, goal: Optional[str] = None, run_id: Optional[str] = None) -> str:
        info = load_case(Path(case_folder), self.s)
        meta = info["meta"]
        run_id = run_id or self.store.new_run_id()
        case_dir = self.s.output_dir / "cases" / run_id
        case_dir.mkdir(parents=True, exist_ok=True)
        if len(info["files"]) > self.s.max_files:
            raise ValueError("Too many files (%d). The limit is %d per case." % (len(info["files"]), self.s.max_files))
        files: Dict[str, Any] = {}
        for i, p in enumerate(info["files"], 1):
            files["f%d" % i] = {"name": p.name, "path": str(p), "disposition": "pending", "validation": None,
                                "scores": [], "details": [], "attempts": 0, "score_errors": 0, "queue": None, "note": ""}
        goal = goal or meta.get("goal") or "Triage these photos by image quality and prepare the report for approval."
        state: Dict[str, Any] = {
            "run_id": run_id, "case": meta, "goal": goal, "status": "running", "files": files, "plan": [],
            "summary": "", "report": None, "report_version": 0, "revisions": 0, "pending_approval": None,
            "notifications": [], "case_dir": str(case_dir), "model_calls": 0, "usage": {"input_tokens": 0, "output_tokens": 0,
                                                                                         "cache_read": 0, "cache_write": 0},
            "error": None, "final_message": None, "started_at": time.time(), "model": self.s.model}
        self.store.add_audit(run_id, "system", "RUN_STARTED", "Case %s with %d file(s). Goal: %s" % (
            meta["case_id"], len(files), goal))
        if self.policy.scan_forbidden(goal):
            self.store.add_audit(run_id, "policy", "GOAL_FLAGGED", "The goal asks for identification or comparison; "
                                 "ForensiBot will do image-quality triage only.", reason=P.FORBIDDEN_CLAIM)
        first = ("Goal from the officer: %s\n\nCase %s has %d file(s): %s.\nStart with get_case_status."
                 % (goal, meta["case_id"], len(files), ", ".join("%s=%s" % (k, v["name"]) for k, v in files.items())))
        messages = [{"role": "user", "content": first}]
        self.store.save_run(run_id, state, messages)
        self._loop(run_id, state, messages)
        return run_id

    # ------------------------------------------------------------------ resume (human decision)
    def resume(self, run_id: str, decision: str, note: str = "", reviewer: str = "reviewer") -> Dict[str, Any]:
        rec = self.store.load_run(run_id)
        if not rec:
            raise KeyError(run_id)
        state, messages = rec["state"], rec["messages"]
        if state["status"] != "awaiting_approval":
            raise ValueError("This run is not waiting for a decision (status: %s)." % state["status"])
        decision = decision.strip().lower()
        if decision not in ("approve", "reject"):
            raise ValueError('decision must be "approve" or "reject"')
        pend = state["pending_approval"]
        tuid = pend["tool_use_id"]
        state["pending_approval"] = None
        if decision == "approve":
            self.store.add_audit(run_id, "human", "APPROVAL_GRANTED", "Reviewer %s approved report v%d. %s" % (
                reviewer, pend["report_version"], note), data={"reviewer": reviewer})
            res = self._close_case(state, run_id)
            state["status"], state["case_closed"] = "running", True
            messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tuid,
                                                          "content": json.dumps(res)}]})
        else:
            state["revisions"] += 1
            state["report"] = None            # a new report is required before the next finalize
            self.store.add_audit(run_id, "human", "APPROVAL_REJECTED", "Reviewer %s rejected report v%d: %s" % (
                reviewer, pend["report_version"], note or "(no note)"), data={"reviewer": reviewer, "note": note})
            if state["revisions"] >= self.s.max_revisions:
                state["status"] = "escalated"
                self.store.add_audit(run_id, "system", "ESCALATED", "Rejected %d times: handed to a person, "
                                     "the agent stops." % state["revisions"])
                messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tuid,
                                 "content": "REVIEWER_REJECTED too often. The case is escalated to a person.",
                                 "is_error": True}]})
                self.store.save_run(run_id, state, messages)
                return state
            state["status"] = "running"
            messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tuid, "is_error": True,
                             "content": "REVIEWER_REJECTED: %s. Revise the summary to address this, call "
                                        "generate_report again, then finalize_case again." % (note or "no note given")}]})
        self.store.save_run(run_id, state, messages)
        self._loop(run_id, state, messages)
        return self.store.load_run(run_id)["state"]

    def _close_case(self, state: Dict[str, Any], run_id: str) -> Dict[str, Any]:
        case = state["case"]
        rep = Path(state["report"]["path"])
        body = ("Case %s has been approved by the reviewer.\n\n%s\n\nReport v%d is attached.\n\n"
                "-- ForensiBot (image-quality triage only; no identification)\n" % (
                    case["case_id"], state["summary"], state["report"]["version"]))
        res = notify.send_email(self.s, case.get("reviewer_email") or "reviewer@localhost",
                                "[ForensiBot] %s approved" % case["case_id"], body, rep, run_id)
        state["notifications"].append({"kind": "approval_notice", **res})
        self.store.add_audit(run_id, "system", "CASE_FINALIZED", "Case approved. Email: %s" % res["note"],
                             data={"email": res})
        return {"approved": True, "email": res["note"], "report": str(rep)}

    # ------------------------------------------------------------------ the loop
    def _loop(self, run_id: str, state: Dict[str, Any], messages: List[Dict[str, Any]]) -> None:
        try:
            while state["status"] == "running":
                if state["model_calls"] >= self.s.max_model_calls:
                    state["status"], state["error"] = "failed", "Model call limit reached (%d)." % self.s.max_model_calls
                    self.store.add_audit(run_id, "policy", "RUN_STOPPED", state["error"], reason=P.MODEL_CALL_LIMIT)
                    break
                resp = self.client.create(SYSTEM_PROMPT, TOOL_SCHEMAS, messages)
                state["model_calls"] += 1
                for k in ("input_tokens", "output_tokens", "cache_read", "cache_write"):
                    state["usage"][k] += int(resp.get("usage", {}).get(k, 0) or 0)
                content = resp["content"]
                messages.append({"role": "assistant", "content": content})
                for b in content:
                    if b["type"] == "text" and b["text"].strip():
                        self.store.add_audit(run_id, "agent", "MODEL_SAID", b["text"].strip()[:600])
                calls = [b for b in content if b["type"] == "tool_use"]
                stop = resp.get("stop_reason")
                if stop == "refusal":
                    state["status"], state["error"] = "stopped", "The model declined to continue (stop_reason=refusal)."
                    self.store.add_audit(run_id, "system", "RUN_STOPPED", state["error"])
                    break
                if stop == "max_tokens":
                    state["status"], state["error"] = "failed", "The model's reply was cut off (max_tokens)."
                    self.store.add_audit(run_id, "system", "RUN_FAILED", state["error"])
                    break
                if not calls:
                    self._end_of_run(run_id, state, content)
                    break
                names = [c["name"] for c in calls]
                results: List[Dict[str, Any]] = []
                paused = False
                for c in calls:
                    out, pause = self._execute(run_id, state, c, names)
                    if pause:
                        paused = True
                        break  # finalize is always alone in its turn
                    results.append(out)
                if paused:
                    self.store.save_run(run_id, state, messages)
                    return
                messages.append({"role": "user", "content": results})
                self.store.save_run(run_id, state, messages)
                if state.get("waiting_for_authorization"):
                    state["status"] = "needs_information"
                    self.store.add_audit(run_id, "system", "RUN_PAUSED",
                                         "Waiting for the missing authorization. No file was touched.")
                    break
        except ConfigurationError:
            raise
        except Exception as exc:  # never crash the caller; record why the run stopped
            state["status"], state["error"] = "failed", "%s: %s" % (type(exc).__name__, exc)
            self.store.add_audit(run_id, "system", "RUN_FAILED", state["error"])
        self.store.save_run(run_id, state, messages)

    def _end_of_run(self, run_id: str, state: Dict[str, Any], content: List[Dict[str, Any]]) -> None:
        text = " ".join(b["text"] for b in content if b["type"] == "text").strip()
        state["final_message"] = text or None
        if state.get("case_closed"):
            state["status"] = "completed"
            self.store.add_audit(run_id, "system", "RUN_COMPLETED", "Run completed after human approval.")
        elif self.policy.authorization_problem(state["case"]):
            state["status"] = "needs_information"
            self.store.add_audit(run_id, "system", "RUN_PAUSED", "Waiting for the missing authorization.")
        else:
            state["status"] = "stopped"
            self.store.add_audit(run_id, "system", "RUN_STOPPED",
                                 "The model stopped before the case reached the approval gate.")

    def _execute(self, run_id: str, state: Dict[str, Any], call: Dict[str, Any], turn_names: List[str]):
        name, args, tid = call["name"], call.get("input") or {}, call["id"]
        fid = args.get("file_id")
        self.store.add_audit(run_id, "agent", "TOOL_PROPOSED", "%s(%s)" % (name, ", ".join("%s=%r" % kv for kv in args.items()))[:300],
                             file_id=fid)
        verdict = self.policy.check(name, args, state, turn_names)
        if not verdict.allowed:
            self.store.add_audit(run_id, "policy", "POLICY_DENIED", verdict.message, file_id=fid, reason=verdict.code)
            return ({"type": "tool_result", "tool_use_id": tid, "is_error": True,
                     "content": "DENIED [%s]: %s" % (verdict.code, verdict.message)}, False)
        if name == "finalize_case":
            rep = state["report"]
            state["status"] = "awaiting_approval"
            state["pending_approval"] = {
                "tool_use_id": tid, "report_version": rep["version"], "report_path": rep["path"],
                "summary": state["summary"],
                "files": [dict(public_file(k, v), note=v.get("note")) for k, v in state["files"].items()]}
            self.store.add_audit(run_id, "system", "APPROVAL_REQUESTED",
                                 "Report v%d is ready. The run is paused until a human decides." % rep["version"])
            return ({}, True)
        try:
            result = self.tools.run(name, args, state)
            ok = True
        except Exception as exc:
            result, ok = {"error": "%s: %s" % (type(exc).__name__, exc)}, False
        ev = {"validate_file": "FILE_VALIDATED", "score_quality": "FILE_SCORED", "route_file": "FILE_ROUTED",
              "request_information": "INFO_REQUESTED", "update_case_record": "RECORD_UPDATED",
              "generate_report": "REPORT_WRITTEN", "get_case_status": "STATUS_READ", "record_plan": "PLAN_RECORDED"}[name]
        msg = json.dumps(result)[:400]
        if name == "record_plan":
            msg = " | ".join(state["plan"])[:600]
        self.store.add_audit(run_id, "tool", ev if ok else "TOOL_ERROR", msg, file_id=fid)
        return ({"type": "tool_result", "tool_use_id": tid, "content": json.dumps(result), **({} if ok else {"is_error": True})}, False)
