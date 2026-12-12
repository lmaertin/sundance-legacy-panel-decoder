#!/usr/bin/env python3
"""Passively detect the observed Sundance panel warmer/cooler signal patterns."""

from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from .sundance_live_capture import channel_positions, parse_samplerate
else:
    from sundance_live_capture import channel_positions, parse_samplerate

BUTTON_BITS = {
    "warmer": (13, 14),
    "cooler": (11, 12),
}
BUTTON_NAMES = {"warmer": "Wärmer", "cooler": "Kälter"}
RISING_EDGE = b"\x00\x01"
D6_STATES = bytes(1 if value & 0x40 else 0 for value in range(256))
D7_STATES = bytes(1 if value & 0x80 else 0 for value in range(256))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Passively detect observed warmer/cooler panel signals."
    )
    parser.add_argument(
        "--device",
        help="sigrok device/driver specification (e.g. fx2lafw:conn=0.3).",
    )
    parser.add_argument(
        "--channels",
        default="D0,D1,D2,D3,D4,D5,D6,D7",
        help="Channels in device order (default: all D0-D7).",
    )
    parser.add_argument(
        "--samplerate",
        default="24 MHz",
        help='sigrok sample rate; the observed bit positions require "24 MHz".',
    )
    parser.add_argument(
        "--minimum-frames",
        type=int,
        default=2,
        help="Matching frames needed to report a button (default: 2).",
    )
    parser.add_argument(
        "--capture-ms",
        type=int,
        default=250,
        help="Duration of each sigrok capture in milliseconds (default: 250).",
    )
    parser.add_argument(
        "--release-windows",
        type=int,
        default=2,
        help="Unmatched captures before the same key can be reported again.",
    )
    parser.add_argument(
        "--duration",
        type=float,
        help="Optional monitor duration in seconds; omit to run until Ctrl-C.",
    )
    parser.add_argument(
        "--log",
        type=Path,
        help="Optional CSV path for detected events.",
    )
    return parser.parse_args()


def extract_button_frames(
    samples: bytes, channel_names: list[str]
) -> list[str]:
    """Extract 96-clock frames as sampled D4 bits from D6/D7 synchronization."""
    positions = dict(zip(channel_names, channel_positions(channel_names)))
    required = ("D4", "D6", "D7")
    if any(name not in positions for name in required):
        raise ValueError("Monitor channels must include D4, D6, and D7.")
    if any(positions[name] != expected for name, expected in zip(required, (4, 6, 7))):
        raise ValueError("D4, D6, and D7 must retain their physical sample-bit positions.")

    frame_sync = samples.translate(D6_STATES)
    clock = samples.translate(D7_STATES)
    frames: list[str] = []
    frame_start = frame_sync.find(RISING_EDGE)
    while frame_start >= 0:
        next_start = frame_sync.find(RISING_EDGE, frame_start + 1)
        if next_start < 0:
            break
        bits: list[str] = []
        edge = clock.find(RISING_EDGE, frame_start + 1, next_start)
        while edge >= 0:
            sample_index = edge + 6
            if sample_index >= next_start:
                break
            bits.append("1" if samples[sample_index] & 0x10 else "0")
            edge = clock.find(RISING_EDGE, edge + 1, next_start)
        if len(bits) == 96:
            frames.append("".join(bits))
        frame_start = next_start
    return frames


def count_button_frames(frames: list[str]) -> dict[str, int]:
    counts = {button: 0 for button in BUTTON_BITS}
    for frame in frames:
        for button, bit_positions in BUTTON_BITS.items():
            if any(frame[position] == "1" for position in bit_positions):
                counts[button] += 1
    return counts


def run_monitor(args: argparse.Namespace) -> int:
    channel_names = [channel.strip() for channel in args.channels.split(",")]
    if (
        not channel_names
        or any(not channel for channel in channel_names)
        or len(channel_names) > 8
        or len(set(channel_names)) != len(channel_names)
    ):
        print("Use 1 to 8 unique, comma-separated channel names.", file=sys.stderr)
        return 2
    if args.minimum_frames < 1 or args.release_windows < 1:
        print("--minimum-frames and --release-windows must be positive.", file=sys.stderr)
        return 2
    if args.capture_ms < 1:
        print("--capture-ms must be positive.", file=sys.stderr)
        return 2
    if args.duration is not None and args.duration <= 0:
        print("--duration must be positive.", file=sys.stderr)
        return 2
    try:
        samples_per_second = parse_samplerate(args.samplerate)
    except ValueError as error:
        print(f"Invalid sample rate: {error}", file=sys.stderr)
        return 2
    if samples_per_second != 24_000_000:
        print(
            "This detector is calibrated for 24 MHz captures; use "
            '--samplerate "24 MHz".',
            file=sys.stderr,
        )
        return 2
    try:
        extract_button_frames(b"", channel_names)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if shutil.which("sigrok-cli") is None:
        print("sigrok-cli was not found. Install it and check PATH.", file=sys.stderr)
        return 2

    capture_ms = args.capture_ms
    expected_samples = round(samples_per_second * capture_ms / 1000)
    command = [
        "sigrok-cli",
        "--output-format",
        "binary",
        "--channels",
        ",".join(channel_names),
        "--config",
        f"samplerate={args.samplerate}",
        "--time",
        str(capture_ms),
    ]
    if args.device:
        command.extend(["--driver", args.device])

    event_file = None
    event_writer = None
    if args.log:
        try:
            args.log.parent.mkdir(parents=True, exist_ok=True)
            event_file = args.log.open("w", newline="")
        except OSError as error:
            print(f"Cannot open event log {args.log}: {error}", file=sys.stderr)
            return 2
        event_writer = csv.writer(event_file)
        event_writer.writerow(["timestamp", "button", "matching_frames", "total_frames"])
        event_file.flush()

    print("Sundance-Tastenerkennung bereit:")
    print("  Wärmer: D4-Rahmenpositionen 13/14")
    print("  Kälter: D4-Rahmenpositionen 11/12")
    print(
        f"  24 MHz, Kanäle {','.join(channel_names)}, "
        f"{capture_ms} ms pro Aufnahme, mindestens "
        f"{args.minimum_frames} passende Rahmen."
    )
    print(
        "Nur beobachtete Kandidatenmuster; noch keine bestätigte Protokolldekodierung. "
        "Passiver Monitor läuft. Ctrl-C beendet."
    )
    print("Zeitstempel          Taste        Treffer/Rahmen", flush=True)

    active_action: str | None = None
    unmatched_captures = 0
    started_at = time.monotonic()
    try:
        while args.duration is None or time.monotonic() - started_at < args.duration:
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    timeout=max(15, capture_ms / 1000 * 5),
                    check=False,
                )
            except OSError as error:
                print(f"Could not start sigrok-cli: {error}", file=sys.stderr)
                return 2
            except subprocess.TimeoutExpired:
                print(
                    f"sigrok-cli hat die {capture_ms}-ms-Aufnahme nicht "
                    "rechtzeitig beendet.",
                    file=sys.stderr,
                )
                return 1
            if result.returncode != 0:
                details = result.stderr.decode(errors="replace").strip()
                print(
                    f"sigrok-cli endete mit Status {result.returncode}."
                    + (f"\n{details}" if details else ""),
                    file=sys.stderr,
                )
                return 1
            if len(result.stdout) < int(expected_samples * 0.9):
                print(
                    f"sigrok-cli lieferte zu wenige Samples: {len(result.stdout)} "
                    f"statt ungefähr {expected_samples}.",
                    file=sys.stderr,
                )
                return 1

            try:
                frames = extract_button_frames(result.stdout, channel_names)
            except ValueError as error:
                print(f"Cannot decode capture: {error}", file=sys.stderr)
                return 2
            counts = count_button_frames(frames)
            matched = [
                button
                for button, count in counts.items()
                if count >= args.minimum_frames
            ]
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
            if len(matched) == 1:
                action = matched[0]
                count = counts[action]
                if action != active_action:
                    name = BUTTON_NAMES[action]
                    print(
                        f"{timestamp}  {name:10}  {count:3}/{len(frames)}",
                        flush=True,
                    )
                    if event_writer is not None and event_file is not None:
                        event_writer.writerow([timestamp, name, count, len(frames)])
                        event_file.flush()
                active_action = action
                unmatched_captures = 0
            else:
                if len(matched) > 1:
                    print(
                        f"{timestamp}  mehrdeutig  "
                        f"Wärmer={counts['warmer']} Kälter={counts['cooler']} "
                        f"({len(frames)} Rahmen)",
                        flush=True,
                    )
                if active_action is not None:
                    unmatched_captures += 1
                    if unmatched_captures >= args.release_windows:
                        active_action = None
                        unmatched_captures = 0
    except KeyboardInterrupt:
        print("\nMonitor wird beendet.")
        return 0
    finally:
        if event_file is not None:
            event_file.close()
    return 0


def main() -> int:
    return run_monitor(parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
