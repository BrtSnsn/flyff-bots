from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
import logging
import time
from typing import Callable, Protocol

import numpy as np

from universe_bot.config import BotConfig
from universe_bot.vision import (
    NametagCandidate,
    TargetState,
    detect_target_frame,
    find_nametags,
    is_allowed_target,
    read_bar_fill_ratio,
)

logger = logging.getLogger("universe_bot")


class BotState(Enum):
    IDLE = auto()
    CHECK_VITALS = auto()
    ACQUIRE_TARGET = auto()
    ENGAGE = auto()
    LOOT = auto()
    HALTED = auto()


class TabDriver(Protocol):
    def capture_frame(self) -> np.ndarray: ...
    def click(self, x: int, y: int, button: str = "left", hold_sec: float = 0.03) -> None: ...
    def press_key(self, key: str, hold_sec: float = 0.04) -> None: ...


@dataclass
class BotStats:
    kills: int = 0
    rejected_targets: int = 0
    stalled_fights: int = 0
    consecutive_failures: int = 0
    halt_reason: str = ""


class BowJesterBot:
    """
    Phase 1 stationary, fail-closed 1v1 Bow Jester combat controller.
    Halts immediately on repeated perception/target failures rather than guessing.
    """

    def __init__(
        self,
        config: BotConfig,
        driver: TabDriver,
        ocr_fn: Callable[[np.ndarray], str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.driver = driver
        self.ocr_fn = ocr_fn
        self.clock = clock
        self.sleeper = sleeper
        self.state = BotState.IDLE
        self.stats = BotStats()
        self._running = False

    def stop(self) -> None:
        self._running = False

    def _halt(self, reason: str) -> None:
        self.state = BotState.HALTED
        self.stats.halt_reason = reason
        self._running = False
        logger.error("HALTED (fail-closed): %s", reason)

    def _record_failure(self, reason: str) -> None:
        self.stats.consecutive_failures += 1
        logger.warning("Failure %d/%d: %s", self.stats.consecutive_failures, self.config.max_consecutive_failures, reason)
        if self.stats.consecutive_failures >= self.config.max_consecutive_failures:
            self._halt(f"Exceeded max_consecutive_failures ({self.config.max_consecutive_failures}): {reason}")

    def _clear_target(self) -> None:
        self.driver.press_key(self.config.hotkeys.clear_target_key)

    def _read_target(self, frame: np.ndarray) -> TargetState:
        return detect_target_frame(
            frame=frame,
            target_hp_roi=self.config.target_hp_roi,
            target_name_roi=self.config.target_name_roi,
            hp_hsv=self.config.target_hp_hsv,
            ocr_fn=self.ocr_fn,
        )

    def _find_candidates(self, frame: np.ndarray) -> list[NametagCandidate]:
        reds = find_nametags(
            frame,
            self.config.viewport_roi,
            self.config.red_mob_name_hsv,
            is_red=True,
            exclude_box=self.config.exclude_center_box,
        )
        normals = find_nametags(
            frame,
            self.config.viewport_roi,
            self.config.normal_mob_name_hsv,
            is_red=False,
            exclude_box=self.config.exclude_center_box,
        )
        combined = reds + normals
        combined.sort(key=lambda c: (0 if c.is_red else 1, c.distance_to_center))
        return combined

    def step(self) -> BotState:
        """Execute a single bounded observe-act-verify cycle."""
        if self.state == BotState.HALTED:
            return self.state

        frame = self.driver.capture_frame()

        # 1. Check Player HP first
        self.state = BotState.CHECK_VITALS
        player_hp = read_bar_fill_ratio(frame, self.config.player_hp_roi, self.config.player_hp_hsv)
        if player_hp < self.config.heal_below_hp_ratio:
            logger.info("Player HP %.0f%% < %.0f%% -> healing", player_hp * 100, self.config.heal_below_hp_ratio * 100)
            self.driver.press_key(self.config.hotkeys.heal_key)

        # 2. Acquire & verify an allowlisted target
        self.state = BotState.ACQUIRE_TARGET
        target = self._read_target(frame)
        if not target.present:
            candidates = self._find_candidates(frame)
            if not candidates:
                self._record_failure("No nametag candidates found in viewport")
                return self.state

            locked = False
            for cand in candidates[:3]:
                for y_off in self.config.click_y_offsets:
                    self.driver.click(cand.center_x, cand.bottom_y + y_off)
                    self.sleeper(self.config.poll_interval_sec)
                    check_frame = self.driver.capture_frame()
                    target = self._read_target(check_frame)
                    if target.present:
                        locked = True
                        break
                if locked:
                    break

            if not locked:
                self._record_failure("Clicked candidate nametags but no Target Frame appeared")
                return self.state

        # Fail-closed allowlist guard: reject Giants or any unrecognized target
        if not is_allowed_target(target.name, self.config.allowed_mob_names, self.config.allowlist_fuzzy_cutoff):
            self.stats.rejected_targets += 1
            self._clear_target()
            self._record_failure(f"Target {target.name!r} is NOT in allowed_mob_names {self.config.allowed_mob_names}")
            return self.state

        # Target verified safe -> engage
        self.stats.consecutive_failures = 0
        self.state = BotState.ENGAGE
        self._engage_target(initial_hp=target.hp_ratio)

        if self.state == BotState.LOOT:
            if self.config.loot_after_kill:
                self.driver.press_key(self.config.hotkeys.loot_key)
            self.stats.kills += 1

        return self.state

    def _engage_target(self, initial_hp: float) -> None:
        start_time = self.clock()
        last_progress_time = start_time
        last_skill_time = start_time - self.config.skill_cooldown_sec
        best_hp = initial_hp

        self.driver.press_key(self.config.hotkeys.attack_key)

        while True:
            now = self.clock()
            if now - start_time >= self.config.fight_max_sec:
                self.stats.stalled_fights += 1
                self._clear_target()
                self._record_failure("Fight exceeded fight_max_sec")
                return

            if now - last_skill_time >= self.config.skill_cooldown_sec:
                for sk in self.config.hotkeys.skill_keys:
                    self.driver.press_key(sk)
                last_skill_time = now

            self.sleeper(self.config.poll_interval_sec)
            frame = self.driver.capture_frame()

            player_hp = read_bar_fill_ratio(frame, self.config.player_hp_roi, self.config.player_hp_hsv)
            if player_hp < self.config.heal_below_hp_ratio:
                self.driver.press_key(self.config.hotkeys.heal_key)

            target = self._read_target(frame)
            if not target.present:
                self.state = BotState.LOOT
                return

            if target.hp_ratio < best_hp - 0.01:
                best_hp = target.hp_ratio
                last_progress_time = now
            elif now - last_progress_time >= self.config.fight_stall_timeout_sec:
                self.stats.stalled_fights += 1
                self._clear_target()
                self._record_failure("Target HP stalled (out of range or obstructed)")
                return

    def run(self, max_steps: int | None = None) -> BotStats:
        self._running = True
        steps = 0
        try:
            while self._running:
                self.step()
                steps += 1
                if max_steps is not None and steps >= max_steps:
                    break
                if self.state == BotState.HALTED:
                    break
                self.sleeper(self.config.poll_interval_sec)
        finally:
            self._running = False
        return self.stats
