from pathlib import Path
import cv2 as cv
import numpy as np
import pytest

from universe_bot.config import HSVRange, ROIBox
from universe_bot.vision import (
    detect_target_frame,
    find_nametags,
    is_allowed_target,
    read_bar_fill_ratio,
)


def test_read_bar_fill_ratio():
    frame = np.zeros((50, 200, 3), dtype=np.uint8)
    roi = ROIBox(20, 10, 100, 10)
    red_hsv = HSVRange((0, 120, 120), (12, 255, 255))

    assert read_bar_fill_ratio(frame, roi, red_hsv) == pytest.approx(0.0)

    # Fill 50% of the bar width with red (BGR: 0, 0, 220)
    frame[10:20, 20:70] = (0, 0, 220)
    assert read_bar_fill_ratio(frame, roi, red_hsv) == pytest.approx(0.5, abs=0.02)

    # Fill 100%
    frame[10:20, 20:120] = (0, 0, 220)
    assert read_bar_fill_ratio(frame, roi, red_hsv) == pytest.approx(1.0)


def test_allowlist_is_fail_closed():
    allowlist = ("Aibatt", "Mushpang")
    assert is_allowed_target("Aibatt", allowlist)
    assert is_allowed_target("aibatt!", allowlist)
    assert is_allowed_target("Aibat", allowlist, cutoff=0.80)  # minor OCR typo

    # Fail-closed rejections: empty, Giants, unknown mobs
    assert not is_allowed_target("", allowlist)
    assert not is_allowed_target("   ", allowlist)
    assert not is_allowed_target("Giant Aibatt", allowlist)
    assert not is_allowed_target("Chief Keokuk", allowlist)
    assert not is_allowed_target("Lawolf", allowlist)


def test_detect_target_frame():
    frame = np.zeros((100, 300, 3), dtype=np.uint8)
    hp_roi = ROIBox(50, 30, 100, 10)
    name_roi = ROIBox(50, 10, 100, 18)
    red_hsv = HSVRange((0, 120, 120), (12, 255, 255))

    empty = detect_target_frame(frame, hp_roi, name_roi, red_hsv, ocr_fn=lambda _: "Aibatt")
    assert not empty.present
    assert empty.hp_ratio == 0.0

    frame[30:40, 50:125] = (0, 0, 230)  # 75% HP
    locked = detect_target_frame(frame, hp_roi, name_roi, red_hsv, ocr_fn=lambda _: "Aibatt")
    assert locked.present
    assert locked.hp_ratio == pytest.approx(0.75, abs=0.02)
    assert locked.name == "Aibatt"


def test_find_nametags_filters_sparkles_and_prioritizes_red():
    # Brownish terrain background
    frame = np.full((300, 400, 3), (45, 70, 95), dtype=np.uint8)
    viewport = ROIBox(0, 0, 400, 300)
    exclude_center = ROIBox(160, 120, 80, 60)

    # Ambient bright yellow/white sparkle WITHOUT dark outline (must be ignored)
    cv.circle(frame, (80, 80), 4, (190, 240, 250), -1)

    # Player's centered nameplate inside exclude_center (must be ignored)
    cv.putText(frame, "SanBrtn", (170, 150), cv.FONT_HERSHEY_SIMPLEX, 0.5, (10, 10, 10), 3)
    cv.putText(frame, "SanBrtn", (170, 150), cv.FONT_HERSHEY_SIMPLEX, 0.5, (190, 245, 255), 1)

    # Normal mob nametag (pale yellow with dark outline) far from center
    cv.putText(frame, "Aibatt", (30, 50), cv.FONT_HERSHEY_SIMPLEX, 0.5, (10, 10, 10), 3)
    cv.putText(frame, "Aibatt", (30, 50), cv.FONT_HERSHEY_SIMPLEX, 0.5, (180, 245, 255), 1)

    # Red mob nametag (red with dark outline)
    cv.putText(frame, "RedMob", (280, 220), cv.FONT_HERSHEY_SIMPLEX, 0.5, (10, 10, 10), 3)
    cv.putText(frame, "RedMob", (280, 220), cv.FONT_HERSHEY_SIMPLEX, 0.5, (20, 20, 240), 1)

    normal_hsv = HSVRange((18, 35, 175), (38, 150, 255))
    red_hsv = HSVRange((0, 140, 140), (10, 255, 255))

    normals = find_nametags(frame, viewport, normal_hsv, is_red=False, exclude_box=exclude_center)
    reds = find_nametags(frame, viewport, red_hsv, is_red=True, exclude_box=exclude_center)

    assert len(normals) == 1
    assert normals[0].x < 100 and normals[0].y < 70
    assert len(reds) == 1
    assert reds[0].is_red
    assert reds[0].x > 250


def test_find_nametags_on_real_flyff_screenshot():
    sample_path = Path("/home/antigravity/upload/1c1213cb-7b43-4669-85cf-e1d5f2fc2609/image.png")
    if not sample_path.exists():
        pytest.skip("Uploaded Flyff screenshot not present")

    frame = cv.imread(str(sample_path))
    fh, fw = frame.shape[:2]
    viewport = ROIBox(0, 0, fw, fh)
    # Exclude player's own name ("SanBrtn" around x=50..110, y=95..125)
    exclude_player = ROIBox(45, 90, 75, 40)
    normal_hsv = HSVRange((18, 35, 175), (38, 150, 255))

    cands = find_nametags(frame, viewport, normal_hsv, is_red=False, exclude_box=exclude_player)
    # Should detect the "Aibatt" nameplate in the upper-right quadrant and ignore ground sparkles
    assert len(cands) >= 1
    assert any(c.x > 130 and c.y < 70 for c in cands)


def test_draw_debug_overlay():
    from universe_bot.config import BotConfig
    from universe_bot.vision import NametagCandidate, draw_debug_overlay

    cfg = BotConfig()
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    reds = [NametagCandidate(100, 100, 50, 15, is_red=True, distance_to_center=100.0)]
    normals = [NametagCandidate(200, 200, 50, 15, is_red=False, distance_to_center=200.0)]
    overlay = draw_debug_overlay(frame, cfg, reds, normals)
    assert overlay.shape == frame.shape
    assert overlay.sum() > 0

