from __future__ import annotations

from dataclasses import dataclass
import difflib
import math
import re
from typing import Callable

import cv2 as cv
import numpy as np
import pytesseract

from universe_bot.config import HSVRange, ROIBox


@dataclass(frozen=True)
class TargetState:
    present: bool
    hp_ratio: float
    name: str


@dataclass(frozen=True)
class NametagCandidate:
    x: int
    y: int
    w: int
    h: int
    is_red: bool
    distance_to_center: float

    @property
    def center_x(self) -> int:
        return self.x + self.w // 2

    @property
    def bottom_y(self) -> int:
        return self.y + self.h


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", name.lower()).strip()


def is_allowed_target(ocr_name: str, allowlist: tuple[str, ...], cutoff: float = 0.82) -> bool:
    """Fail-closed allowlist check: empty or unrecognized names always return False."""
    norm = normalize_name(ocr_name)
    if not norm:
        return False
    for allowed in allowlist:
        norm_allowed = normalize_name(allowed)
        if not norm_allowed:
            continue
        if norm == norm_allowed:
            return True
        if difflib.SequenceMatcher(None, norm, norm_allowed).ratio() >= cutoff:
            return True
    return False


def _in_hsv_range(hsv: np.ndarray, hsv_range: HSVRange) -> np.ndarray:
    low, high = hsv_range.low, hsv_range.high
    if low[0] <= high[0]:
        return cv.inRange(hsv, np.array(low, dtype=np.uint8), np.array(high, dtype=np.uint8))
    m1 = cv.inRange(hsv, np.array((0, low[1], low[2]), dtype=np.uint8), np.array(high, dtype=np.uint8))
    m2 = cv.inRange(hsv, np.array(low, dtype=np.uint8), np.array((179, high[1], high[2]), dtype=np.uint8))
    return cv.bitwise_or(m1, m2)


def read_bar_fill_ratio(frame: np.ndarray, roi: ROIBox, hsv_range: HSVRange) -> float:
    """Return horizontal fill ratio [0.0, 1.0] for a UI bar ROI."""
    crop = roi.crop(frame)
    hsv = cv.cvtColor(crop, cv.COLOR_BGR2HSV)
    mask = _in_hsv_range(hsv, hsv_range)
    col_coverage = (mask > 0).mean(axis=0)
    filled_cols = int((col_coverage >= 0.2).sum())
    return float(filled_cols / roi.w)


from pathlib import Path
import shutil


def _configure_tesseract() -> None:
    if shutil.which("tesseract"):
        return
    for candidate in (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    ):
        if candidate.exists():
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            return


def ocr_name_crop(crop_bgr: np.ndarray, ocr_fn: Callable[[np.ndarray], str] | None = None) -> str:
    """Preprocess a small UI/nametag crop and extract single-line text."""
    if ocr_fn is not None:
        return ocr_fn(crop_bgr).strip()

    _configure_tesseract()
    upscaled = cv.resize(crop_bgr, None, fx=3.0, fy=3.0, interpolation=cv.INTER_CUBIC)
    gray = cv.cvtColor(upscaled, cv.COLOR_BGR2GRAY)
    _, thresh = cv.threshold(gray, 0, 255, cv.THRESH_BINARY_INV + cv.THRESH_OTSU)
    text = pytesseract.image_to_string(thresh, lang="eng", config="--psm 7")
    return text.strip()


def detect_target_frame(
    frame: np.ndarray,
    target_hp_roi: ROIBox,
    target_name_roi: ROIBox,
    hp_hsv: HSVRange,
    min_hp_presence: float = 0.02,
    ocr_fn: Callable[[np.ndarray], str] | None = None,
) -> TargetState:
    """Read the top-center Target Frame ROI to verify target presence, HP, and name."""
    hp_ratio = read_bar_fill_ratio(frame, target_hp_roi, hp_hsv)
    if hp_ratio <= min_hp_presence:
        return TargetState(present=False, hp_ratio=0.0, name="")

    name_crop = target_name_roi.crop(frame)
    name = ocr_name_crop(name_crop, ocr_fn=ocr_fn)
    return TargetState(present=True, hp_ratio=hp_ratio, name=name)


def find_nametags(
    frame: np.ndarray,
    viewport_roi: ROIBox,
    text_hsv: HSVRange,
    is_red: bool = False,
    outline_max_v: int = 75,
    exclude_box: ROIBox | None = None,
) -> list[NametagCandidate]:
    """
    Detect floating mob nametags by requiring colored text pixels adjacent to a dark 1px outline.
    Filters out ambient bright sparkles/terrain and excludes the player's centered nameplate.
    """
    crop = viewport_roi.crop(frame)
    hsv = cv.cvtColor(crop, cv.COLOR_BGR2HSV)

    text_mask = _in_hsv_range(hsv, text_hsv)
    dark_mask = ((hsv[:, :, 2] <= outline_max_v).astype(np.uint8)) * 255
    near_dark = cv.dilate(dark_mask, np.ones((3, 3), dtype=np.uint8), iterations=1)
    outlined_text = cv.bitwise_and(text_mask, near_dark)

    # Merge characters horizontally into word/nameplate blobs
    merged = cv.dilate(outlined_text, np.ones((3, 11), dtype=np.uint8), iterations=1)
    contours, _ = cv.findContours(merged, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)

    fh, fw = frame.shape[:2]
    frame_cx, frame_cy = fw / 2.0, fh / 2.0

    candidates: list[NametagCandidate] = []
    for cnt in contours:
        x, y, w, h = cv.boundingRect(cnt)
        if not (12 <= w <= 240 and 7 <= h <= 34 and w > h):
            continue

        abs_x = x + viewport_roi.x
        abs_y = y + viewport_roi.y
        cx = abs_x + w / 2.0
        cy = abs_y + h / 2.0

        if exclude_box is not None:
            if (
                exclude_box.x <= cx <= exclude_box.x + exclude_box.w
                and exclude_box.y <= cy <= exclude_box.y + exclude_box.h
            ):
                continue

        dist = math.hypot(cx - frame_cx, cy - frame_cy)
        candidates.append(
            NametagCandidate(
                x=abs_x,
                y=abs_y,
                w=w,
                h=h,
                is_red=is_red,
                distance_to_center=dist,
            )
        )

    candidates.sort(key=lambda c: (0 if c.is_red else 1, c.distance_to_center))
    return candidates


def draw_debug_overlay(
    frame: np.ndarray,
    config,
    reds: list[NametagCandidate],
    normals: list[NametagCandidate],
    grid_step: int = 100,
) -> np.ndarray:
    """Draw a 100px coordinate grid, configured ROIs, and detected nametags onto a copy of frame."""
    out = frame.copy()
    fh, fw = out.shape[:2]

    # Coordinate grid
    for x in range(grid_step, fw, grid_step):
        cv.line(out, (x, 0), (x, fh), (60, 60, 60), 1)
        cv.putText(out, str(x), (x + 2, 14), cv.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)
    for y in range(grid_step, fh, grid_step):
        cv.line(out, (0, y), (fw, y), (60, 60, 60), 1)
        cv.putText(out, str(y), (2, y - 3), cv.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)

    roi_specs = [
        ("viewport", config.viewport_roi, (255, 255, 0)),
        ("exclude_center", config.exclude_center_box, (180, 180, 180)),
        ("player_hp", config.player_hp_roi, (0, 255, 0)),
        ("target_hp", config.target_hp_roi, (0, 255, 255)),
        ("target_name", config.target_name_roi, (255, 0, 255)),
    ]
    for label, roi, color in roi_specs:
        cv.rectangle(out, (roi.x, roi.y), (roi.x + roi.w, roi.y + roi.h), color, 2)
        cv.putText(out, label, (roi.x, max(12, roi.y - 4)), cv.FONT_HERSHEY_SIMPLEX, 0.45, color, 1)

    for c in reds:
        cv.rectangle(out, (c.x, c.y), (c.x + c.w, c.y + c.h), (0, 0, 255), 2)
    for c in normals:
        cv.rectangle(out, (c.x, c.y), (c.x + c.w, c.y + c.h), (0, 165, 255), 2)

    return out

