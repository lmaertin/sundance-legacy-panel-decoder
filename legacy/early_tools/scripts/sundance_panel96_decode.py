#!/usr/bin/env python3
"""Decode Sundance legacy panel traffic (Panel96) from sigrok captures.

Reverse-engineered protocol (24 MHz captures, see findings.md):

- D7: clock, 1 MHz, idle high; data is stable at the falling edge.
- D6: latch pulse (~84 us high) ~92 us before each frame; one frame every
  ~8.04 ms (~124 frames/s).
- D5: MOSI, controller -> panel. Bytes 2-11 are LCD segment data; bits 15-94
  alternate between complementary phases (LCD AC drive).
- D4: MISO, panel -> controller. Bits 0-14 are the key field:
  bit 5 = Jet 1, bit 11 = Kaelter (cooler), bit 13 = Waermer (warmer),
  active high while pressed. Bits 15-95 echo the previous MOSI frame.
- A frame is 96 bits = 12 bytes, MSB first, clocked in byte groups with
  short gaps; a ~7.65 ms pause follows byte 1.

Reads sigrok session files (.sr, as saved by sundance-capture-cockpit) and
raw packed binary samples (.bin, as saved by the capture helpers here).
Pure stdlib; runs on a Raspberry Pi.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import mmap
import os
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .sundance_live_capture import parse_samplerate
else:
    from sundance_live_capture import parse_samplerate

FRAME_BITS = 96
FRAME_BYTES = FRAME_BITS // 8
KEY_FIELD_BITS = range(15)
BUTTON_BITS = {"jet1": 5, "cooler": 11, "warmer": 13}
BUTTON_NAMES = {"jet1": "Jet 1", "cooler": "Kälter", "warmer": "Wärmer"}
DISPLAY_BYTES = range(2, 12)
RISING_EDGE = b"\x00\x01"
CHUNK_SIZE = 1 << 20


@dataclass(frozen=True)
class Frame:
    start_sample: int
    data: bytes  # 12 bytes, MSB first

    def bit(self, index: int) -> int:
        return (self.data[index >> 3] >> (7 - (index & 7))) & 1


@dataclass(frozen=True)
class Event:
    sample: int
    kind: str
    summary: str
    details: dict


def _parse_sr_ini(text: str) -> dict:
    """Parse sigrok's INI-style 'metadata' file into a plain dict."""
    result: dict = {}
    section: dict | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = {}
            result[line[1:-1]] = section
        elif "=" in line:
            key, _, value = line.partition("=")
            target = section if section is not None else result
            target[key.strip()] = value.strip()
    return result


def load_capture(path: Path) -> tuple[object, dict]:
    """Return (samples, metadata). samples supports len(), indexing, slicing."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            chunks = [n for n in names if re.fullmatch(r"logic-1(-\d+)?", n)]
            if not chunks:
                raise ValueError(f"{path} contains no logic sample stream.")
            chunks.sort(key=lambda n: int(n.rsplit("-", maxsplit=1)[1]) if "-" in n else 0)
            samples = b"".join(archive.read(n) for n in chunks)
            metadata = {}
            if "metadata.json" in names:
                try:
                    metadata = json.loads(archive.read("metadata.json"))
                except (ValueError, UnicodeDecodeError):
                    metadata = {}
            elif "metadata" in names:
                metadata = _parse_sr_ini(archive.read("metadata").decode("utf-8", "replace"))
            return samples, metadata
    fd = os.open(path, os.O_RDONLY)
    try:
        samples = mmap.mmap(fd, 0, access=mmap.ACCESS_READ)
    finally:
        os.close(fd)
    return samples, {}


def _find_metadata_values(node: object, key_part: str) -> list:
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key_part in str(key).lower():
                found.append(value)
            found.extend(_find_metadata_values(value, key_part))
    elif isinstance(node, list):
        for value in node:
            found.extend(_find_metadata_values(value, key_part))
    return found


def metadata_samplerate(metadata: dict) -> float | None:
    for value in _find_metadata_values(metadata, "samplerate"):
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
        if isinstance(value, str):
            try:
                return parse_samplerate(value)
            except ValueError:
                continue
    return None


def metadata_channels(metadata: dict) -> list[str] | None:
    for value in _find_metadata_values(metadata, "channel"):
        if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
            return value
        if isinstance(value, list) and value and all(isinstance(v, dict) and "name" in v for v in value):
            return [str(v["name"]) for v in value]
    # sigrok INI: probe1=D0 ... probeN=D7 inside a device section
    for value in metadata.values():
        if isinstance(value, dict):
            probes = [v for k, v in sorted(value.items())
                      if k.startswith("probe") and isinstance(v, str)]
            if probes:
                return probes
    return None


def channel_bit_positions(channel_names: list[str]) -> dict[str, int]:
    """Map channel names to packed sample bit positions.

    sigrok packs enabled channels in device order (D0..D7), LSB first,
    regardless of the order they were listed on the command line.
    """
    ordered = sorted(
        channel_names,
        key=lambda name: int(name[1:]) if name.startswith("D") and name[1:].isdigit() else 0,
    )
    return {name: index for index, name in enumerate(ordered)}


def find_rising_edges(samples, bit: int) -> list[int]:
    """Sample indexes where channel `bit` goes 0 -> 1 (chunked, low memory)."""
    table = bytes((value >> bit) & 1 for value in range(256))
    edges: list[int] = []
    total = len(samples)
    pos = 0
    while pos < total:
        end = min(pos + CHUNK_SIZE, total)
        states = bytes(samples[pos : min(end + 1, total)]).translate(table)
        edge = states.find(RISING_EDGE)
        limit = end - pos
        while edge >= 0 and edge < limit:
            edges.append(pos + edge)
            edge = states.find(RISING_EDGE, edge + 1)
        pos = end
    return edges


def extract_frames(samples, sync_edges: list[int], clock_edges: list[int],
                   data_bit: int, sample_offset: int) -> tuple[list[Frame], int]:
    """Extract 96-bit frames; returns (frames, skipped_frame_count)."""
    mask = 1 << data_bit
    total = len(samples)
    frames: list[Frame] = []
    skipped = 0
    boundaries = sync_edges + [total]
    for index, start in enumerate(sync_edges):
        end = boundaries[index + 1]
        left = bisect.bisect_right(clock_edges, start)
        right = bisect.bisect_left(clock_edges, end)
        clocks = clock_edges[left:right]
        if not clocks:
            continue  # tail after the last latch pulse
        if len(clocks) != FRAME_BITS:
            skipped += 1
            continue
        value = 0
        for clock in clocks:
            pos = clock + sample_offset
            if pos >= total:
                pos = total - 1
            value = (value << 1) | (1 if samples[pos] & mask else 0)
        frames.append(Frame(start, value.to_bytes(FRAME_BYTES, "big")))
    return frames, skipped


def _runs(active: list[bool], min_length: int) -> list[tuple[int, int]]:
    """[start, end] index ranges of True runs with length >= min_length."""
    runs = []
    start = None
    for index, flag in enumerate(active):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            if index - start >= min_length:
                runs.append((start, index - 1))
            start = None
    if start is not None and len(active) - start >= min_length:
        runs.append((start, len(active) - 1))
    return runs


def decode_keys(frames: list[Frame], min_frames: int) -> list[Event]:
    """Key press/release events from the MISO key field (bits 0-14)."""
    events: list[Event] = []
    watched = dict(BUTTON_BITS)
    known = set(BUTTON_BITS.values())
    for bit in KEY_FIELD_BITS:
        if bit not in known:
            watched[f"bit{bit}"] = bit
    for name, bit in watched.items():
        active = [bool(frame.bit(bit)) for frame in frames]
        for start, end in _runs(active, min_frames):
            label = BUTTON_NAMES.get(name, f"Taste? ({name})")
            held_samples = frames[end].start_sample - frames[start].start_sample
            events.append(Event(
                sample=frames[start].start_sample,
                kind="key",
                summary=f"{label} gedrückt",
                details={
                    "button": name,
                    "bit": bit,
                    "press_start_sample": frames[start].start_sample,
                    "press_end_sample": frames[end].start_sample,
                    "press_frames": end - start + 1,
                    "held_samples": held_samples,
                },
            ))
    return events


def _segment_hamming(left: Frame, right: Frame) -> int:
    """Bit difference of the LCD segment bytes between two frames."""
    xor = int.from_bytes(left.data, "big") ^ int.from_bytes(right.data, "big")
    return bin(xor & ((1 << (FRAME_BITS - 16)) - 1)).count("1")


def select_phase_stream(frames: list[Frame]) -> list[Frame]:
    """Split MOSI frames into the two alternating LCD AC phases and return
    the larger stream.

    The phase alternates frame to frame but slips by one frame every few
    frames, so a fixed parity or the MISO phase bit does not stay aligned.
    Phase flips change ~20+ segment bits, real display changes only a few,
    so nearest-neighbour assignment by Hamming distance is robust.
    """
    streams: list[list[Frame]] = [[], []]
    for frame in frames:
        if not streams[0]:
            streams[0].append(frame)
            continue
        if not streams[1]:
            streams[1 if _segment_hamming(frame, streams[0][-1]) > 8 else 0].append(frame)
            continue
        d0 = _segment_hamming(frame, streams[0][-1])
        d1 = _segment_hamming(frame, streams[1][-1])
        streams[0 if d0 <= d1 else 1].append(frame)
    return max(streams, key=len)


def decode_display(frames: list[Frame]) -> list[Event]:
    """LCD segment change events within one AC phase stream."""
    events: list[Event] = []
    last_segments: bytes | None = None
    for frame in frames:
        segments = frame.data[DISPLAY_BYTES.start : DISPLAY_BYTES.stop]
        if segments == last_segments:
            continue
        changed = []
        if last_segments is not None:
            for offset, (old, new) in enumerate(zip(last_segments, segments)):
                if old != new:
                    changed.append(f"Byte {DISPLAY_BYTES.start + offset}: {old:02X}->{new:02X}")
        events.append(Event(
            sample=frame.start_sample,
            kind="display",
            summary=f"Display-Segmente {segments.hex(' ').upper()}"
                    + (f"  ({'; '.join(changed)})" if changed else "  (erster Frame)"),
            details={
                "segments_hex": segments.hex(),
                "previous_hex": last_segments.hex() if last_segments is not None else None,
                "changed_bytes": [
                    {
                        "byte": DISPLAY_BYTES.start + offset,
                        "from": f"{old:02X}",
                        "to": f"{new:02X}",
                    }
                    for offset, (old, new) in enumerate(zip(last_segments or b"", segments))
                    if old != new
                ],
            },
        ))
        last_segments = segments
    return events


def _dominant_segments(frames: list[Frame], lo: int, hi: int) -> bytes | None:
    """Most common display segment bytes within [lo, hi) samples."""
    counts: dict[bytes, int] = {}
    for frame in frames:
        if lo <= frame.start_sample < hi:
            seg = frame.data[DISPLAY_BYTES.start : DISPLAY_BYTES.stop]
            counts[seg] = counts.get(seg, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda item: item[1])[0]


def calibrate(frames_display: list[Frame], before: float, after: float,
              samplerate: float, settle_s: float) -> str:
    """Bit diff of display segments between two points in time.

    Reports which segment bits flipped between the dominant state before
    and after a function was toggled. Active-LOW: 1->0 = segment turned ON.
    """
    lo1, hi1 = int(before * samplerate), int((before + settle_s) * samplerate)
    lo2, hi2 = int(after * samplerate), int((after + settle_s) * samplerate)
    seg_before = _dominant_segments(frames_display, lo1, hi1)
    seg_after = _dominant_segments(frames_display, lo2, hi2)
    if seg_before is None or seg_after is None:
        return "Keine Frames in einem der beiden Fenster gefunden."
    lines = [
        f"Kalibrierung: {before:.3f}s -> {after:.3f}s",
        f"  vorher:  {seg_before.hex(' ').upper()}",
        f"  nachher: {seg_after.hex(' ').upper()}",
    ]
    changes = []
    for offset, (old, new) in enumerate(zip(seg_before, seg_after)):
        if old == new:
            continue
        byte_no = DISPLAY_BYTES.start + offset
        xor = old ^ new
        for bit in range(8):
            if (xor >> bit) & 1:
                old_bit = (old >> bit) & 1
                new_bit = (new >> bit) & 1
                direction = "AN" if (old_bit, new_bit) == (1, 0) else "AUS"  # active-low
                frame_bit = byte_no * 8 + (7 - bit)
                changes.append(
                    f"  Byte {byte_no:2d} Bit {bit} (Frame-Bit {frame_bit}): "
                    f"{old_bit}->{new_bit}  Segment {direction}"
                )
    if changes:
        lines.append("  Geänderte Segmente (active-low: 1->0 = AN):")
        lines.extend(changes)
    else:
        lines.append("  Keine Segment-Änderung zwischen den Zeitpunkten.")
    return "\n".join(lines)


def state_at(frames_miso: list[Frame], frames_display: list[Frame], sample: int) -> str:
    """Human-readable key/display state at a sample position."""
    lines = []
    index = bisect.bisect_right([f.start_sample for f in frames_miso], sample) - 1
    if index >= 0:
        frame = frames_miso[index]
        pressed = [BUTTON_NAMES[name] for name, bit in BUTTON_BITS.items() if frame.bit(bit)]
        other = [f"bit{b}" for b in KEY_FIELD_BITS
                 if b not in set(BUTTON_BITS.values()) and frame.bit(b)]
        keys = ", ".join(pressed + other) if pressed or other else "keine"
        lines.append(f"Tasten: {keys}")
    else:
        lines.append("Tasten: unbekannt (kein Frame vor diesem Zeitpunkt)")
    index = bisect.bisect_right([f.start_sample for f in frames_display], sample) - 1
    if index >= 0:
        segments = frames_display[index].data[DISPLAY_BYTES.start : DISPLAY_BYTES.stop]
        lines.append(f"Display-Segmente (Bytes 2-11): {segments.hex(' ').upper()}")
    else:
        lines.append("Display: unbekannt (kein Frame vor diesem Zeitpunkt)")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Decode Sundance Panel96 key and display states from sigrok captures."
    )
    parser.add_argument("capture", type=Path, help=".sr session or raw packed .bin samples")
    parser.add_argument(
        "--channels",
        help="Channel names as captured (default: D0-D7 or .sr metadata).",
    )
    parser.add_argument(
        "--samplerate",
        help='Sample rate, e.g. "24 MHz" (default: .sr metadata or 24 MHz).',
    )
    parser.add_argument(
        "--sample-offset",
        type=int,
        help="Samples after the rising clock edge where data is read "
             "(default: half a 1 MHz clock period, 12 at 24 MHz).",
    )
    parser.add_argument(
        "--minimum-frames",
        type=int,
        default=2,
        help="Consecutive frames needed for a key event (default: 2).",
    )
    parser.add_argument(
        "--at",
        type=float,
        metavar="SECONDS",
        help="Print key/display state at this capture time and exit.",
    )
    parser.add_argument(
        "--calibrate",
        nargs=2,
        type=float,
        metavar=("BEFORE_S", "AFTER_S"),
        help="Diff display segments between two times (toggle a function in "
             "between) to identify its symbol bit.",
    )
    parser.add_argument(
        "--settle",
        type=float,
        default=0.5,
        help="Window in seconds after each calibrate time to take the dominant "
             "state (default: 0.5).",
    )
    parser.add_argument("--json", type=Path, help="Write events as JSON.")
    parser.add_argument("--csv", type=Path, help="Write events as CSV.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.capture.exists():
        print(f"Capture not found: {args.capture}", file=sys.stderr)
        return 2
    if args.minimum_frames < 1:
        print("--minimum-frames must be positive.", file=sys.stderr)
        return 2

    try:
        samples, metadata = load_capture(args.capture)
    except (OSError, ValueError) as error:
        print(f"Cannot read capture: {error}", file=sys.stderr)
        return 2

    channel_names = None
    if args.channels:
        channel_names = [name.strip() for name in args.channels.split(",") if name.strip()]
    elif metadata:
        channel_names = metadata_channels(metadata)
    if not channel_names:
        channel_names = [f"D{index}" for index in range(8)]
    positions = channel_bit_positions(channel_names)
    missing = [name for name in ("D4", "D5", "D6", "D7") if name not in positions]
    if missing:
        print(
            f"Capture channels {channel_names} miss required {missing}; "
            "the Panel96 decode needs D4 (MISO), D5 (MOSI), D6 (latch), D7 (clock).",
            file=sys.stderr,
        )
        return 2

    samplerate = None
    if args.samplerate:
        try:
            samplerate = parse_samplerate(args.samplerate)
        except ValueError as error:
            print(f"Invalid sample rate: {error}", file=sys.stderr)
            return 2
    elif metadata:
        samplerate = metadata_samplerate(metadata)
    if not samplerate:
        samplerate = 24_000_000
    if samplerate < 8_000_000:
        print(
            f"Warning: {samplerate / 1e6:g} MHz is low for a 1 MHz clock; "
            "the protocol was analyzed at 24 MHz.",
            file=sys.stderr,
        )

    sample_offset = args.sample_offset
    if sample_offset is None:
        sample_offset = max(1, round(samplerate / 2_000_000))

    print(f"Kanäle: {','.join(channel_names)}; Samplerate: {samplerate / 1e6:g} MHz; "
          f"Sample-Offset: {sample_offset}", file=sys.stderr)

    sync_edges = find_rising_edges(samples, positions["D6"])
    clock_edges = find_rising_edges(samples, positions["D7"])
    if not sync_edges or not clock_edges:
        print("No D6 latch pulses or D7 clocks found; is this a panel capture?",
              file=sys.stderr)
        return 1

    frames_miso, skipped_miso = extract_frames(
        samples, sync_edges, clock_edges, positions["D4"], sample_offset)
    frames_mosi, skipped_mosi = extract_frames(
        samples, sync_edges, clock_edges, positions["D5"], sample_offset)
    if not frames_miso:
        print("No complete 96-bit frames found.", file=sys.stderr)
        return 1

    frames_display = select_phase_stream(frames_mosi)
    events = decode_keys(frames_miso, args.minimum_frames)
    events += decode_display(frames_display)
    events.sort(key=lambda event: event.sample)

    if args.calibrate:
        before, after = args.calibrate
        print(calibrate(frames_display, before, after, samplerate, args.settle))
    elif args.at is not None:
        sample = int(args.at * samplerate)
        print(f"Zustand bei {args.at:.3f} s:")
        print(state_at(frames_miso, frames_display, sample))
    else:
        for event in events:
            print(f"[{event.sample / samplerate:9.3f} s] {event.kind:8s} {event.summary}")
        print(f"\n{len(frames_miso)} Frames dekodiert "
              f"({skipped_miso} unvollständig übersprungen), "
              f"{len(events)} Ereignisse.", file=sys.stderr)

    if args.json:
        payload = {
            "capture": str(args.capture),
            "samplerate": samplerate,
            "channels": channel_names,
            "frame_count": len(frames_miso),
            "events": [
                {"time_s": event.sample / samplerate, "kind": event.kind,
                 "summary": event.summary, **event.details}
                for event in events
            ],
        }
        args.json.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    if args.csv:
        with args.csv.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["time_s", "kind", "summary"])
            for event in events:
                writer.writerow([f"{event.sample / samplerate:.6f}", event.kind, event.summary])
    return 0


if __name__ == "__main__":
    sys.exit(main())
