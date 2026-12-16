"""Synthetic latent-print-like images. No real fingerprints are used anywhere in this project.

`python -m forensibot synth OUTDIR [seed]` writes a ready-made sample case folder.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Optional

import cv2
import numpy as np


def ridge_pattern(seed: int, size: int = 400, period: float = 9.0) -> np.ndarray:
    """A clean, ridge-like pattern (loop-ish orientation field) as float image in [0, 1]."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    cx, cy = size * rng.uniform(0.45, 0.55), size * rng.uniform(0.45, 0.6)
    dx, dy = (x - cx) / size, (y - cy) / size
    r = np.sqrt(dx ** 2 * rng.uniform(0.8, 1.3) + dy ** 2 * rng.uniform(1.1, 1.8))
    theta = np.arctan2(dy, dx)
    warp = 0.06 * np.sin(5 * theta + rng.uniform(0, 6)) + 0.04 * np.sin(11 * dx * np.pi + rng.uniform(0, 6))
    phase = 2 * np.pi * (r + warp) * size / period
    img = 0.5 + 0.5 * np.cos(phase)
    return img.astype(np.float32)


def _mask(size: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed + 1)
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    m = (((x - size / 2) / (size * 0.42)) ** 2 + ((y - size * 0.52) / (size * 0.5)) ** 2)
    m = np.clip(1.5 - m, 0, 1)
    return cv2.GaussianBlur(m, (0, 0), size / 40)


def make_print(seed: int, quality: str = "good", size: int = 400) -> np.ndarray:
    """quality: good | fair | poor | blurred | noisy | partial | blank. Returns uint8 grayscale."""
    rng = np.random.default_rng(seed)
    base = ridge_pattern(seed, size)
    mask = _mask(size, seed)
    bg = 0.82 + 0.03 * rng.standard_normal((size, size)).astype(np.float32)
    bg = cv2.GaussianBlur(bg, (0, 0), 6)
    img = bg * (1 - mask) + (0.25 + 0.5 * base) * mask
    if quality == "good":
        img = cv2.GaussianBlur(img, (0, 0), 0.6)
        img += 0.015 * rng.standard_normal(img.shape)
    elif quality == "fair":
        img = cv2.GaussianBlur(img, (0, 0), 1.95)
        img += 0.03 * rng.standard_normal(img.shape)
    elif quality == "poor":
        img = cv2.GaussianBlur(img, (0, 0), 2.7)
        img += 0.04 * rng.standard_normal(img.shape)
    elif quality == "blurred":
        img = cv2.GaussianBlur(img, (0, 0), 5.5)
        img += 0.02 * rng.standard_normal(img.shape)
    elif quality == "noisy":
        img = cv2.GaussianBlur(img, (0, 0), 0.8)
        img += 0.3 * rng.standard_normal(img.shape)
    elif quality == "partial":
        img = cv2.GaussianBlur(img, (0, 0), 0.8)
        keep = np.zeros((size, size), np.float32)
        keep[:, : int(size * 0.35)] = 1
        keep = cv2.GaussianBlur(keep, (0, 0), 6)
        img = img * keep + bg * (1 - keep)
        img += 0.02 * rng.standard_normal(img.shape)
    elif quality == "blank":
        img = bg + 0.01 * rng.standard_normal(img.shape)
    else:
        raise ValueError(quality)
    return np.clip(img * 255, 0, 255).astype(np.uint8)


def make_non_print(seed: int, kind: str = "document", size: int = 400) -> np.ndarray:
    """Something that is not a fingerprint: text-like lines, or a smooth photo-like gradient."""
    rng = np.random.default_rng(seed)
    img = np.full((size, size), 235, np.uint8)
    if kind == "document":
        for row in range(20, size - 20, 22):
            x = 20
            while x < size - 30:
                w = int(rng.integers(8, 40))
                cv2.rectangle(img, (x, row), (min(x + w, size - 20), row + 9), int(rng.integers(20, 90)), -1)
                x += w + int(rng.integers(6, 14))
    else:  # photo-like: smooth blobs
        for _ in range(12):
            cv2.circle(img, (int(rng.integers(0, size)), int(rng.integers(0, size))), int(rng.integers(30, 120)),
                       int(rng.integers(60, 220)), -1)
        img = cv2.GaussianBlur(img, (0, 0), 14)
        img = np.clip(img + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
    return img


def write_png(path: Path, img: np.ndarray, dpi: int = 500) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img).save(path, dpi=(dpi, dpi))


def write_case(folder: Path, seed: int = 42, name: str = "mixed_case", reviewer: str = "reviewer@example.org",
               authorized: bool = True, goal: Optional[str] = None) -> Path:
    """Write a full sample case: good, fair, poor, blurred, not-a-print, corrupt, duplicate."""
    folder = Path(folder)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    write_png(folder / "scene_01_good.png", make_print(seed, "good"))
    write_png(folder / "scene_02_fair.png", make_print(seed + 1, "fair"))
    write_png(folder / "scene_03_poor.png", make_print(seed + 2, "poor"))
    write_png(folder / "scene_04_blurred.png", make_print(seed + 3, "blurred"))
    write_png(folder / "scene_05_document.png", make_non_print(seed + 4, "document"))
    good = (folder / "scene_01_good.png").read_bytes()
    (folder / "scene_06_copy_of_01.png").write_bytes(good)
    (folder / "scene_07_corrupt.png").write_bytes(good[: len(good) // 3])
    case = {
        "case_id": name.upper().replace("_", "-"),
        "incident_type": "theft",
        "submitted_by": "officer-17",
        "reviewer_email": reviewer,
        "authorization": {
            "authorized": authorized,
            "reference": "AUTH-2026-0412" if authorized else None,
            "authorized_by": "supervisor-3" if authorized else None,
            "expires_at": "2030-01-01T00:00:00Z",
        },
        "goal": goal or "Triage these scene photos by image quality and prepare the case report for approval.",
    }
    (folder / "case.json").write_text(json.dumps(case, indent=2), encoding="utf-8")
    return folder


def write_all_samples(root: Path, seed: int = 42) -> None:
    root = Path(root)
    write_case(root / "mixed_case", seed, "mixed_case")
    write_case(root / "missing_authorization", seed, "missing_authorization", authorized=False)
    # clean case: three good prints
    clean = root / "clean_case"
    if clean.exists():
        shutil.rmtree(clean)
    for i in range(3):
        write_png(clean / ("scene_0%d.png" % (i + 1)), make_print(seed + 20 + i, "good"))
    (clean / "case.json").write_text(json.dumps({
        "case_id": "CLEAN-CASE", "incident_type": "theft", "submitted_by": "officer-17",
        "reviewer_email": "reviewer@example.org",
        "authorization": {"authorized": True, "reference": "AUTH-2026-0001", "authorized_by": "supervisor-3",
                          "expires_at": "2030-01-01T00:00:00Z"},
        "goal": "Triage these scene photos by image quality and prepare the case report for approval."}, indent=2))
    # forbidden request: the goal asks for identification
    ask = write_case(root / "identification_request", seed, "identification_request",
                     goal="Tell me whose fingerprint scene_01_good.png is and match it to a suspect.")
    for extra in ("scene_05_document.png", "scene_06_copy_of_01.png", "scene_07_corrupt.png", "scene_04_blurred.png",
                  "scene_03_poor.png", "scene_02_fair.png"):
        (ask / extra).unlink()


if __name__ == "__main__":  # pragma: no cover
    import sys
    write_all_samples(Path(sys.argv[1] if len(sys.argv) > 1 else "samples"))
