from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class ROIBox:
    """Screen-space region of interest (x, y, width, height) in tab pixels."""

    x: int
    y: int
    w: int
    h: int

    def __post_init__(self) -> None:
        if self.x < 0 or self.y < 0 or self.w <= 0 or self.h <= 0:
            raise ValueError(f"Invalid ROIBox {self}: x,y must be >= 0 and w,h must be > 0")

    def crop(self, frame) -> object:
        fh, fw = frame.shape[:2]
        if self.x + self.w > fw or self.y + self.h > fh:
            raise ValueError(
                f"ROIBox ({self.x}, {self.y}, {self.w}, {self.h}) out of bounds for frame ({fw}x{fh})"
            )
        return frame[self.y : self.y + self.h, self.x : self.x + self.w]


@dataclass(frozen=True)
class HSVRange:
    """Inclusive OpenCV HSV range: H in [0,179], S in [0,255], V in [0,255].
    Supports hue wrap-around when low[0] > high[0] (e.g. red: low=(165,100,100), high=(12,255,255)).
    """

    low: tuple[int, int, int]
    high: tuple[int, int, int]

    def __post_init__(self) -> None:
        if len(self.low) != 3 or len(self.high) != 3:
            raise ValueError("HSVRange low/high must be 3-tuples")
        if self.low[1] > self.high[1] or self.low[2] > self.high[2]:
            raise ValueError(f"HSVRange S/V low {self.low} exceeds high {self.high}")


@dataclass(frozen=True)
class HotkeysConfig:
    attack_key: str = "1"
    skill_keys: tuple[str, ...] = ("2",)
    heal_key: str = "3"
    loot_key: str = " "
    clear_target_key: str = "x"


@dataclass(frozen=True)
class BotConfig:
    cdp_host: str = "127.0.0.1"
    cdp_port: int = 9222
    tab_url_substring: str = "universe.flyff.com"
    allowed_mob_names: tuple[str, ...] = ("Aibatt",)
    allowlist_fuzzy_cutoff: float = 0.82

    # Fixed UI ROIs (must be calibrated for the user's browser viewport)
    player_hp_roi: ROIBox = field(default_factory=lambda: ROIBox(120, 28, 150, 12))
    target_hp_roi: ROIBox = field(default_factory=lambda: ROIBox(560, 42, 160, 12))
    target_name_roi: ROIBox = field(default_factory=lambda: ROIBox(560, 18, 160, 22))
    viewport_roi: ROIBox = field(default_factory=lambda: ROIBox(40, 80, 1200, 580))
    exclude_center_box: ROIBox = field(default_factory=lambda: ROIBox(590, 280, 100, 70))

    # Color ranges (HSV)
    player_hp_hsv: HSVRange = field(default_factory=lambda: HSVRange((165, 100, 100), (12, 255, 255)))
    target_hp_hsv: HSVRange = field(default_factory=lambda: HSVRange((165, 100, 100), (12, 255, 255)))
    red_mob_name_hsv: HSVRange = field(default_factory=lambda: HSVRange((165, 140, 140), (10, 255, 255)))
    normal_mob_name_hsv: HSVRange = field(default_factory=lambda: HSVRange((18, 35, 175), (38, 150, 255)))

    # Combat & fail-closed guards
    hotkeys: HotkeysConfig = field(default_factory=HotkeysConfig)
    heal_below_hp_ratio: float = 0.65
    click_y_offsets: tuple[int, ...] = (35, 65, 95)
    fight_stall_timeout_sec: float = 3.5
    fight_max_sec: float = 12.0
    skill_cooldown_sec: float = 1.2
    poll_interval_sec: float = 0.15
    max_consecutive_failures: int = 5
    loot_after_kill: bool = True

    def __post_init__(self) -> None:
        if not self.allowed_mob_names or not any(n.strip() for n in self.allowed_mob_names):
            raise ValueError("allowed_mob_names must contain at least one non-empty mob name (fail-closed)")
        if not (0.0 < self.heal_below_hp_ratio < 1.0):
            raise ValueError("heal_below_hp_ratio must be between 0 and 1")
        if self.max_consecutive_failures < 1:
            raise ValueError("max_consecutive_failures must be >= 1")
        if not self.click_y_offsets:
            raise ValueError("click_y_offsets must not be empty")

    @classmethod
    def from_json(cls, path: str | Path) -> "BotConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))

        def _roi(key: str, default: ROIBox) -> ROIBox:
            if key not in raw:
                return default
            v = raw[key]
            return ROIBox(int(v["x"]), int(v["y"]), int(v["w"]), int(v["h"]))

        def _hsv(key: str, default: HSVRange) -> HSVRange:
            if key not in raw:
                return default
            v = raw[key]
            return HSVRange(tuple(v["low"]), tuple(v["high"]))

        hk_raw = raw.get("hotkeys", {})
        hotkeys = HotkeysConfig(
            attack_key=str(hk_raw.get("attack_key", "1")),
            skill_keys=tuple(hk_raw.get("skill_keys", ["2"])),
            heal_key=str(hk_raw.get("heal_key", "3")),
            loot_key=str(hk_raw.get("loot_key", " ")),
            clear_target_key=str(hk_raw.get("clear_target_key", "x")),
        )

        return cls(
            cdp_host=str(raw.get("cdp_host", "127.0.0.1")),
            cdp_port=int(raw.get("cdp_port", 9222)),
            tab_url_substring=str(raw.get("tab_url_substring", "universe.flyff.com")),
            allowed_mob_names=tuple(raw.get("allowed_mob_names", ["Aibatt"])),
            allowlist_fuzzy_cutoff=float(raw.get("allowlist_fuzzy_cutoff", 0.82)),
            player_hp_roi=_roi("player_hp_roi", ROIBox(120, 28, 150, 12)),
            target_hp_roi=_roi("target_hp_roi", ROIBox(560, 42, 160, 12)),
            target_name_roi=_roi("target_name_roi", ROIBox(560, 18, 160, 22)),
            viewport_roi=_roi("viewport_roi", ROIBox(40, 80, 1200, 580)),
            exclude_center_box=_roi("exclude_center_box", ROIBox(590, 280, 100, 70)),
            player_hp_hsv=_hsv("player_hp_hsv", HSVRange((0, 120, 120), (12, 255, 255))),
            target_hp_hsv=_hsv("target_hp_hsv", HSVRange((0, 120, 120), (12, 255, 255))),
            red_mob_name_hsv=_hsv("red_mob_name_hsv", HSVRange((0, 140, 140), (10, 255, 255))),
            normal_mob_name_hsv=_hsv("normal_mob_name_hsv", HSVRange((18, 35, 175), (38, 150, 255))),
            hotkeys=hotkeys,
            heal_below_hp_ratio=float(raw.get("heal_below_hp_ratio", 0.65)),
            click_y_offsets=tuple(int(y) for y in raw.get("click_y_offsets", [35, 65, 95])),
            fight_stall_timeout_sec=float(raw.get("fight_stall_timeout_sec", 3.5)),
            fight_max_sec=float(raw.get("fight_max_sec", 12.0)),
            skill_cooldown_sec=float(raw.get("skill_cooldown_sec", 1.2)),
            poll_interval_sec=float(raw.get("poll_interval_sec", 0.15)),
            max_consecutive_failures=int(raw.get("max_consecutive_failures", 5)),
            loot_after_kill=bool(raw.get("loot_after_kill", True)),
        )
