import numpy as np
import pytest

from forensibot import imaging, synth
from forensibot.config import Settings
from forensibot.policy import PolicyEngine


def sc(q, seed=7):
    return imaging.score_image(synth.make_print(seed, q))["score"]


def test_scores_come_from_pixels_and_order_with_quality():
    good, partial, fair, blurred = sc("good"), sc("partial"), sc("fair"), sc("blurred")
    assert good >= 85 and good > partial > blurred and good > fair >= blurred
    assert blurred < 10 and sc("blank") < 5 and sc("noisy") < 10


def test_same_input_same_score_and_changed_pixels_change_score():
    a = synth.make_print(3, "good")
    assert imaging.score_image(a)["score"] == imaging.score_image(a.copy())["score"]
    import cv2
    assert imaging.score_image(cv2.GaussianBlur(a, (0, 0), 4))["score"] < imaging.score_image(a)["score"] - 30


@pytest.mark.parametrize("kind", ["document", "photo"])
def test_non_fingerprints_score_low(kind):
    for seed in range(6):
        assert imaging.score_image(synth.make_non_print(seed, kind))["score"] < 20


def test_bands_by_synthetic_level():
    pe = PolicyEngine(Settings())
    assert pe.queue_for(sc("good")) == "specialist_review"
    assert pe.queue_for(sc("blurred")) == "recapture"
    assert pe.queue_for(None) == "manual_review"
    assert pe.queue_for(60) == "specialist_review" and pe.queue_for(59.9) == "manual_review"
    assert pe.queue_for(30) == "manual_review" and pe.queue_for(29.9) == "recapture"


def test_preprocess_gain_is_capped(tmp_path):
    p = tmp_path / "x.png"
    synth.write_png(p, synth.make_print(2, "fair"))
    first = imaging.score_file(p)["score"]
    again = imaging.score_file(p, preprocess_first=True, previous=first)["score"]
    assert again <= first + imaging.MAX_PREPROCESS_GAIN + 0.05


def test_validator_on_real_bytes(tmp_path):
    good = tmp_path / "a.png"; synth.write_png(good, synth.make_print(1, "good"))
    v = imaging.validate(good, {}, "f1")
    assert v["ok"] and v["format"] == "PNG" and v["width"] == 400 and v["dpi"] == 500 and len(v["sha256"]) == 64
    renamed = tmp_path / "b.jpg"; renamed.write_bytes(good.read_bytes())                  # format comes from content, not name
    assert imaging.validate(renamed, {v["sha256"]: "f1"}, "f2")["duplicate_of"] == "f1"
    trunc = tmp_path / "c.png"; trunc.write_bytes(good.read_bytes()[:900])
    assert not imaging.validate(trunc, {}, "f3")["ok"]
    txt = tmp_path / "d.png"; txt.write_text("hello")
    assert "not a recognised image format" in imaging.validate(txt, {}, "f4")["problems"][0]
    empty = tmp_path / "e.png"; empty.write_bytes(b"")
    assert imaging.validate(empty, {}, "f5")["problems"] == ["file is empty"]
    tiny = tmp_path / "f.png"; synth.write_png(tiny, np.zeros((50, 50), np.uint8))
    assert "too small" in imaging.validate(tiny, {}, "f6")["problems"][0]


def test_forbidden_wording_rule():
    pe = PolicyEngine(Settings())
    for bad in ["This print belongs to the neighbour.", "Same person as in the earlier case.", "A match was found",
                "Whose print is this?", "Compare with the database"]:
        assert pe.scan_forbidden(bad), bad
    for ok in ["Ridge detail is sharp in the centre and smudged along the lower edge.",
               "Low contrast and motion blur; recommend photographing again."]:
        assert not pe.scan_forbidden(ok), ok


def test_retry_rules():
    pe = PolicyEngine(Settings())
    f = {"disposition": "pending", "validation": {"ok": True, "problems": []}, "scores": [35.0], "attempts": 1, "score_errors": 0}
    state = {"status": "running", "case": {"authorization": {"authorized": True}}, "files": {"f1": f}}
    assert pe.check("score_quality", {"file_id": "f1"}, state, ["score_quality"]).code == "RETRY_NEEDS_PREPROCESS"
    assert pe.check("score_quality", {"file_id": "f1", "preprocess": True}, state, []).allowed
    f["attempts"] = 2
    assert pe.check("score_quality", {"file_id": "f1", "preprocess": True}, state, []).code == "ATTEMPTS_EXHAUSTED"
    f["attempts"], f["scores"] = 1, [75.0]
    assert pe.check("score_quality", {"file_id": "f1", "preprocess": True}, state, []).code == "RETRY_NOT_ALLOWED"
