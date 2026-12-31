from __future__ import annotations

import argparse
import logging
import sys

import cv2 as cv

from universe_bot.bot import BowJesterBot
from universe_bot.cdp_client import CDPClient, discover_tab_ws_url
from universe_bot.config import BotConfig
from universe_bot.vision import detect_target_frame, draw_debug_overlay, find_nametags, read_bar_fill_ratio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Flyff Universe 1v1 Bow Jester Bot (CDP)")
    parser.add_argument("--config", required=True, help="Path to config.json")
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Capture one frame from Chrome, print detected HP/target/nametags, and exit without clicking.",
    )
    parser.add_argument(
        "--save-debug",
        nargs="?",
        const="probe_debug.png",
        default=None,
        help="Save debug overlay image with 100px grid, ROIs, and detected nametags (default: probe_debug.png).",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    cfg = BotConfig.from_json(args.config)
    ws_url = discover_tab_ws_url(cfg.cdp_host, cfg.cdp_port, cfg.tab_url_substring)
    client = CDPClient(ws_url)

    try:
        if args.probe or args.save_debug:
            frame = client.capture_frame()
            hp = read_bar_fill_ratio(frame, cfg.player_hp_roi, cfg.player_hp_hsv)
            ocr_warning = None
            try:
                target = detect_target_frame(frame, cfg.target_hp_roi, cfg.target_name_roi, cfg.target_hp_hsv)
            except Exception as exc:
                if "TesseractNotFoundError" in type(exc).__name__:
                    ocr_warning = "Tesseract OCR not found (install via: winget install UB-Mannheim.TesseractOCR)"
                    target = detect_target_frame(
                        frame, cfg.target_hp_roi, cfg.target_name_roi, cfg.target_hp_hsv, ocr_fn=lambda _: "<no-tesseract>"
                    )
                else:
                    raise
            reds = find_nametags(
                frame, cfg.viewport_roi, cfg.red_mob_name_hsv, is_red=True, exclude_box=cfg.exclude_center_box
            )
            normals = find_nametags(
                frame, cfg.viewport_roi, cfg.normal_mob_name_hsv, is_red=False, exclude_box=cfg.exclude_center_box
            )
            print(f"Frame: {frame.shape[1]}x{frame.shape[0]}")
            print(f"Player HP: {hp:.1%}")
            print(f"Target: present={target.present}, hp={target.hp_ratio:.1%}, name={target.name!r}")
            print(f"Nametags: {len(reds)} red, {len(normals)} normal")
            if ocr_warning:
                print(f"WARNING: {ocr_warning}")
            if args.save_debug:
                overlay = draw_debug_overlay(frame, cfg, reds, normals)
                cv.imwrite(args.save_debug, overlay)
                print(f"Saved debug overlay to {args.save_debug}")
            return 0

        bot = BowJesterBot(cfg, client)
        stats = bot.run()
        print(f"Stopped. Kills={stats.kills}, Rejected={stats.rejected_targets}, Halt={stats.halt_reason!r}")
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
