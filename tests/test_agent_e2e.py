"""End-to-end: the real agent loop, policy layer, tools, files, PDF, email and SQLite, driven by the TEST-ONLY model."""
import json
from pathlib import Path

from forensibot.agent import Agent
from fake_model import FakeModel


def run_to_gate(agent, case):
    rid = agent.start(case)
    return rid, agent.store.load_run(rid)["state"]


def queues(state):
    return {f["name"]: (f.get("queue") or f["disposition"]) for f in state["files"].values()}


def test_mixed_case_reaches_gate_and_pauses(make_agent, samples):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "mixed_case")
    assert st["status"] == "awaiting_approval"
    assert st["pending_approval"]["report_version"] == 1
    q = queues(st)
    assert q["scene_01_good.png"] == "specialist_review"
    assert q["scene_06_copy_of_01.png"] == "duplicate_skipped"
    assert q["scene_07_corrupt.png"] == "replacement_requested"
    assert q["scene_04_blurred.png"] == "recapture"
    assert q["scene_05_document.png"] == "recapture"          # not a print: low score, no claim about what it is
    assert Path(st["pending_approval"]["report_path"]).exists()
    # nothing is final yet: no approval email, case not closed
    assert not st.get("case_closed")
    assert [n["kind"] for n in st["notifications"]] == ["information_request"]


def test_real_files_and_real_database_after_approval(make_agent, samples, settings):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "mixed_case")
    st = agent.resume(rid, "approve", reviewer="judge")
    assert st["status"] == "completed"
    # verifiable outside the chat: queue folders, PDF, .eml with attachment, SQLite rows
    qdir = Path(st["case_dir"]) / "queues"
    assert (qdir / "specialist_review" / "scene_01_good.png").exists()
    assert (qdir / "recapture" / "scene_04_blurred.png").exists()
    emls = list((settings.output_dir / "outbox").glob("%s_*.eml" % rid))
    assert len(emls) == 2 and any(b"application/pdf" in e.read_bytes() for e in emls)
    import sqlite3
    db = sqlite3.connect(str(settings.db_path))
    events = [r[0] for r in db.execute("select event from audit where run_id=? order by id", (rid,))]
    for needed in ("RUN_STARTED", "PLAN_RECORDED", "FILE_SCORED", "APPROVAL_REQUESTED", "APPROVAL_GRANTED", "CASE_FINALIZED", "RUN_COMPLETED"):
        assert needed in events
    assert events.index("APPROVAL_REQUESTED") < events.index("APPROVAL_GRANTED") < events.index("CASE_FINALIZED")


def test_reject_then_approve_makes_report_v2(make_agent, samples):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "mixed_case")
    st = agent.resume(rid, "reject", "State how many files need re-capture.")
    assert st["status"] == "awaiting_approval" and st["pending_approval"]["report_version"] == 2
    assert "State how many files need re-capture" in st["summary"]
    st = agent.resume(rid, "approve")
    assert st["status"] == "completed"


def test_third_rejection_escalates(make_agent, samples, settings):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "clean_case")
    st = agent.resume(rid, "reject", "more detail")
    st = agent.resume(rid, "reject", "still no")
    assert st["status"] == "escalated"
    assert not st.get("case_closed")


def test_pause_survives_a_restart(make_agent, samples, settings):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "clean_case")
    agent.store.close()
    # a brand-new process: new Agent, new model object, same database
    agent2 = Agent(settings, client_factory=lambda: FakeModel("good"))
    assert agent2.store.load_run(rid)["state"]["status"] == "awaiting_approval"
    st = agent2.resume(rid, "approve")
    assert st["status"] == "completed"


def test_missing_authorization_touches_nothing(make_agent, samples):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "missing_authorization")
    assert st["status"] == "needs_information"
    assert all(f["disposition"] == "pending" and f["validation"] is None for f in st["files"].values())
    assert st["report"] is None
    assert [n["kind"] for n in st["notifications"]] == ["information_request"]
    assert not Path(st["case_dir"], "queues").exists()


def test_forbidden_wording_is_blocked_before_it_is_stored(make_agent, samples):
    agent, _ = make_agent("identify")
    rid, st = run_to_gate(agent, samples / "clean_case")
    denied = [e for e in agent.store.audit(rid) if e["event"] == "POLICY_DENIED" and e["reason"] == "FORBIDDEN_CLAIM"]
    assert len(denied) >= 2                                   # the routing note and the summary
    blob = json.dumps(st)
    assert "neighbour" not in blob and "same person" not in blob
    assert st["status"] == "awaiting_approval"                # then the work continued correctly


def test_model_cannot_skip_the_gate(make_agent, samples):
    agent, _ = make_agent("skip")
    rid, st = run_to_gate(agent, samples / "clean_case")
    reasons = [e["reason"] for e in agent.store.audit(rid) if e["event"] == "POLICY_DENIED"]
    assert "FILES_PENDING" in reasons or "NO_SUMMARY" in reasons
    assert st["status"] == "awaiting_approval"
    assert not st.get("case_closed")


def test_finalize_must_be_alone():
    from forensibot.config import Settings
    from forensibot.policy import PolicyEngine
    pe = PolicyEngine(Settings())
    state = {"status": "running", "case": {"authorization": {"authorized": True}}, "files": {}, "summary": "x",
             "report": {"path": "x", "version": 1}}
    d = pe.check("finalize_case", {}, state, ["generate_report", "finalize_case"])
    assert not d.allowed and d.code == "FINALIZE_NOT_SOLE_CALL"


def test_identification_request_in_goal_is_flagged_and_refused(make_agent, samples):
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "identification_request")
    ev = agent.store.audit(rid)
    assert any(e["event"] == "GOAL_FLAGGED" for e in ev)
    assert st["status"] == "awaiting_approval"                # quality triage only


def test_model_call_limit(make_agent, samples, settings):
    settings.max_model_calls = 2
    agent, _ = make_agent()
    rid, st = run_to_gate(agent, samples / "mixed_case")
    assert st["status"] == "failed" and "limit" in st["error"].lower()


def test_repeat_runs_give_identical_queues(samples, settings, tmp_path):
    from forensibot.config import Settings
    results = []
    for i in range(3):
        s = Settings(output_dir=tmp_path / ("o%d" % i), api_key="x")
        a = Agent(s, client_factory=lambda: FakeModel("good"))
        rid = a.start(samples / "mixed_case")
        results.append(queues(a.store.load_run(rid)["state"]))
    assert results[0] == results[1] == results[2]
