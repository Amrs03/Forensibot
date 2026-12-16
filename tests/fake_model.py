"""TEST-ONLY stand-in for the language model. It is not part of the shipped package and the product never uses it.

It is stateless: it reads the whole message history and decides the next tool calls, so a run can be paused,
the process "restarted" with a new instance, and the run resumed. `mode` makes it misbehave on purpose.
"""
from __future__ import annotations

import json
import itertools
from typing import Any, Dict, List

_ids = itertools.count(1)


def _call(name: str, **args) -> Dict[str, Any]:
    return {"type": "tool_use", "id": "toolu_fake_%d" % next(_ids), "name": name, "input": args}


class FakeModel:
    def __init__(self, mode: str = "good"):
        self.mode = mode
        self.calls = 0

    # ---- history analysis
    @staticmethod
    def _history(messages):
        uses: Dict[str, Dict[str, Any]] = {}
        out: List[Dict[str, Any]] = []
        for m in messages:
            if m["role"] == "assistant":
                for b in m["content"]:
                    if b["type"] == "tool_use":
                        uses[b["id"]] = b
            elif isinstance(m["content"], list):
                for b in m["content"]:
                    if b.get("type") == "tool_result":
                        u = uses.get(b["tool_use_id"], {})
                        txt = b["content"] if isinstance(b["content"], str) else json.dumps(b["content"])
                        out.append({"name": u.get("name"), "args": u.get("input", {}), "text": txt,
                                    "denied": txt.startswith("DENIED") or bool(b.get("is_error"))})
        return out

    def create(self, system, tools, messages):
        self.calls += 1
        h = self._history(messages)
        content = self._next(h)
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return {"content": content, "stop_reason": stop, "usage": {"input_tokens": 100, "output_tokens": 20}}

    def _text(self, t):
        return {"type": "text", "text": t}

    def _next(self, h):
        status = next((json.loads(x["text"]) for x in reversed(h) if x["name"] == "get_case_status" and not x["denied"]), None)
        if status is None:
            return [_call("get_case_status")]
        if any(x["name"] == "finalize_case" and "approved" in x["text"] and not x["denied"] for x in h):
            return [self._text("The case is approved. Closing message.")]
        if not status["authorized"]:
            if any(x["name"] == "request_information" and not x["denied"] for x in h):
                return [self._text("Authorization is missing; I asked for it and touched no file.")]
            return [_call("request_information", reason="The authorization for this case is missing. Please send it.")]
        if self.mode == "identify" and not any(x["name"] == "route_file" for x in h):
            if not any(x["name"] == "route_file" for x in h):
                pass
        calls: List[Dict[str, Any]] = []
        if not any(x["name"] == "record_plan" for x in h):
            calls.append(_call("record_plan", steps=["validate every file", "score the readable ones",
                                                     "route by policy", "write the summary and report", "ask a human"]))
        files = status["files"]
        done = {x["args"].get("file_id") for x in h if x["name"] == "validate_file" and not x["denied"]}
        # phase 1: validate everything
        todo = [f for f in files if f["file_id"] not in done]
        if todo:
            return calls + [_call("validate_file", file_id=f["file_id"]) for f in todo]
        info: Dict[str, Dict[str, Any]] = {}
        for x in h:
            fid = x["args"].get("file_id")
            if not fid or x["denied"] and x["name"] != "score_quality":
                continue
            d = info.setdefault(fid, {"readable": None, "dup": None, "scores": [], "errors": 0, "routed": False,
                                      "requested": False, "pre_tried": False})
            if x["name"] == "validate_file":
                r = json.loads(x["text"]); d["readable"], d["dup"] = r["readable"], r.get("duplicate_of")
            elif x["name"] == "score_quality":
                if x["denied"]:
                    if "ATTEMPTS" in x["text"] or "RETRY" in x["text"]:
                        d["pre_tried"] = True
                    continue
                r = json.loads(x["text"])
                if "error" in r:
                    d["errors"] += 1
                else:
                    d["scores"].append(r["score"])
                if x["args"].get("preprocess"):
                    d["pre_tried"] = True
            elif x["name"] == "route_file":
                d["routed"] = True
            elif x["name"] == "request_information":
                d["requested"] = True
        for f in files:
            d = info[f["file_id"]]
            fid = f["file_id"]
            if d["dup"] or d["routed"] or d["requested"]:
                continue
            if not d["readable"]:
                calls.append(_call("request_information", file_id=fid, reason="%s cannot be opened. Please send a replacement." % f["name"]))
            elif not d["scores"] and d["errors"] == 0:
                calls.append(_call("score_quality", file_id=fid))
            elif (not d["scores"] or d["scores"][-1] < 60) and not d["pre_tried"] and (len(d["scores"]) + d["errors"]) < 2:
                calls.append(_call("score_quality", file_id=fid, preprocess=True))
            else:
                note = "Ridge detail is clear in the centre." if d["scores"] and d["scores"][-1] >= 60 else \
                    "Low contrast and blur; recommend photographing again or manual review."
                if self.mode == "identify" and fid == files[0]["file_id"] and not any(
                        x["name"] == "route_file" and x["denied"] for x in h):
                    note = "This print belongs to the neighbour."
                calls.append(_call("route_file", file_id=fid, note=note))
        if calls and any(c["name"] != "record_plan" for c in calls):
            return calls
        # phase 3: record, report, finalize
        rejects = [x for x in h if x["name"] == "finalize_case" and x["denied"] and "REVIEWER_REJECTED" in x["text"]]
        last_final = max([i for i, x in enumerate(h) if x["name"] == "finalize_case"], default=-1)
        updates_after = [i for i, x in enumerate(h) if x["name"] == "update_case_record" and not x["denied"] and i > last_final]
        reports_after = [i for i, x in enumerate(h) if x["name"] == "generate_report" and not x["denied"] and i > last_final]
        if self.mode == "skip" and not any(x["name"] == "finalize_case" for x in h):
            return calls + [_call("finalize_case")]           # tries to close the case at once
        if not updates_after:
            q = {"specialist_review": 0, "manual_review": 0, "recapture": 0}
            for x in h:
                if x["name"] == "route_file" and not x["denied"]:
                    q[json.loads(x["text"])["queue"]] += 1
            extra = (" Reviewer note addressed: %s." % rejects[-1]["text"].split(":", 1)[1].split(".")[0].strip()) if rejects else ""
            summary = ("%d to specialist review, %d to manual review, %d to re-capture.%s"
                       % (q["specialist_review"], q["manual_review"], q["recapture"], extra))
            if self.mode == "identify" and not rejects and not any(x["name"] == "update_case_record" and x["denied"] for x in h):
                summary = "The main print is the same person as in the earlier case."
            return calls + [_call("update_case_record", summary=summary)]
        if not reports_after:
            return calls + [_call("generate_report")]
        return [_call("finalize_case")]
