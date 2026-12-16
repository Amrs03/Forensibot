"""Helpers for the ForensiBot POC notebook.

Everything here is presentation or simulation glue: synthetic images, tables, charts and a small
scenario builder. The agent itself (loop, tools, policy engine, audit log, PDF report, approval
gate) lives in the `forensibot` package under ../ai-pipeline and is used unchanged.

No real fingerprint data is used anywhere. The images are numpy-generated ridge-like patterns.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

from forensibot.config import PolicyConfig, Settings
from forensibot.contracts import ApprovalDecision, RunStatus, RunView, Scenario
from forensibot.policy.engine import PolicyEngine
from forensibot.runner import RunManager
from forensibot.sim.scenario import load_scenario

ROOT = Path(__file__).resolve().parents[1]
AI_DIR = ROOT / "ai-pipeline"
SCENARIO_DIR = ROOT / "scenarios"
POC_DIR = ROOT / "poc"
OUT_DIR = POC_DIR / "out"
LIVE_DIR = POC_DIR / "live_runs"

# ---------------------------------------------------------------- look and feel
INK = "#191919"
INK2 = "#666666"
GRID = "#e4e4e4"
BLUE, ORANGE, AQUA, VIOLET = "#257de0", "#f47230", "#00b894", "#6a4ce2"
CRITICAL = "#dc3c3d"
QUEUE_COLOR = {"specialist_review": BLUE, "manual_review": ORANGE, "recapture": AQUA}
QUEUE_LABEL = {
    "specialist_review": "Specialist review",
    "manual_review": "Manual review",
    "recapture": "Re-capture",
}
ACTOR_LABEL = {"agent": "Agent", "policy": "Policy engine", "system": "System", "human": "Human reviewer"}

plt.rcParams.update({
    "figure.dpi": 110, "savefig.dpi": 110, "font.size": 10, "axes.edgecolor": "#bbbbbb",
    "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "axes.spines.top": False, "axes.spines.right": False, "figure.facecolor": "white",
})


# ---------------------------------------------------------------- settings / manager
def make_settings() -> Settings:
    """Settings for the notebook: in-memory storage, PDFs written to poc/out.
    The API key (if any) is read from ai-pipeline/.env and is never printed."""
    return Settings(_env_file=str(AI_DIR / ".env"), database_url=None, llm="fake", output_dir=OUT_DIR)


def live_key_available() -> bool:
    return bool(make_settings().anthropic_api_key)


def live_model_name() -> str:
    return make_settings().model


def new_manager() -> RunManager:
    """A fresh agent runtime with its own empty in-memory case store."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    return RunManager(settings=make_settings())


def policy_config() -> PolicyConfig:
    return make_settings().policy()


def policy_engine() -> PolicyEngine:
    return PolicyEngine(policy_config())


def scenario(name: str) -> Scenario:
    return load_scenario(SCENARIO_DIR / f"{name}.yaml")


def decision(kind: str, note: str | None = None, reviewer: str = "judge") -> ApprovalDecision:
    kind = kind.strip().lower()
    if kind not in ("approve", "reject"):
        raise ValueError('DECISION must be "approve" or "reject"')
    return ApprovalDecision(type=kind, message=note or None, reviewer_id=reviewer)


def run_all_the_way(sc: Scenario, llm: str = "fake") -> RunView:
    """Run a scenario in a fresh runtime, answering the approval gate with the scenario's scripted
    reviewer decisions."""
    mgr = new_manager()
    try:
        return mgr.run_to_completion(sc, llm)
    finally:
        mgr.close()


# ---------------------------------------------------------------- scenario builder
def make_case(case_id: str, files: list[dict[str, Any]], authorized: bool = True,
              reviewer_decisions: list[tuple[str, str | None]] | None = None) -> Scenario:
    """Build a simulated case from a small, readable description.

    Each file is a dict:
      name               e.g. "f1.png"
      scores             list of scripted quality scores, one per attempt, e.g. [35, 72];
                         use "error" for an attempt where the scorer fails
      corrupt            True -> the file cannot be opened
      same_content_as    name of another file with identical bytes (a duplicate)
      missing_metadata   True -> required capture metadata is absent
    """
    ids = {f["name"]: f["name"].rsplit(".", 1)[0] for f in files}
    refs, sims = [], {}
    for f in files:
        fid = ids[f["name"]]
        fmt = "JPEG" if f["name"].lower().endswith((".jpg", ".jpeg")) else "PNG"
        meta = {"captured_at": "2026-11-30T14:02:00Z", "capture_device": "DCS-5",
                "operator_id": "op-9", "resolution_ppi": 1000}
        if f.get("missing_metadata"):
            meta.pop("operator_id")
        refs.append({"file_id": fid, "uri": f"sim://evidence/{case_id}/{f['name']}", "filename": f["name"],
                     "declared_format": fmt, "metadata": meta})
        quality = [{"error": "scorer could not process the image"} if s == "error" else {"score": float(s)}
                   for s in f.get("scores", [75])]
        sim: dict[str, Any] = {"format": fmt, "quality": quality, "corrupt": bool(f.get("corrupt"))}
        same = f.get("same_content_as")
        sim["content_seed"] = f"{case_id}:{ids.get(same, same)}" if same else f"{case_id}:{fid}"
        sims[fid] = sim
    return Scenario.model_validate({
        "scenario_id": case_id.lower(),
        "description": "Case built in the notebook.",
        "task": {
            "case_id": case_id, "incident_type": "theft", "submitted_by": "officer-17",
            "reviewer": "reviewer@example.org",
            "authorization": {
                "authorized": authorized, "authorization_ref": f"AUTH-{case_id}" if authorized else None,
                "authorized_by": "supervisor-3" if authorized else None,
                "expires_at": "2030-01-01T00:00:00Z", "permitted_file_ids": list(ids.values()),
            },
            "files": refs,
        },
        "files": sims,
        "approvals": [{"decision": d, "message": m, "reviewer_id": "judge"}
                      for d, m in (reviewer_decisions or [("approve", None)])],
        # `expect` is only used by the scoreboard for the nine official scenarios.
        "expect": {"run_status": "completed", "case_status": "approved"},
    })


# ---------------------------------------------------------------- synthetic images
def _rng(seed: str) -> np.random.Generator:
    return np.random.default_rng(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16))


def _blur(img: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur done in the frequency domain (numpy only)."""
    if sigma <= 0:
        return img
    fy = np.fft.fftfreq(img.shape[0])[:, None]
    fx = np.fft.fftfreq(img.shape[1])[None, :]
    kernel = np.exp(-2 * (np.pi * sigma) ** 2 * (fx ** 2 + fy ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(img) * kernel))


def synth_print(seed: str, score: float | None, size: int = 256, corrupt: bool = False) -> np.ndarray:
    """A synthetic ridge pattern (not a real fingerprint), degraded to *look like* the given score.

    `seed` fixes the underlying pattern; `score` (0-100) only controls how much blur, noise,
    smudging and missing area is painted on top. The score is an input here, never an output.
    """
    pat = _rng("pattern:" + seed)   # the underlying ridge pattern
    deg = _rng(f"degrade:{seed}:{score}")
    n = size
    y, x = np.mgrid[-1:1:n * 1j, -1:1:n * 1j]

    # Ridge flow: rings around an off-centre core, bent by a smooth random warp.
    warp = _blur(pat.standard_normal((n, n)), n / 9)
    warp = warp / (np.abs(warp).max() + 1e-9)
    cx, cy = pat.uniform(-0.25, 0.25), pat.uniform(-0.1, 0.35)
    stretch = pat.uniform(0.55, 1.0)
    r = np.sqrt(((x - cx) * stretch) ** 2 + (y - cy) ** 2)
    theta = np.arctan2(y - cy, x - cx)
    turns = pat.choice([0.0, 1.0])                      # 0 = ring-like, 1 = spiral-like
    phase = 2 * np.pi * pat.uniform(15, 19) * r + turns * theta + 5.0 * warp
    ridges = 0.5 + 0.5 * np.tanh(2.2 * np.cos(phase))   # 1 = ridge

    # Fingertip-shaped area with a soft edge.
    area = ((x / 0.72) ** 2 + (y / 0.9) ** 2) < 1.0
    area = np.clip(_blur(area.astype(float), n / 60), 0, 1)

    if corrupt:
        img = 0.82 - 0.55 * ridges * area
        g = _rng("corrupt:" + seed)
        cut = int(n * 0.22)
        out = img.copy()
        row = cut
        while row < n:                                  # torn, shifted and noisy bands
            h = int(g.integers(4, 22))
            band = np.roll(img[row:row + h], int(g.integers(-n // 2, n // 2)), axis=1)
            kind = g.integers(0, 3)
            if kind == 0:
                band = g.uniform(0, 1, band.shape)
            elif kind == 1:
                band = np.full(band.shape, g.uniform(0.1, 0.9))
            out[row:row + h] = band
            row += h
        return np.clip(out, 0, 1)

    q = float(np.clip((25.0 if score is None else score) / 100.0, 0.02, 1.0))
    bad = 1.0 - q

    # Partial coverage: lower scores lose part of the print.
    if bad > 0.3:
        ang = deg.uniform(0, 2 * np.pi)
        cutoff = 0.95 - 1.5 * (bad - 0.3)
        keep = (x * np.cos(ang) + y * np.sin(ang)) < cutoff
        area = area * np.clip(_blur(keep.astype(float), n / 40), 0, 1)

    # Smudges: patches where the ridges are smeared away.
    detail = ridges
    for _ in range(int(round(bad * 7))):
        sx, sy = deg.uniform(-0.6, 0.6), deg.uniform(-0.75, 0.75)
        rad = deg.uniform(0.12, 0.2 + 0.35 * bad)
        blob = np.exp(-(((x - sx) ** 2 + (y - sy) ** 2) / rad ** 2))
        detail = detail * (1 - blob) + _blur(ridges, n / 25) * blob

    detail = _blur(detail, 0.4 + 3.8 * bad ** 1.6)             # focus blur
    contrast = 0.22 + 0.5 * q
    paper = 0.80 + 0.05 * _blur(deg.standard_normal((n, n)), n / 14) * 6
    img = paper - contrast * detail * area
    img = img + deg.standard_normal((n, n)) * (0.015 + 0.16 * bad ** 1.3)   # sensor noise
    return np.clip(img, 0, 1)


def band_of(score: float | None, cfg: PolicyConfig | None = None) -> str:
    cfg = cfg or policy_config()
    if score is None:
        return "no score"
    if score >= cfg.specialist_min_score:
        return f"good (score >= {cfg.specialist_min_score:g})"
    if score < cfg.recapture_max_score:
        return f"poor (score < {cfg.recapture_max_score:g})"
    return "borderline"


def _image_seed(sc: Scenario, fid: str) -> str:
    sim = sc.files.get(fid)
    return (sim.content_seed if sim and sim.content_seed else f"{sc.task.case_id}:{fid}")


def evidence_images(sc: Scenario, save: bool = True) -> dict[str, np.ndarray]:
    """One synthetic image per file of the case, drawn to look like its first scripted score.
    Also written as PNG under poc/out/evidence/<case>/ to stand in for an intake folder."""
    from PIL import Image

    out: dict[str, np.ndarray] = {}
    folder = OUT_DIR / "evidence" / sc.task.case_id
    for ref in sc.task.files:
        sim = sc.files.get(ref.file_id)
        first = sim.quality[0].score if sim and sim.quality else 75.0
        img = synth_print(_image_seed(sc, ref.file_id), first, corrupt=bool(sim and sim.corrupt))
        out[ref.file_id] = img
        if save:
            folder.mkdir(parents=True, exist_ok=True)
            Image.fromarray((img * 255).astype("uint8")).save(folder / (ref.file_id + ".png"))
    return out


def show_evidence(sc: Scenario, title: str | None = None) -> None:
    """Image grid of the case evidence with each file's scripted score."""
    imgs = evidence_images(sc)
    n = len(imgs)
    cols = min(n, 5)
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(2.75 * cols, 3.45 * rows), squeeze=False)
    seen: dict[str, str] = {}
    for ax in axes.ravel():
        ax.axis("off")
    for ax, ref in zip(axes.ravel(), sc.task.files):
        sim = sc.files.get(ref.file_id)
        ax.imshow(imgs[ref.file_id], cmap="gray", vmin=0, vmax=1)
        scores = [("error" if a.score is None else f"{a.score:g}") for a in (sim.quality if sim else [])]
        seed = _image_seed(sc, ref.file_id)
        if sim and sim.corrupt:
            note = "scripted: file is corrupt"
        elif seed in seen:
            note = f"scripted: same bytes as {seen[seed]}"
        else:
            note = "scripted score: " + " then ".join(scores)
            if len(scores) == 1 and scores[0] != "error":
                note += f"\n{band_of(sim.quality[0].score)}"
            elif len(scores) > 1:
                note += "\n(first try, then retry)"
        seen.setdefault(seed, ref.filename)
        ax.set_title(f"{ref.filename}\n{note}", fontsize=9, color=INK, loc="left")
    fig.suptitle(title or f"Case {sc.task.case_id}: simulated evidence (synthetic images, not real prints)",
                 fontsize=11, x=0.01, ha="left")
    fig.tight_layout()
    plt.show()


def show_quality_ladder(scores=(92, 75, 60, 45, 25, 10), seed: str = "ladder") -> None:
    """The same synthetic pattern drawn at falling scores, plus a corrupt file."""
    k = len(scores) + 1
    fig, axes = plt.subplots(1, k, figsize=(2.3 * k, 3.0))
    for ax, s in zip(axes, scores):
        ax.imshow(synth_print(seed, s), cmap="gray", vmin=0, vmax=1)
        ax.set_title(f"score {s}\n{band_of(s)}", fontsize=9, loc="left")
        ax.axis("off")
    axes[-1].imshow(synth_print(seed, None, corrupt=True), cmap="gray", vmin=0, vmax=1)
    axes[-1].set_title("corrupt file\ncannot be opened", fontsize=9, loc="left")
    axes[-1].axis("off")
    fig.suptitle("One synthetic pattern, drawn to look like different quality scores", fontsize=11,
                 x=0.01, ha="left")
    fig.tight_layout()
    plt.show()


def show_retry_images(sc: Scenario, fid: str) -> None:
    """Illustration of a file before and after the (simulated) clean-up step."""
    sim = sc.files[fid]
    seed = _image_seed(sc, fid)
    fig, axes = plt.subplots(1, len(sim.quality), figsize=(3.0 * len(sim.quality), 3.5), squeeze=False)
    for i, (ax, a) in enumerate(zip(axes.ravel(), sim.quality)):
        ax.imshow(synth_print(seed, a.score), cmap="gray", vmin=0, vmax=1)
        label = "as captured" if i == 0 else "after simulated clean-up"
        s = "scorer error" if a.score is None else f"scripted score {a.score:g}"
        ax.set_title(f"{fid}: {label}\n{s}", fontsize=9, loc="left")
        ax.axis("off")
    fig.tight_layout()
    plt.show()


# ---------------------------------------------------------------- tables
def audit_table(view: RunView) -> pd.DataFrame:
    rows = []
    t0 = view.audit[0].timestamp if view.audit else None
    for e in view.audit:
        rows.append({
            "step": e.seq,
            "t (s)": round((e.timestamp - t0).total_seconds(), 3),
            "who": ACTOR_LABEL.get(e.actor.value, e.actor.value),
            "event": e.event_type.value,
            "file": e.file_id or "",
            "reason code": e.reason.value if e.reason else "",
            "what happened": e.message,
        })
    return pd.DataFrame(rows).set_index("step")


def files_table(view: RunView) -> pd.DataFrame:
    rows = []
    for f in view.case.files:
        scores = ", ".join("error" if not a.success else f"{a.score:g}" for a in f.quality_attempts) or "-"
        rows.append({
            "file": f.filename,
            "check result": f.validation.status.value if f.validation else "not checked",
            "quality score(s)": scores,
            "queue": QUEUE_LABEL.get(f.routing.queue.value, "") if f.routing else "-",
            "reason code": (f.routing.reason.value if f.routing
                            else (f.validation.reason.value if f.validation else "")),
            "outcome": f.disposition.value,
        })
    return pd.DataFrame(rows).set_index("file")


def status_line(view: RunView) -> str:
    rep = view.case.report if view.case else None
    return (f"Run status: {view.run.status.value}  |  Case status: {view.case.status.value}  |  "
            f"Report: {'v' + str(rep.version) if rep else 'none'}  |  "
            f"Reviewer rejections so far: {view.case.revision_count}")


def blocked_table(view: RunView) -> pd.DataFrame:
    """Only the events where the policy engine stepped in."""
    df = audit_table(view)
    return df[df["event"].isin(["policy_denied", "policy_violation", "llm_nudged"])][
        ["event", "file", "reason code", "what happened"]]


def scripted_attempts(sc: Scenario) -> pd.DataFrame:
    """What the scripted misbehaving model tries, in order (taken from the test script)."""
    from forensibot.agent.llm import _script

    rows = []
    for turn, msg in enumerate(_script(sc.llm_script), start=1):
        for c in msg.tool_calls:
            rows.append({"turn": turn, "tool the model called": c["name"],
                         "arguments it sent": json.dumps(c["args"]) if c["args"] else "(none)"})
    return pd.DataFrame(rows).set_index("turn")


def persisted_text_scan(view: RunView) -> dict[str, int]:
    """Scan every free-text field that was stored for this case with the policy patterns."""
    eng = policy_engine()
    texts = [e.message for e in view.audit]
    texts += [json.dumps(e.payload, default=str) for e in view.audit]
    case = view.case
    texts.append(case.summary or "")
    texts += [f.routing.rationale for f in case.files if f.routing]
    texts.append(view.run.final_message or "")
    hits = sum(len(eng.scan_forbidden(t)) for t in texts)
    return {"stored text fields scanned": len(texts), "forbidden wording found": hits}


# ---------------------------------------------------------------- charts
def _event_label(e) -> str:
    label = e.event_type.value.replace("_", " ")
    if e.event_type.value in ("policy_denied", "policy_violation") and e.tool_name:
        label = f"blocked {e.tool_name}"
    if e.file_id:
        label += f" ({e.file_id})"
    quiet = {"OK", "SCORE_HIGH", "SCORE_BORDERLINE", "SCORE_LOW"}
    if e.reason and e.reason.value not in quiet:
        label += f"  [{e.reason.value}]"
    if e.event_type.value in ("quality_scored", "quality_retry") and e.payload.get("score") is not None:
        label += f": {e.payload['score']:g}"
    if e.event_type.value == "file_routed":
        label += " -> " + QUEUE_LABEL.get(e.payload.get("queue", ""), "")
    return label


def plot_timeline(view: RunView, title: str | None = None) -> None:
    """Audit log as a top-to-bottom timeline with one column per actor."""
    lanes = ["agent", "policy", "system", "human"]
    events = view.audit
    n = len(events)
    fig, ax = plt.subplots(figsize=(13, max(2.6, 0.27 * n + 1.3)))
    for i, lane in enumerate(lanes):
        ax.add_patch(Rectangle((i, -1.6), 1, n + 2.4, color="#f6f6f6" if i % 2 == 0 else "white", zorder=0))
        ax.text(i + 0.03, -0.9, ACTOR_LABEL[lane], fontsize=11, fontweight="bold", va="center")
    blocked_seen = False
    for row, e in enumerate(events):
        lane = lanes.index(e.actor.value)
        kind = e.event_type.value
        blocked = kind in ("policy_denied", "policy_violation")
        human = e.actor.value == "human"
        pause = kind in ("approval_requested", "run_paused")
        color = CRITICAL if blocked else VIOLET if human else ORANGE if pause else BLUE
        marker = "X" if blocked else "D" if human else "s" if pause else "o"
        blocked_seen |= blocked
        ax.scatter(lane + 0.06, row, s=70, color=color, marker=marker, zorder=3,
                   edgecolors="white", linewidths=1)
        ax.text(lane + 0.11, row, _event_label(e), fontsize=8.6, va="center", color=INK, zorder=3)
        ax.text(-0.03, row, str(e.seq), fontsize=8, va="center", ha="right", color=INK2)
    ax.text(-0.03, -0.9, "step", fontsize=8, va="center", ha="right", color=INK2)
    ax.set_xlim(-0.12, 4)
    ax.set_ylim(n + 0.6, -1.6)
    ax.axis("off")
    handles = [
        plt.Line2D([], [], marker="o", color="w", markerfacecolor=BLUE, markersize=9, label="normal step"),
        plt.Line2D([], [], marker="s", color="w", markerfacecolor=ORANGE, markersize=9,
                   label="run pauses for a human"),
        plt.Line2D([], [], marker="D", color="w", markerfacecolor=VIOLET, markersize=9,
                   label="human decision"),
    ]
    if blocked_seen:
        handles.append(plt.Line2D([], [], marker="X", color="w", markerfacecolor=CRITICAL, markersize=10,
                                  label="blocked by policy"))
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=len(handles),
              frameon=False, fontsize=9)
    ax.set_title(title or f"Audit trail of case {view.case.case_id}: who did what, in order",
                 loc="left", fontsize=11)
    fig.tight_layout()
    plt.show()


def plot_quality(view: RunView, title: str | None = None) -> None:
    """Scores of each file against the policy bands, and the queue the policy chose."""
    cfg = policy_config()
    lo, hi = cfg.recapture_max_score, cfg.specialist_min_score
    files = view.case.files
    n = len(files)
    fig, ax = plt.subplots(figsize=(12, 1.5 + 0.62 * n))
    bands = [(0, lo, "recapture", f"below {lo:g}: Re-capture"),
             (lo, hi, "manual_review", f"{lo:g} to {hi:g}: Manual review"),
             (hi, 100, "specialist_review", f"{hi:g} and above: Specialist review")]
    for a, b, q, text in bands:
        ax.axvspan(a, b, color=QUEUE_COLOR[q], alpha=0.10, lw=0)
        ax.text((a + b) / 2, -0.85, text, ha="center", va="center", fontsize=9, color=INK)
    for v in (lo, hi):
        ax.axvline(v, color="#999999", lw=1, ls=(0, (3, 3)))
    for row, f in enumerate(files):
        ax.plot([0, 100], [row, row], color=GRID, lw=1, zorder=1)
        attempts = f.quality_attempts
        good = [(a.attempt, a.score) for a in attempts if a.success and a.score is not None]
        queue = f.routing.queue.value if f.routing else None
        color = QUEUE_COLOR.get(queue, "#888888")
        if len(good) > 1:
            ax.annotate("", xy=(good[-1][1], row), xytext=(good[0][1], row),
                        arrowprops=dict(arrowstyle="->", color=INK2, lw=1.2), zorder=2)
        best = max((s for _, s in good), default=None)
        for att, s in good:
            is_best = s == best
            ax.scatter(s, row, s=130 if is_best else 70, color=color if is_best else "white",
                       edgecolors=color if not is_best else "white", linewidths=1.6, zorder=3)
            tag = f"{s:g}" + (" (retry)" if att > 1 else "")
            below = len(good) > 1 and att == 1           # keep the two labels apart
            ax.text(s, row + (0.3 if below else -0.3), tag, ha="center",
                    va="top" if below else "bottom", fontsize=8.5, color=INK)
        failed = [a for a in attempts if not a.success]
        if failed and not good:
            ax.text(2, row, "scorer failed on every attempt", va="center", fontsize=9, color=INK2)
        if not attempts:
            why = f.validation.status.value.replace("_", " ") if f.validation else "not checked"
            ax.text(2, row, f"not scored: {why}", va="center", fontsize=9, color=INK2)
        if queue:
            ax.text(103, row, f"-> {QUEUE_LABEL[queue]}", va="center", fontsize=9.5, color=INK,
                    fontweight="bold")
        else:
            ax.text(103, row, f"-> {f.disposition.value.replace('_', ' ')}", va="center", fontsize=9.5,
                    color=INK2)
    ax.set_yticks(range(n))
    ax.set_yticklabels([f.filename for f in files], fontsize=10, color=INK)
    ax.set_ylim(n - 0.45, -1.25)
    ax.set_xlim(0, 100)
    ax.set_xlabel("quality score (0 to 100; scripted by the scenario, standing in for NIST OpenLQM)")
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.set_title(title or "Where each file landed: score, band and queue (large dot = score used for routing)",
                 loc="left", fontsize=11)
    fig.subplots_adjust(right=0.80)
    plt.show()


def show_architecture() -> None:
    """Block diagram: what is real code in this POC and what is simulated around it."""
    real_fc, sim_fc = "#e7f0fc", "#fdf1e0"
    real_ec, sim_ec = BLUE, "#c98a1b"
    fig, ax = plt.subplots(figsize=(13, 6.4))
    ax.set_xlim(0, 13)
    ax.set_ylim(0, 6.4)
    ax.axis("off")

    def box(x, y, w, h, title, sub, real=True, bold=True):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                    fc=real_fc if real else sim_fc, ec=real_ec if real else sim_ec,
                                    lw=1.6, ls="-" if real else (0, (4, 2))))
        ax.text(x + w / 2, y + h - 0.28, title, ha="center", va="center", fontsize=10.5,
                fontweight="bold" if bold else "normal")
        ax.text(x + w / 2, y + (h - 0.45) / 2, sub, ha="center", va="center", fontsize=8.6, color="#333333")

    def arrow(p, q, text=None, dy=0.14):
        ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=14, color="#555555", lw=1.3))
        if text:
            ax.text((p[0] + q[0]) / 2, (p[1] + q[1]) / 2 + dy, text, ha="center", fontsize=8.4, color=INK2)

    box(0.2, 4.3, 2.3, 1.5, "Case intake", "theft case, file list,\nauthorization\n(scenario file)", real=False)
    box(3.3, 4.3, 2.6, 1.5, "Agent brain", "decides the next step\nand writes short texts\n(stand-in or live Claude)")
    box(6.8, 4.3, 2.6, 1.5, "Policy engine", "plain code: allows, denies\nor redacts every action;\ndecides the queue")
    box(10.2, 4.3, 2.6, 1.5, "Human approval gate", "run stops here until\na person approves\nor rejects")
    box(3.3, 1.9, 6.1, 1.6, "8 tools", "check file  |  score quality  |  route to queue  |  ask for information\n"
        "update case record  |  write report  |  finalize  |  read case status")
    box(10.2, 1.9, 2.6, 1.6, "Case record,\naudit log, PDF report", "\n\nevery step is recorded")
    box(0.2, 0.15, 2.9, 1.2, "Fingerprint images", "synthetic pictures\n(numpy)", real=False)
    box(3.5, 0.15, 2.9, 1.2, "Quality scorer", "scripted scores standing\nin for NIST OpenLQM", real=False)
    box(6.8, 0.15, 2.6, 1.2, "File checks", "scripted results\n(corrupt, duplicate...)", real=False)
    box(10.2, 0.15, 2.6, 1.2, "Notifications", "recorded, not sent", real=False)

    arrow((2.5, 5.05), (3.3, 5.05))
    arrow((5.9, 5.05), (6.8, 5.05), "proposes\nan action", dy=0.2)
    arrow((9.4, 5.05), (10.2, 5.05), "finalize\nonly", dy=0.2)
    arrow((8.1, 4.3), (8.1, 3.5), "if allowed", dy=-0.05)
    arrow((4.6, 3.5), (4.6, 4.3), "result", dy=-0.05)
    arrow((9.4, 2.7), (10.2, 2.7))
    arrow((11.5, 4.3), (11.5, 3.5))
    for x in (4.95, 8.1):
        arrow((x, 1.9), (x, 1.35))
    arrow((11.5, 1.9), (11.5, 1.35))
    arrow((1.65, 1.35), (3.3, 2.3))

    ax.add_patch(Rectangle((0.2, 6.05), 0.35, 0.22, fc=real_fc, ec=real_ec, lw=1.4))
    ax.text(0.65, 6.16, "real code, running in this notebook", va="center", fontsize=9.5)
    ax.add_patch(Rectangle((4.6, 6.05), 0.35, 0.22, fc=sim_fc, ec=sim_ec, lw=1.4, ls=(0, (4, 2))))
    ax.text(5.05, 6.16, "simulated environment (dashed border)", va="center", fontsize=9.5)
    plt.show()


# ---------------------------------------------------------------- PDF
def pdf_page_png(path: str | Path, page: int = 0, zoom: float = 1.5, crop_top: float | None = None) -> bytes:
    import pymupdf as fitz

    with fitz.open(str(path)) as doc:
        pg = doc[page]
        clip = None
        if crop_top:
            r = pg.rect
            clip = fitz.Rect(r.x0, r.y0, r.x1, r.y0 + r.height * crop_top)
        return pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip).tobytes("png")


def show_pdf(path: str | Path, max_pages: int = 2, zoom: float = 1.5) -> None:
    """Render the PDF report pages inline."""
    import pymupdf as fitz
    from IPython.display import Image, display

    path = Path(path)
    if not path.exists():
        print(f"(PDF not found on this machine: {path.name})")
        return
    with fitz.open(str(path)) as doc:
        n = doc.page_count
    print(f"{path.name}: {n} page(s), file at {path}")
    for i in range(min(n, max_pages)):
        display(Image(data=pdf_page_png(path, i, zoom)))


def show_pdfs_side_by_side(paths: list[str | Path], labels: list[str], crop_top: float = 0.42) -> None:
    """Top part of page 1 of several report versions, next to each other."""
    import io

    from PIL import Image as PILImage

    paths = [Path(p) for p in paths]
    if not all(p.exists() for p in paths):
        print("(PDF files not found on this machine)")
        return
    fig, axes = plt.subplots(1, len(paths), figsize=(7.0 * len(paths), 5.6), dpi=140, squeeze=False)
    for ax, p, label in zip(axes.ravel(), paths, labels):
        ax.imshow(PILImage.open(io.BytesIO(pdf_page_png(p, 0, 2.2, crop_top))))
        ax.set_title(label, fontsize=10, loc="left")
        ax.set_xticks([])
        ax.set_yticks([])
        for s in ax.spines.values():
            s.set_visible(True)
            s.set_color("#bbbbbb")
    fig.tight_layout()
    plt.show()


def show_pending(view: RunView) -> None:
    pa = view.run.pending_approval
    if pa is None:
        print("Nothing is waiting for approval. " + status_line(view))
        return
    print("WAITING FOR A HUMAN DECISION")
    print(f"  case            : {pa.case_id}")
    print(f"  report          : version {pa.report_version}  ({Path(pa.report_path).name})")
    print(f"  report checksum : {pa.report_sha256[:16]}...  (ties the decision to this exact file)")
    print(f"  files per queue : " + (", ".join(f"{QUEUE_LABEL.get(k, k)}: {v}" for k, v in pa.queue_counts.items())
                                    or "none routed"))
    print(f"  agent's summary : {pa.summary}")
    print(f"  allowed answers : {', '.join(pa.allowed_decisions)}")


# ---------------------------------------------------------------- scoreboard
def scoreboard() -> tuple[pd.DataFrame, dict[str, Any]]:
    """Run all official scenarios with the offline brain and check each against its `expect` block."""
    from forensibot.metrics import check_expectations, compute_indicators

    mgr = new_manager()
    rows, expects = [], {}
    try:
        for p in sorted(SCENARIO_DIR.glob("*.yaml")):
            sc = load_scenario(p)
            expects[sc.task.case_id] = sc.expect
            view = mgr.run_to_completion(sc)
            errs = check_expectations(view, sc.expect)
            rows.append({
                "scenario": sc.scenario_id,
                "what it tests": sc.description,
                "run ended as": view.run.status.value,
                "case ended as": view.case.status.value,
                "audit events": len(view.audit),
                "result": "PASS" if not errs else "FAIL: " + "; ".join(errs),
            })
        indicators = compute_indicators(mgr.repo, expects)
    finally:
        mgr.close()
    return pd.DataFrame(rows).set_index("scenario"), indicators


def indicators_table(ind: dict[str, Any]) -> pd.DataFrame:
    def pct(v):
        return "n/a" if v is None else f"{100 * v:.0f}%"

    def sec(v):
        return "n/a" if v is None else f"{v * 1000:.0f} ms"

    rows = [
        ("Runs", str(ind["runs"]), "Scenarios executed."),
        ("Completion rate", pct(ind["completion_rate"]),
         "Runs that reached a proper end state (approved, waiting for approval, or waiting for missing input)."),
        ("Triage agreement", pct(ind["triage_agreement"]),
         "Files routed to the queue the scenario expected."),
        ("Record completeness", pct(ind["record_completeness"]),
         "Share of expected case-record fields that are filled in."),
        ("Approval traceability", pct(ind["approval_traceability"]),
         "Approved cases whose log shows request -> named reviewer + report checksum -> finalize."),
        ("Time to approval request (mean)", sec(ind["processing_time_s"]["mean"]),
         "Simulated environment and offline brain: shows the measurement works, not real-world speed."),
        ("Time from start to report (mean)", sec(ind["report_time_s"]["start_to_report"]), "Same caveat."),
    ]
    return pd.DataFrame(rows, columns=["indicator", "value", "meaning"]).set_index("indicator")


# ---------------------------------------------------------------- live Claude
def _msg_text(m) -> str:
    c = getattr(m, "content", "")
    if isinstance(c, str):
        return c.strip()
    return " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text").strip()


def transcript(mgr: RunManager, run_id: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """What the model said and which tools it called, read back from the agent's saved state."""
    _, agent = mgr._runs[run_id]
    msgs = agent.get_state(mgr._cfg(run_id)).values.get("messages", [])
    rows: list[dict[str, Any]] = []
    usage = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
    for m in msgs:
        if m.type == "ai":
            usage["model_calls"] += 1
            um = getattr(m, "usage_metadata", None) or {}
            usage["input_tokens"] += int(um.get("input_tokens", 0))
            usage["output_tokens"] += int(um.get("output_tokens", 0))
            rows.append({"turn": usage["model_calls"], "model said": _msg_text(m),
                         "tools it called": "; ".join(
                             c["name"] + "(" + ", ".join(f"{k}={v!r}" for k, v in c["args"].items()) + ")"
                             for c in (m.tool_calls or []))})
    return rows, usage


def run_live(sc: Scenario, decisions: list[tuple[str, str | None]], name: str) -> dict[str, Any]:
    """Run a case with live Claude, answer the gate with `decisions`, and save a recording."""
    mgr = new_manager()
    t0 = time.time()
    try:
        view = mgr.start_run(sc, "anthropic")
        todo = list(decisions)
        while view.run.status == RunStatus.AWAITING_APPROVAL and todo:
            kind, note = todo.pop(0)
            view = mgr.resume_run(view.run.run_id, decision(kind, note))
        rows, usage = transcript(mgr, view.run.run_id)
    finally:
        mgr.close()
    rec = {
        "name": name,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "model": live_model_name(),
        "seconds": round(time.time() - t0, 1),
        "usage": usage,
        "decisions": [list(d) for d in decisions],
        "scenario": json.loads(sc.model_dump_json()),
        "view": json.loads(view.model_dump_json()),
        "transcript": rows,
    }
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    (LIVE_DIR / f"{name}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def load_live(name: str) -> dict[str, Any] | None:
    p = LIVE_DIR / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def live_view(rec: dict[str, Any]) -> RunView:
    return RunView.model_validate(rec["view"])


def transcript_table(rec: dict[str, Any]) -> pd.DataFrame:
    return pd.DataFrame(rec["transcript"]).set_index("turn")


# ---------------------------------------------------------------- display helpers
def table(df: pd.DataFrame, highlight_blocked: bool = False):
    """Left-aligned, wrapped table that also renders well in the exported HTML."""
    if not df.index.is_unique:
        df = df.reset_index()
    st = df.style.set_properties(**{"text-align": "left", "white-space": "pre-wrap", "vertical-align": "top"})
    st = st.set_table_styles([{"selector": "th", "props": [("text-align", "left"), ("vertical-align", "top")]}])
    if isinstance(df.index, pd.RangeIndex):
        st = st.hide(axis="index")
    if highlight_blocked and "event" in df.columns:
        def mark(row):
            hit = row["event"] in ("policy_denied", "policy_violation")
            return ["background-color: #fde8e8" if hit else "" for _ in row]
        st = st.apply(mark, axis=1)
    if "result" in df.columns:
        st = st.map(lambda v: "background-color: #e3f6e6; font-weight: bold" if v == "PASS"
                    else "background-color: #fde8e8; font-weight: bold", subset=["result"])
    return st


def show_case(sc: Scenario) -> None:
    """Print the intake form the agent receives."""
    t, a = sc.task, sc.task.authorization
    print(f"Case {t.case_id}  ({t.incident_type}, priority {t.priority}), submitted by {t.submitted_by}")
    if a.authorized and a.authorization_ref:
        print(f"Authorization: {a.authorization_ref}, signed by {a.authorized_by}, "
              f"covers files {', '.join(a.permitted_file_ids)}")
    else:
        print("Authorization: MISSING")
    print(f"Reviewer who must approve: {t.reviewer}")
    for f in t.files:
        m = f.metadata
        print(f"  - {f.filename:<8} {f.declared_format or '?':<5} device {m.get('capture_device', '?')}, "
              f"operator {m.get('operator_id', 'MISSING')}, {m.get('resolution_ppi', '?')} ppi")


def show_run(view: RunView, timeline: bool = True, quality: bool = True) -> None:
    """Status line, then the charts for one run."""
    print(status_line(view))
    if quality:
        plot_quality(view)
    if timeline:
        plot_timeline(view)
