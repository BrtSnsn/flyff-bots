from pathlib import Path
import json
import numpy as np
import pytest

from universe_bot.config import BotConfig, HSVRange, ROIBox


def test_roibox_validation_and_crop():
    with pytest.raises(ValueError):
        ROIBox(-1, 0, 10, 10)
    with pytest.raises(ValueError):
        ROIBox(0, 0, 0, 10)

    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    roi = ROIBox(10, 20, 30, 40)
    cropped = roi.crop(frame)
    assert cropped.shape == (40, 30, 3)

    with pytest.raises(ValueError):
        ROIBox(180, 20, 30, 40).crop(frame)


def test_hsv_range_validation():
    # Hue wrap-around (low H > high H) is valid for red
    red = HSVRange((165, 100, 100), (12, 255, 255))
    assert red.low[0] == 165
    # S or V low > high must still raise
    with pytest.raises(ValueError):
        HSVRange((0, 200, 0), (10, 100, 255))


def test_bot_config_fail_closed_requires_allowlist():
    with pytest.raises(ValueError):
        BotConfig(allowed_mob_names=())
    with pytest.raises(ValueError):
        BotConfig(allowed_mob_names=("   ",))
    with pytest.raises(ValueError):
        BotConfig(heal_below_hp_ratio=1.2)


def test_bot_config_from_json(tmp_path: Path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "cdp_port": 9333,
                "allowed_mob_names": ["Aibatt", "Mushpang"],
                "hotkeys": {"attack_key": "1", "skill_keys": ["2", "3"], "clear_target_key": "x"},
            }
        ),
        encoding="utf-8",
    )
    cfg = BotConfig.from_json(cfg_path)
    assert cfg.cdp_port == 9333
    assert cfg.allowed_mob_names == ("Aibatt", "Mushpang")
    assert cfg.hotkeys.skill_keys == ("2", "3")
    assert cfg.hotkeys.clear_target_key == "x"
