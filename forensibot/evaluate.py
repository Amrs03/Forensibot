"""Consistency check of the quality proxy on SYNTHETIC images with known degradation.

This measures whether the scorer and the policy bands behave consistently on images we generated ourselves.
It is NOT accuracy on real latent prints. Real evaluation (NIST SD 302) is listed as future work.

    python -m forensibot.evaluate [N_per_level]
"""
from __future__ import annotations

import sys
import time

import cv2
import numpy as np

from . import imaging, synth
from .config import Settings
from .policy import PolicyEngine


def _degrade(base: np.ndarray, sigma: float, noise: float, rng) -> np.ndarray:
    im = cv2.GaussianBlur(base.astype(np.float32), (0, 0), sigma) + rng.normal(0, noise, base.shape)
    return np.clip(im, 0, 255).astype(np.uint8)


def main(n: int = 40) -> int:
    pe = PolicyEngine(Settings())
    rng = np.random.default_rng(1)
    classes = {  # name -> (expected queue or None, generator)
        "clear print (blur 0.6-1.2, noise 3-12)": ("specialist_review", lambda i: _degrade(synth.make_print(i, "good"), rng.uniform(.6, 1.2), rng.uniform(3, 12), rng)),
        "heavily blurred (blur 3.5-6)": ("recapture", lambda i: _degrade(synth.make_print(i, "good"), rng.uniform(3.5, 6), 4, rng)),
        "heavy noise (sd 60-90)": ("recapture", lambda i: _degrade(synth.make_print(i, "good"), 0.8, rng.uniform(60, 90), rng)),
        "blank surface": ("recapture", lambda i: synth.make_print(i, "blank")),
        "not a print: text document": ("recapture", lambda i: synth.make_non_print(i, "document")),
        "not a print: smooth photo": ("recapture", lambda i: synth.make_non_print(i, "photo")),
        "borderline (blur 2.0-2.3)": (None, lambda i: _degrade(synth.make_print(i, "good"), rng.uniform(2.0, 2.3), 6, rng)),
    }
    print("Synthetic consistency check, %d images per class. NOT accuracy on real prints.\n" % n)
    print("%-42s %9s %11s  %s" % ("class", "agree", "score range", "queues (specialist/manual/recapture)"))
    total = agree_total = 0
    t0, imgs = time.time(), 0
    for name, (expect, gen) in classes.items():
        scores = [imaging.score_image(gen(i))["score"] for i in range(n)]
        imgs += n
        q = [pe.queue_for(s) for s in scores]
        counts = (q.count("specialist_review"), q.count("manual_review"), q.count("recapture"))
        if expect:
            ok = sum(1 for x in q if x == expect)
            total += n
            agree_total += ok
            agree = "%d/%d" % (ok, n)
        else:
            agree = "n/a"
        print("%-42s %9s %5.0f-%-5.0f  %d / %d / %d" % (name, agree, min(scores), max(scores), *counts))
    dt = time.time() - t0
    print("\nAgreement with the intended queue on the clear classes: %d/%d (%.0f%%)" % (agree_total, total, 100.0 * agree_total / total))
    print("Throughput: %.1f images/second on this machine (scoring only, 400x400 px)." % (imgs / dt))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 40))
