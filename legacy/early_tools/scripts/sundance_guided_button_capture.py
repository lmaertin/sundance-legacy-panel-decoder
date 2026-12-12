#!/usr/bin/env python3
"""Capture button presses with timed prompts and sample-position markers."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

if __package__:
    from .sundance_live_capture import parse_samplerate, resolve_device_spec
else:
    from sundance_live_capture import parse_samplerate, resolve_device_spec


def parse_press_times(value: str, duration_seconds: float) -> list[float]:
    try:
        times = [float(item.strip()) for item in value.split(",")]
    except ValueError as error:
        raise ValueError("Press times must be comma-separated numbers.") from error
    if (
        not times
        or any(not 0 < press_time < duration_seconds for press_time in times)
        or times != sorted(times)
        or len(set(times)) != len(times)
    ):
        raise ValueError(
            "Press times must be unique, increasing, and inside the capture duration."
        )
    return times


def build_command(
    device: str | None,
    channels: list[str],
    samplerate: str,
    duration_seconds: float,
) -> list[str]:
    command = [
        "sigrok-cli",
        "--output-format",
        "binary",
        "--channels",
        ",".join(channels),
        "--config",
        f"samplerate={samplerate}",
        "--time",
        str(round(duration_seconds * 1000)),
    ]
    if device:
        command.extend(["--driver", device])
    return command


def stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def capture_with_cues(
    command: list[str],
    raw_path: Path,
    button: str,
    press_times: list[float],
    samples_per_second: float,
    duration_seconds: float,
) -> list[dict[str, object]]:
    markers: list[dict[str, object]] = []
    with raw_path.open("wb") as raw_file, tempfile.TemporaryFile() as stderr_file:
        try:
            process = subprocess.Popen(
                command,
                stdout=raw_file,
                stderr=stderr_file,
            )
        except OSError as error:
            raise RuntimeError(f"Could not start sigrok-cli: {error}") from error

        try:
            startup_deadline = time.monotonic() + 10
            minimum_start_bytes = max(1, int(samples_per_second / 100))
            while raw_path.stat().st_size < minimum_start_bytes:
                if process.poll() is not None:
                    break
                if time.monotonic() >= startup_deadline:
                    raise RuntimeError(
                        "sigrok-cli did not produce samples within 10 seconds."
                    )
                time.sleep(0.01)

            if process.poll() is not None:
                stderr_file.seek(0)
                details = stderr_file.read().decode(errors="replace").strip()
                raise RuntimeError(
                    f"sigrok-cli ended before capture began (status "
                    f"{process.returncode})."
                    + (f"\n{details}" if details else "")
                )

            capture_started = time.monotonic()
            for index, press_time in enumerate(press_times, start=1):
                while True:
                    remaining = press_time - (time.monotonic() - capture_started)
                    if remaining <= 0:
                        break
                    if process.poll() is not None:
                        stderr_file.seek(0)
                        details = stderr_file.read().decode(errors="replace").strip()
                        raise RuntimeError(
                            "sigrok-cli ended before all press cues."
                            + (f"\n{details}" if details else "")
                        )
                    time.sleep(min(0.02, remaining))

                offset = min(
                    raw_path.stat().st_size,
                    round(samples_per_second * duration_seconds),
                )
                print(
                    f"\aJETZT: Taste {button} kurz drücken "
                    f"({index}/{len(press_times)}).",
                    flush=True,
                )
                markers.append(
                    {
                        "button": button,
                        "press_number": index,
                        "cue_after_capture_start_seconds": press_time,
                        "sample_offset_at_cue": offset,
                    }
                )

            try:
                return_code = process.wait(timeout=duration_seconds + 15)
            except subprocess.TimeoutExpired as error:
                raise RuntimeError("sigrok-cli capture timed out.") from error
        except KeyboardInterrupt:
            raise
        finally:
            stop_process(process)

        if return_code != 0:
            stderr_file.seek(0)
            details = stderr_file.read().decode(errors="replace").strip()
            raise RuntimeError(
                f"sigrok-cli ended with status {return_code}."
                + (f"\n{details}" if details else "")
            )

    sample_count = raw_path.stat().st_size
    expected_samples = round(samples_per_second * duration_seconds)
    if sample_count < int(expected_samples * 0.9):
        raise RuntimeError(
            f"Capture is too short: {sample_count} samples; "
            f"expected about {expected_samples}."
        )
    return markers


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Capture button presses with timed prompts and sample markers."
    )
    parser.add_argument("--button", choices=("warmer", "cooler"), required=True)
    parser.add_argument("--device", help="sigrok device/driver, e.g. fx2lafw.")
    parser.add_argument(
        "--channels",
        default="D0,D1,D2,D3,D4,D5,D6,D7",
        help="Comma-separated logic channels (default: all D0-D7).",
    )
    parser.add_argument("--samplerate", default="24 MHz")
    parser.add_argument("--duration", type=float, default=10)
    parser.add_argument(
        "--press-times",
        default="3,7",
        help="Cue times in seconds after capture starts (default: 3,7).",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("captures"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    channels = [item.strip() for item in args.channels.split(",")]
    if (
        not channels
        or any(not item for item in channels)
        or len(channels) > 8
        or len(set(channels)) != len(channels)
    ):
        print("Use 1 to 8 unique, comma-separated channel names.", file=sys.stderr)
        return 2
    if args.duration <= 0:
        print("--duration must be positive.", file=sys.stderr)
        return 2
    try:
        sample_rate = parse_samplerate(args.samplerate)
        press_times = parse_press_times(args.press_times, args.duration)
        device = resolve_device_spec(args.device)
    except (ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 2
    if shutil.which("sigrok-cli") is None:
        print("sigrok-cli was not found. Install it and check PATH.", file=sys.stderr)
        return 2

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    capture_dir = args.output_dir / f"{args.button}-{timestamp}"
    try:
        capture_dir.mkdir(parents=True, exist_ok=False)
    except OSError as error:
        print(f"Could not create capture directory: {error}", file=sys.stderr)
        return 2

    raw_path = capture_dir / "samples.bin"
    metadata_path = capture_dir / "capture.json"
    command = build_command(device, channels, args.samplerate, args.duration)
    metadata: dict[str, object] = {
        "created_at": datetime.now().astimezone().isoformat(),
        "button": args.button,
        "device": device or "sigrok auto-detect",
        "channels": channels,
        "samplerate": args.samplerate,
        "duration_seconds": args.duration,
        "command": command,
        "press_cues_seconds": press_times,
        "press_markers": [],
        "status": "in_progress",
        "raw_format": "sigrok packed logic samples; one byte per sample, channel order as configured",
    }
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
    print(
        f"Bereit: {args.button}. Aufnahme startet jetzt für {args.duration:g} "
        "Sekunden. Bei jedem Signal einmal kurz drücken.",
        flush=True,
    )
    try:
        markers = capture_with_cues(
            command,
            raw_path,
            args.button,
            press_times,
            sample_rate,
            args.duration,
        )
    except (KeyboardInterrupt, RuntimeError, OSError) as error:
        metadata["status"] = "failed"
        metadata["error"] = str(error)
        metadata["sample_count"] = raw_path.stat().st_size if raw_path.exists() else 0
        metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
        print(f"\nAufnahme fehlgeschlagen: {error}", file=sys.stderr)
        return 1

    metadata["press_markers"] = markers
    metadata["sample_count"] = raw_path.stat().st_size
    metadata["status"] = "complete"
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"Aufnahme abgeschlossen: {raw_path}")
    print(f"Metadaten und Druckzeitpunkte: {metadata_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
