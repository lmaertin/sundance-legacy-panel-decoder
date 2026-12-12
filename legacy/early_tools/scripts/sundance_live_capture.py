#!/usr/bin/env python3
"""Capture and label live logic-analyzer data from sigrok-cli."""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import BinaryIO


def decode_sample(sample: int, channel_count: int) -> tuple[int, ...]:
    """Return channel values from sigrok's packed logic sample byte."""
    if not 1 <= channel_count <= 8:
        raise ValueError("Binary logic capture supports between 1 and 8 channels.")
    return tuple((sample >> bit) & 1 for bit in range(channel_count))


def analyze_segment(
    raw_path: Path,
    start_sample: int,
    end_sample: int,
    channel_count: int,
    samples_per_second: float,
    channel_bit_positions: list[int] | None = None,
) -> dict[str, object]:
    """Summarize channel transitions and pulse widths in a raw sample range."""
    with raw_path.open("rb") as raw_file:
        raw_file.seek(start_sample)
        samples = raw_file.read(end_sample - start_sample)
    return analyze_samples(
        samples,
        channel_count,
        samples_per_second,
        channel_bit_positions,
    )


def analyze_samples(
    samples: bytes,
    channel_count: int,
    samples_per_second: float,
    channel_bit_positions: list[int] | None = None,
) -> dict[str, object]:
    """Summarize channel transitions and pulse widths in a sample window."""
    bit_positions = channel_bit_positions or list(range(channel_count))
    if (
        len(bit_positions) != channel_count
        or any(not 0 <= position < 8 for position in bit_positions)
        or len(set(bit_positions)) != len(bit_positions)
    ):
        raise ValueError("Channel bit positions must be unique values from 0 to 7.")
    channel_mask = sum(1 << position for position in bit_positions)
    edge_counts = [0] * channel_count
    pulse_widths: Counter[int] = Counter()
    previous: int | None = None
    run_length = 0
    transitions = 0
    max_pulse_samples = max(1, int(samples_per_second * 0.1))

    for sample in samples:
        sample &= channel_mask
        if previous is None:
            previous = sample
            run_length = 1
        elif sample == previous:
            run_length += 1
        else:
            if run_length <= max_pulse_samples:
                pulse_widths[run_length.bit_length() - 1] += 1
            changed_channels = previous ^ sample
            for index, bit_position in enumerate(bit_positions):
                if changed_channels & (1 << bit_position):
                    edge_counts[index] += 1
            if changed_channels:
                transitions += 1
            previous = sample
            run_length = 1

    sample_count = len(samples)
    duration_seconds = sample_count / samples_per_second
    return {
        "start_sample": 0,
        "end_sample": sample_count,
        "sample_count": sample_count,
        "duration_ms": duration_seconds * 1000,
        "transitions": transitions,
        "edges_per_channel": edge_counts,
        "edge_rates_per_second": [
            count / duration_seconds if duration_seconds else 0
            for count in edge_counts
        ],
        "pulse_width_bins": {
            str(width_bin): count
            for width_bin, count in sorted(pulse_widths.items())
        },
    }


def channel_positions(channel_names: list[str]) -> list[int]:
    """Map sigrok D<n> channel names to their packed sample bit positions."""
    positions: list[int] = []
    for index, name in enumerate(channel_names):
        suffix = name[1:] if name.startswith("D") else ""
        positions.append(int(suffix) if suffix.isdigit() else index)
    return positions


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not any(left) or not any(right):
        return 0.0
    dot_product = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    return dot_product / (left_norm * right_norm)


def profile_similarity(
    left: dict[str, object], right: dict[str, object]
) -> float:
    """Compare edge activity and coarse pulse-width distributions."""
    left_edges = left["edge_rates_per_second"]
    right_edges = right["edge_rates_per_second"]
    left_pulses = left["pulse_width_bins"]
    right_pulses = right["pulse_width_bins"]
    assert isinstance(left_edges, list) and isinstance(right_edges, list)
    assert isinstance(left_pulses, dict) and isinstance(right_pulses, dict)
    pulse_keys = sorted(set(left_pulses) | set(right_pulses))
    edge_score = cosine_similarity(left_edges, right_edges)
    pulse_score = cosine_similarity(
        [float(left_pulses.get(key, 0)) for key in pulse_keys],
        [float(right_pulses.get(key, 0)) for key in pulse_keys],
    )
    return (edge_score + pulse_score) / 2


def capture_phase(
    raw_file: BinaryIO,
    command: list[str],
    samples_per_second: float,
    trial: int,
    repeats: int,
    target_state: str,
) -> tuple[int, int] | None:
    prompt = (
        f"\nDurchlauf {trial}/{repeats}: Jet 1 ist AUS. "
        "Enter startet 1 Sekunde Aufnahme; Jet 1 sofort danach EINSCHALTEN "
        "(q beendet): "
        if target_state == "on"
        else f"\nDurchlauf {trial}/{repeats}: Jet 1 jetzt AUSSCHALTEN. "
        "Enter startet 1 Sekunde Aufnahme; Jet 1 sofort danach ausschalten "
        "(q beendet): "
    )
    if input(prompt).strip().lower() == "q":
        return None

    phase_command = [*command, "--time", "1000"]
    start_sample = raw_file.tell()
    print(
        f"Starte 1-Sekunden-Aufnahme für Jet 1 {target_state.upper()} ...",
        flush=True,
    )
    try:
        result = subprocess.run(
            phase_command,
            capture_output=True,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(
            f"sigrok-cli für Jet 1 {target_state.upper()} wurde nach 15 Sekunden "
            "abgebrochen."
        ) from error
    if result.returncode != 0:
        details = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(
            f"sigrok-cli für Jet 1 {target_state.upper()} endete mit Status "
            f"{result.returncode}."
            + (f"\n{details}" if details else "")
        )
    if not result.stdout:
        raise RuntimeError(
            f"sigrok-cli hat für Jet 1 {target_state.upper()} keine Samples geliefert."
        )
    expected_samples = max(1, round(samples_per_second))
    if len(result.stdout) < int(expected_samples * 0.9):
        raise RuntimeError(
            f"Die Aufnahme für Jet 1 {target_state.upper()} ist zu kurz: "
            f"{len(result.stdout)} statt ungefähr {expected_samples} Samples."
        )

    raw_file.write(result.stdout)
    raw_file.flush()
    end_sample = raw_file.tell()
    duration_ms = (end_sample - start_sample) * 1000 / samples_per_second
    print(
        f"Aufnahme Jet 1 {target_state.upper()} abgeschlossen: "
        f"{end_sample - start_sample} Samples ({duration_ms:.1f} ms).",
        flush=True,
    )
    return start_sample, end_sample


def collect_actions(
    raw_file: BinaryIO,
    command: list[str],
    samples_per_second: float,
    repeats: int,
    actions: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    if actions is None:
        actions = []
    print(
        "\nJet-1-Ablauf: Jet 1 muss zuerst AUS sein. "
        "Pro Durchlauf werden je eine Sekunde beim Einschalten und "
        "Ausschalten aufgenommen."
    )
    for trial in range(1, repeats + 1):
        on_range = capture_phase(
            raw_file, command, samples_per_second, trial, repeats, "on"
        )
        if on_range is None:
            return actions
        on_action: dict[str, object] = {
            "action": "jet1-on",
            "button": "Jet 1 einschalten",
            "trial": trial,
            "observation": "Jet 1 AUS -> EIN",
            "start_sample": on_range[0],
            "end_sample": on_range[1],
            "reference_start_sample": None,
            "reference_end_sample": None,
        }
        actions.append(on_action)
        off_range = capture_phase(
            raw_file, command, samples_per_second, trial, repeats, "off"
        )
        if off_range is None:
            return actions

        on_action["reference_start_sample"] = off_range[0]
        on_action["reference_end_sample"] = off_range[1]
        off_action = {
            "action": "jet1-off",
            "button": "Jet 1 ausschalten",
            "trial": trial,
            "observation": "Jet 1 EIN -> AUS",
            "start_sample": off_range[0],
            "end_sample": off_range[1],
            "reference_start_sample": on_range[0],
            "reference_end_sample": on_range[1],
        }
        actions.append(off_action)
    return actions


def resolve_device_spec(device: str | None) -> str | None:
    if not device or ":" in device:
        return device
    try:
        result = subprocess.run(
            ["sigrok-cli", "--scan"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"sigrok-Gerätesuche fehlgeschlagen: {error}") from error
    if result.returncode != 0:
        detail = result.stderr.strip()
        raise RuntimeError(
            "sigrok-cli --scan ist fehlgeschlagen."
            + (f"\n{detail}" if detail else "")
        )

    matches = [
        line.split(" - ", 1)[0].strip()
        for line in result.stdout.splitlines()
        if line.startswith(f"{device}:")
    ]
    if not matches and any(
        line.startswith(f"{device} - ") for line in result.stdout.splitlines()
    ):
        return device
    if not matches:
        raise RuntimeError(
            f"Kein Gerät für Treiber {device!r} gefunden. "
            "Bitte Logger verbinden und `sigrok-cli --scan` prüfen."
        )
    if len(matches) > 1:
        raise RuntimeError(
            f"Mehrere Geräte für {device!r} gefunden: {', '.join(matches)}. "
            "Bitte die gewünschte vollständige Gerätekennung mit --device angeben."
        )
    return matches[0]


def analyze_actions(
    actions: list[dict[str, object]],
    raw_path: Path,
    channel_names: list[str],
    samples_per_second: float,
) -> list[dict[str, object]]:
    bit_positions = channel_positions(channel_names)
    for action in actions:
        reference_start = action["reference_start_sample"]
        reference_end = action["reference_end_sample"]
        reference = (
            analyze_segment(
                raw_path,
                int(reference_start),
                int(reference_end),
                len(channel_names),
                samples_per_second,
                bit_positions,
            )
            if reference_start is not None and reference_end is not None
            else None
        )
        signal = analyze_segment(
            raw_path,
            int(action["start_sample"]),
            int(action["end_sample"]),
            len(channel_names),
            samples_per_second,
            bit_positions,
        )
        action["reference_analysis"] = reference
        action["signal_analysis"] = signal
        action["similarity_to_reference"] = (
            round(profile_similarity(reference, signal), 3)
            if reference is not None
            else None
        )

    for action in actions:
        signal = action["signal_analysis"]
        assert isinstance(signal, dict)
        candidates: list[tuple[dict[str, object], dict[str, object]]] = []
        if signal["transitions"]:
            for other in actions:
                other_signal = other["signal_analysis"]
                if (
                    other is not action
                    and isinstance(other_signal, dict)
                    and other_signal["transitions"]
                ):
                    candidates.append((other, other_signal))
        if candidates:
            best_match, best_profile = max(
                candidates,
                key=lambda candidate: profile_similarity(signal, candidate[1]),
            )
            action["most_similar_action"] = best_match["action"]
            action["most_similar_trial"] = best_match["trial"]
            action["similarity_score"] = round(
                profile_similarity(signal, best_profile), 3
            )
        else:
            action["most_similar_action"] = None
            action["most_similar_trial"] = None
            action["similarity_score"] = None
    return actions


def write_results(
    actions: list[dict[str, object]],
    events_path: Path,
    analysis_path: Path,
    channel_names: list[str],
) -> None:
    with events_path.open("w", newline="") as events_file:
        writer = csv.writer(events_file)
        writer.writerow(
            [
                "action",
                "trial",
                "observation",
                "reference_start_sample",
                "reference_end_sample",
                "start_sample",
                "end_sample",
                "duration_ms",
                "reference_edges",
                "signal_edges",
                "similarity_to_reference",
                "similar_to",
                "similarity_score",
            ]
        )
        for action in actions:
            signal = action["signal_analysis"]
            reference = action["reference_analysis"]
            assert isinstance(signal, dict)
            writer.writerow(
                [
                    action["action"],
                    action["trial"],
                    action["observation"],
                    action["reference_start_sample"],
                    action["reference_end_sample"],
                    action["start_sample"],
                    action["end_sample"],
                    f"{signal['duration_ms']:.3f}",
                    json.dumps(dict(zip(channel_names, reference["edges_per_channel"])))
                    if isinstance(reference, dict)
                    else "",
                    json.dumps(dict(zip(channel_names, signal["edges_per_channel"]))),
                    action["similarity_to_reference"],
                    f"{action['most_similar_action']} #{action['most_similar_trial']}"
                    if action["most_similar_action"]
                    else "",
                    action["similarity_score"],
                ]
            )
    analysis_path.write_text(
        json.dumps(
            {
                "method": (
                    "Heuristic comparison of per-channel edge rates and coarse "
                    "pulse-width histograms. Similarity is not protocol decoding."
                ),
                "channels": channel_names,
                "actions": actions,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


def print_analysis(actions: list[dict[str, object]], channel_names: list[str]) -> None:
    print("\n--- Erkannte Signal-Muster (heuristisch) ---")
    if not actions:
        print("Keine Aktionen markiert.")
        return
    for action in actions:
        signal = action["signal_analysis"]
        reference = action["reference_analysis"]
        assert isinstance(signal, dict) and isinstance(reference, dict)
        edge_rates = dict(zip(channel_names, signal["edge_rates_per_second"]))
        match = action["most_similar_action"]
        match_text = (
            f"; ähnlich zu {match} Versuch {action['most_similar_trial']} "
            f"(Score {action['similarity_score']})"
            if match
            else "; kein Vergleich mit genügend Flanken"
        )
        print(
            f"{action['action']} #{action['trial']} "
            f"({action['observation']}): {signal['transitions']} Flankenwechsel, "
            f"Flanken/s {edge_rates}, Referenz-Flanken "
            f"{reference['edges_per_channel']}, Referenz-Ähnlichkeit "
            f"{action['similarity_to_reference']}"
            f"{match_text}"
        )
    print(
        "Das sind Merkmale des Mitschnitts, keine bestätigte Protokoll- oder "
        "Bedeutungsdekodierung."
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Live sigrok capture with labeled spa-panel button actions."
    )
    parser.add_argument(
        "--device",
        help="sigrok device/driver specification passed to -d (e.g. fx2lafw).",
    )
    parser.add_argument(
        "--channels",
        default="D0,D1",
        help="Channels in the device order reported by sigrok --scan (default: D0,D1).",
    )
    parser.add_argument(
        "--samplerate",
        default="1 MHz",
        help='sigrok sample rate (default: "1 MHz"; quote values containing spaces).',
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("captures"),
        help="Directory for timestamped capture folders (default: captures/).",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=2,
        help="Number of Jet 1 on/off cycles (default: 2).",
    )
    return parser.parse_args()


def make_capture_directory(parent: Path) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    destination = parent / f"sundance-{timestamp}"
    destination.mkdir(parents=True, exist_ok=False)
    return destination


def main() -> int:
    args = parse_args()
    if args.repeats < 1:
        print("--repeats must be at least 1.", file=sys.stderr)
        return 2
    channel_names = [channel.strip() for channel in args.channels.split(",")]
    if (
        not channel_names
        or any(not channel for channel in channel_names)
        or len(channel_names) > 8
        or len(set(channel_names)) != len(channel_names)
    ):
        print("Use 1 to 8 unique, comma-separated channel names.", file=sys.stderr)
        return 2
    if shutil.which("sigrok-cli") is None:
        print(
            "sigrok-cli was not found. Install sigrok-cli and check PATH.",
            file=sys.stderr,
        )
        return 2
    try:
        samples_per_second = parse_samplerate(args.samplerate)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    try:
        device_spec = resolve_device_spec(args.device)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 2

    command = [
        "sigrok-cli",
        "--output-format",
        "binary",
        "--channels",
        ",".join(channel_names),
        "--config",
        f"samplerate={args.samplerate}",
    ]
    if device_spec:
        command.extend(["--driver", device_spec])

    try:
        capture_dir = make_capture_directory(args.output_dir)
    except OSError as error:
        print(f"Could not create capture directory: {error}", file=sys.stderr)
        return 2

    raw_path = capture_dir / "samples.bin"
    events_path = capture_dir / "actions.csv"
    analysis_path = capture_dir / "analysis.json"
    metadata_path = capture_dir / "capture.json"
    metadata = {
        "created_at": datetime.now().astimezone().isoformat(),
        "device": device_spec or "sigrok auto-detect",
        "channels": channel_names,
        "samplerate": args.samplerate,
        "command": [*command, "--time", "1000"],
        "phase_duration_ms": 1000,
        "raw_format": "sigrok packed logic samples; one byte per sample, channel order as configured",
    }

    try:
        metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
        raw_file = raw_path.open("wb")
    except OSError as error:
        print(f"Could not prepare capture files: {error}", file=sys.stderr)
        return 2

    print(f"Raw samples: {raw_path}")
    print(f"Jet 1 wird {args.repeats}-mal ein- und ausgeschaltet.")
    print(f"sigrok-Gerät: {device_spec or 'automatische Erkennung'}")

    actions: list[dict[str, object]] = []
    capture_error: RuntimeError | OSError | None = None
    try:
        collect_actions(raw_file, command, samples_per_second, args.repeats, actions)
    except (KeyboardInterrupt, EOFError):
        print("\nAufnahme durch Benutzer abgebrochen.")
    except (RuntimeError, OSError) as error:
        capture_error = error
        print(f"Aufnahmefehler: {error}", file=sys.stderr)
    finally:
        raw_file.close()

    sample_count = raw_path.stat().st_size
    if sample_count == 0:
        print(
            "sigrok-cli hat keine Samples geliefert. Prüfe Logger, Treiber und "
            "Kanal-Auswahl.",
            file=sys.stderr,
        )
        return 1

    actions = analyze_actions(actions, raw_path, channel_names, samples_per_second)
    write_results(actions, events_path, analysis_path, channel_names)
    print_analysis(actions, channel_names)
    print(f"Aufnahme beendet: {sample_count} Samples")
    print(f"Files saved in: {capture_dir}")
    if capture_error is not None:
        return 1
    return 0


def parse_samplerate(value: str) -> float:
    """Convert the common sigrok rate suffixes to samples per second."""
    text = value.strip().lower().replace(" ", "")
    multipliers = {
        "": 1,
        "hz": 1,
        "k": 1_000,
        "khz": 1_000,
        "m": 1_000_000,
        "mhz": 1_000_000,
        "g": 1_000_000_000,
        "ghz": 1_000_000_000,
    }
    for suffix in sorted(multipliers, key=len, reverse=True):
        if text.endswith(suffix):
            number = text[: -len(suffix)] if suffix else text
            try:
                rate = float(number) * multipliers[suffix]
            except ValueError:
                continue
            if rate > 0:
                if math.isfinite(rate):
                    return rate
    raise ValueError(f"Unsupported sample rate: {value!r}")


if __name__ == "__main__":
    raise SystemExit(main())
