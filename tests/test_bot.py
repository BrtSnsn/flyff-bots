import cv2 as cv
import numpy as np

from universe_bot.bot import BotState, BowJesterBot
from universe_bot.config import BotConfig, HotkeysConfig, HSVRange, ROIBox


def _make_config(**overrides) -> BotConfig:
    defaults = dict(
        allowed_mob_names=("Aibatt",),
        player_hp_roi=ROIBox(10, 10, 100, 10),
        target_hp_roi=ROIBox(150, 20, 100, 10),
        target_name_roi=ROIBox(150, 5, 100, 14),
        viewport_roi=ROIBox(0, 40, 400, 260),
        exclude_center_box=ROIBox(170, 130, 60, 40),
        player_hp_hsv=HSVRange((0, 120, 120), (12, 255, 255)),
        target_hp_hsv=HSVRange((0, 120, 120), (12, 255, 255)),
        red_mob_name_hsv=HSVRange((0, 140, 140), (10, 255, 255)),
        normal_mob_name_hsv=HSVRange((18, 35, 175), (38, 150, 255)),
        hotkeys=HotkeysConfig(attack_key="1", skill_keys=("2",), heal_key="3", loot_key=" ", clear_target_key="x"),
        heal_below_hp_ratio=0.65,
        click_y_offsets=(30,),
        fight_stall_timeout_sec=2.0,
        fight_max_sec=8.0,
        skill_cooldown_sec=1.0,
        poll_interval_sec=0.25,
        max_consecutive_failures=3,
        loot_after_kill=True,
    )
    defaults.update(overrides)
    return BotConfig(**defaults)


def _make_frame(player_hp=1.0, target_hp=0.0, with_aibatt_tag=True) -> np.ndarray:
    frame = np.full((300, 400, 3), (45, 70, 95), dtype=np.uint8)
    if player_hp > 0:
        w = int(100 * player_hp)
        frame[10:20, 10 : 10 + w] = (0, 0, 230)
    if target_hp > 0:
        w = int(100 * target_hp)
        frame[20:30, 150 : 150 + w] = (0, 0, 230)
    if with_aibatt_tag:
        cv.putText(frame, "Aibatt", (260, 80), cv.FONT_HERSHEY_SIMPLEX, 0.5, (10, 10, 10), 3)
        cv.putText(frame, "Aibatt", (260, 80), cv.FONT_HERSHEY_SIMPLEX, 0.5, (180, 245, 255), 1)
    return frame


class _ScriptedDriver:
    def __init__(self, frames: list[np.ndarray]):
        self.frames = list(frames)
        self.clicks = []
        self.keys = []

    def capture_frame(self) -> np.ndarray:
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def click(self, x: int, y: int, button: str = "left", hold_sec: float = 0.03) -> None:
        self.clicks.append((x, y))

    def press_key(self, key: str, hold_sec: float = 0.04) -> None:
        self.keys.append(key)


class _FakeClock:
    def __init__(self, step: float = 0.25):
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        return self.now

    def sleep(self, secs: float) -> None:
        self.now += secs


def test_happy_path_kill_and_loot():
    cfg = _make_config()
    frames = [
        _make_frame(player_hp=0.5, target_hp=0.0, with_aibatt_tag=True),   # initial scan (low HP -> heal)
        _make_frame(player_hp=0.8, target_hp=1.0, with_aibatt_tag=True),   # after click -> target locked
        _make_frame(player_hp=0.8, target_hp=0.5, with_aibatt_tag=True),   # damage dealt
        _make_frame(player_hp=0.8, target_hp=0.0, with_aibatt_tag=False),  # target dead
    ]
    driver = _ScriptedDriver(frames)
    clock = _FakeClock()
    bot = BowJesterBot(cfg, driver, ocr_fn=lambda _: "Aibatt", clock=clock, sleeper=clock.sleep)

    stats = bot.run(max_steps=1)
    assert stats.kills == 1
    assert stats.rejected_targets == 0
    assert len(driver.clicks) == 1
    assert "3" in driver.keys  # healed
    assert "1" in driver.keys  # attacked
    assert "2" in driver.keys  # skill used
    assert " " in driver.keys  # looted


def test_fail_closed_rejects_giant_never_attacks():
    cfg = _make_config()
    frames = [
        _make_frame(player_hp=1.0, target_hp=0.0, with_aibatt_tag=True),
        _make_frame(player_hp=1.0, target_hp=1.0, with_aibatt_tag=True),
    ]
    driver = _ScriptedDriver(frames)
    clock = _FakeClock()
    bot = BowJesterBot(cfg, driver, ocr_fn=lambda _: "Giant Aibatt", clock=clock, sleeper=clock.sleep)

    bot.step()
    assert bot.stats.rejected_targets == 1
    assert bot.stats.kills == 0
    assert driver.keys == ["x"]  # cleared target, NEVER pressed attack ("1") or skill ("2")


def test_fail_closed_halts_after_max_consecutive_failures():
    cfg = _make_config(max_consecutive_failures=2)
    empty_frame = _make_frame(player_hp=1.0, target_hp=0.0, with_aibatt_tag=False)
    driver = _ScriptedDriver([empty_frame])
    clock = _FakeClock()
    bot = BowJesterBot(cfg, driver, ocr_fn=lambda _: "", clock=clock, sleeper=clock.sleep)

    stats = bot.run(max_steps=10)
    assert bot.state == BotState.HALTED
    assert stats.consecutive_failures == 2
    assert "max_consecutive_failures" in stats.halt_reason


def test_stalled_fight_clears_target():
    cfg = _make_config(fight_stall_timeout_sec=1.0, poll_interval_sec=0.5)
    frames = [
        _make_frame(player_hp=1.0, target_hp=0.0, with_aibatt_tag=True),
        _make_frame(player_hp=1.0, target_hp=1.0, with_aibatt_tag=True),
        _make_frame(player_hp=1.0, target_hp=1.0, with_aibatt_tag=True),
        _make_frame(player_hp=1.0, target_hp=1.0, with_aibatt_tag=True),
    ]
    driver = _ScriptedDriver(frames)
    clock = _FakeClock()
    bot = BowJesterBot(cfg, driver, ocr_fn=lambda _: "Aibatt", clock=clock, sleeper=clock.sleep)

    bot.step()
    assert bot.stats.stalled_fights == 1
    assert bot.stats.kills == 0
    assert driver.keys[-1] == "x"
