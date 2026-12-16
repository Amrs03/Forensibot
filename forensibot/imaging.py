"""Real image handling: validation (opens the actual bytes) and a pixel-based quality proxy score.

The score is a PROXY for NIST OpenLQM. It is computed from the pixels (ridge coverage, ridge-frequency
energy, orientation coherence, sharpness, contrast) but it is NOT OpenLQM and has NOT been validated on
real latent prints. If an `openlqm` binary is on PATH it is reported, never silently substituted.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

SCORER_NAME = "pixel-proxy v1 (not OpenLQM, not validated on real prints)"

_MAGIC = [
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"\xff\xd8\xff", "JPEG"),
    (b"II*\x00", "TIFF"), (b"MM\x00*", "TIFF"),
    (b"BM", "BMP"),
    (b"RIFF", "WEBP"),
]
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_format(head: bytes) -> Optional[str]:
    for magic, name in _MAGIC:
        if head.startswith(magic):
            if name == "WEBP" and head[8:12] != b"WEBP":
                continue
            return name
    return None


def load_gray(path: Path) -> np.ndarray:
    """Decode to 8-bit grayscale, or raise ValueError."""
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE) if data.size else None
    if img is None:
        try:  # Pillow handles formats OpenCV may not (some TIFF/WEBP variants)
            with Image.open(path) as im:
                im.load()
                img = np.array(im.convert("L"))
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
            raise ValueError("cannot decode image: %s" % exc)
    return img


def validate(path: Path, seen_hashes: Dict[str, str], file_id: str, min_side: int = 200,
             max_mb: int = 25) -> Dict[str, Any]:
    """Open the real file and report on it. `seen_hashes` maps sha256 -> file_id of earlier files."""
    out: Dict[str, Any] = {"ok": False, "problems": [], "duplicate_of": None}
    try:
        size = path.stat().st_size
    except OSError as exc:
        out["problems"].append("cannot read file: %s" % exc)
        return out
    out["bytes"] = size
    if size == 0:
        out["problems"].append("file is empty")
        return out
    if size > max_mb * 1024 * 1024:
        out["problems"].append("file larger than %d MB" % max_mb)
        return out
    out["sha256"] = sha256_file(path)
    with open(path, "rb") as fh:
        head = fh.read(16)
    fmt = detect_format(head)
    out["format"] = fmt
    declared = path.suffix.lower().lstrip(".")
    if fmt is None:
        out["problems"].append("not a recognised image format (declared .%s)" % declared)
        return out
    try:
        img = load_gray(path)
    except ValueError as exc:
        out["problems"].append("file is damaged or incomplete (%s)" % exc)
        return out
    h, w = img.shape[:2]
    out["width"], out["height"] = int(w), int(h)
    if min(h, w) < min_side:
        out["problems"].append("image too small (%dx%d, minimum side %d px)" % (w, h, min_side))
        return out
    try:
        with Image.open(path) as im:
            dpi = im.info.get("dpi")
            out["dpi"] = int(round(float(dpi[0]))) if dpi else None
            exif = getattr(im, "getexif", lambda: {})()
            out["capture_time"] = str(exif.get(306)) if exif and exif.get(306) else None
            out["capture_device"] = str(exif.get(272)) if exif and exif.get(272) else None
    except Exception:  # metadata is optional
        out["dpi"], out["capture_time"], out["capture_device"] = None, None, None
    if out["sha256"] in seen_hashes:
        out["duplicate_of"] = seen_hashes[out["sha256"]]
    out["ok"] = True
    return out


# --------------------------------------------------------------------------- scoring
def _prep(img: np.ndarray) -> np.ndarray:
    h, w = img.shape
    scale = 512.0 / max(h, w)
    if scale < 1.0 or max(h, w) < 300:
        img = cv2.resize(img, (max(int(w * scale), 1), max(int(h * scale), 1)),
                         interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    return img.astype(np.float32) / 255.0


def score_image(img_u8: np.ndarray) -> Dict[str, Any]:
    """Return {'score': 0-100, 'components': {...}}. Computed from the pixels only."""
    img = _prep(img_u8)
    h, w = img.shape
    B = 32
    nby, nbx = h // B, w // B
    if nby < 3 or nbx < 3:
        raise ValueError("image too small to score")
    img = img[: nby * B, : nbx * B]
    # remove slow illumination changes
    flat = img - cv2.GaussianBlur(img, (0, 0), 16)
    blocks = flat.reshape(nby, B, nbx, B).transpose(0, 2, 1, 3)  # nby, nbx, B, B
    std = blocks.std(axis=(2, 3))

    # spectral ridge energy per block: share of energy at ridge-like spatial frequencies
    win = np.outer(np.hanning(B), np.hanning(B)).astype(np.float32)
    f = np.fft.fftshift(np.abs(np.fft.fft2(blocks * win)), axes=(2, 3)) ** 2
    yy, xx = np.mgrid[0:B, 0:B] - B // 2
    rad = np.sqrt(yy ** 2 + xx ** 2)
    band = (rad >= B / 14.0) & (rad <= B / 4.5)         # ridge period roughly 4.5 to 14 px at this scale
    total = f.sum(axis=(2, 3)) - f[:, :, B // 2, B // 2]
    band_energy = f[:, :, band].sum(axis=2)
    ridge_ratio = band_energy / (total + 1e-9)
    # a ridge block has one dominant frequency peak inside the band
    peak = f[:, :, band].max(axis=2) / (band_energy + 1e-9)

    # orientation coherence (structure tensor per block)
    gx = cv2.Sobel(flat, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(flat, cv2.CV_32F, 0, 1, ksize=3)

    def bsum(a: np.ndarray) -> np.ndarray:
        return a.reshape(nby, B, nbx, B).sum(axis=(1, 3))

    gxx, gyy, gxy = bsum(gx * gx), bsum(gy * gy), bsum(gx * gy)
    coh = np.sqrt((gxx - gyy) ** 2 + 4 * gxy ** 2) / (gxx + gyy + 1e-9)

    # per-block ridge quality: needs ridge-band energy AND a coherent orientation AND some contrast
    q_b = (np.clip((ridge_ratio - 0.25) / 0.45, 0, 1) * np.clip((coh - 0.15) / 0.5, 0, 1)
           * np.clip((std - 0.012) / 0.04, 0, 1))
    ridge_block = q_b > 0.10
    coverage = float(ridge_block.mean())
    if ridge_block.any():
        sel = ridge_block
        coherence = float(coh[sel].mean())
        ridgeness = float(ridge_ratio[sel].mean())
        contrast = float(std[sel].mean())
        grad = np.sqrt(gx ** 2 + gy ** 2)
        gb = grad.reshape(nby, B, nbx, B).mean(axis=(1, 3))
        sharp = float((gb[sel] / (std[sel] + 1e-6)).mean())
    else:
        coherence = ridgeness = contrast = sharp = 0.0
    # usable area carries most of the weight; the mean block quality reflects clarity inside it
    area_q = float(np.clip(coverage / 0.40, 0, 1))
    clarity_q = float(np.clip(q_b[ridge_block].mean() / 0.8, 0, 1)) if ridge_block.any() else 0.0
    score = 100.0 * (0.55 * area_q + 0.45 * clarity_q) * (0.3 + 0.7 * min(area_q * 1.5, 1.0))
    return {"score": round(float(np.clip(score, 0, 100)), 1),
            "components": {"ridge_coverage": round(coverage, 3), "orientation_coherence": round(coherence, 3),
                           "ridge_frequency_energy": round(ridgeness, 3), "contrast": round(contrast, 3),
                           "sharpness": round(sharp, 3)}}


def preprocess(img_u8: np.ndarray) -> np.ndarray:
    """Contrast clean-up: CLAHE and light denoise. It cannot recover detail that was never captured."""
    den = cv2.fastNlMeansDenoising(img_u8, None, h=6, templateWindowSize=5, searchWindowSize=15)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    return clahe.apply(den)


MAX_PREPROCESS_GAIN = 10.0  # points; clean-up can nudge a borderline image, never rescue a poor one


def score_file(path: Path, preprocess_first: bool = False, previous: Optional[float] = None) -> Dict[str, Any]:
    img = load_gray(path)
    if preprocess_first:
        img = preprocess(img)
    res = score_image(img)
    if preprocess_first and previous is not None:
        capped = min(res["score"], previous + MAX_PREPROCESS_GAIN)
        if capped < res["score"]:
            res["gain_capped_from"] = res["score"]
        res["score"] = round(capped, 1)
    res["preprocessed"] = bool(preprocess_first)
    res["scorer"] = SCORER_NAME
    res["openlqm_available"] = shutil.which("openlqm") is not None
    return res
