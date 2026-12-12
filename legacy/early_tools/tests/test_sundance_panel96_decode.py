import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.sundance_panel96_decode import (
    BUTTON_BITS,
    Frame,
    calibrate,
    channel_bit_positions,
    decode_display,
    decode_keys,
    extract_frames,
    find_rising_edges,
    load_capture,
    metadata_channels,
    metadata_samplerate,
    select_phase_stream,
)

D4, D5, D6, D7 = 0x10, 0x20, 0x40, 0x80
CLOCK_PERIOD = 24
SAMPLE_OFFSET = 12
FRAME_LEN = 100 + 96 * CLOCK_PERIOD + 200


def make_panel96_samples(miso_frames, mosi_frames):
    """Synthetic Panel96 signal: D6 latch, 96 D7 clocks, data stable at +12."""
    samples = bytearray((len(miso_frames) + 1) * FRAME_LEN)
    for frame_index in range(len(miso_frames) + 1):
        base = frame_index * FRAME_LEN
        samples[base + 1] |= D6  # rising latch edge at base; low again after
        if frame_index == len(miso_frames):
            break
        for bit_index in range(96):
            rise = base + 100 + bit_index * CLOCK_PERIOD
            for pos in range(rise, rise + CLOCK_PERIOD):
                if pos < rise + 12:
                    samples[pos] |= D7
                bit_pos = 95 - bit_index
                if (miso_frames[frame_index] >> bit_pos) & 1:
                    samples[pos] |= D4
                if (mosi_frames[frame_index] >> bit_pos) & 1:
                    samples[pos] |= D5
    return bytes(samples)


def frame_value(data_bytes):
    return int.from_bytes(data_bytes, "big")


class Panel96DecodeTests(unittest.TestCase):
    def test_extract_frames_recovers_miso_and_mosi(self):
        miso = frame_value(bytes([0b00100000, 0x00, 0x11, 0x22, 0x33, 0x44,
                                  0x55, 0x66, 0x77, 0x88, 0x99, 0xAA]))
        mosi = frame_value(bytes([0xFF, 0xFF, 0x01, 0x02, 0x03, 0x04,
                                  0x05, 0x06, 0x07, 0x08, 0x09, 0x0A]))
        samples = make_panel96_samples([miso, miso], [mosi, mosi])
        sync = find_rising_edges(samples, 6)
        clock = find_rising_edges(samples, 7)
        self.assertEqual(len(sync), 3)
        self.assertEqual(len(clock), 2 * 96)
        frames_miso, skipped = extract_frames(samples, sync, clock, 4, SAMPLE_OFFSET)
        frames_mosi, _ = extract_frames(samples, sync, clock, 5, SAMPLE_OFFSET)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(frames_miso), 2)
        self.assertEqual(int.from_bytes(frames_miso[0].data, "big"), miso)
        self.assertEqual(int.from_bytes(frames_mosi[0].data, "big"), mosi)

    def test_decode_keys_finds_warmer_press(self):
        pressed = 1 << (95 - BUTTON_BITS["warmer"])
        miso = [0, 0, pressed, pressed, pressed, 0, 0]
        mosi = [0] * len(miso)
        samples = make_panel96_samples(miso, mosi)
        sync = find_rising_edges(samples, 6)
        clock = find_rising_edges(samples, 7)
        frames, _ = extract_frames(samples, sync, clock, 4, SAMPLE_OFFSET)
        events = decode_keys(frames, min_frames=2)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].details["button"], "warmer")
        self.assertEqual(events[0].details["press_frames"], 3)
        self.assertEqual(events[0].sample, frames[2].start_sample)

    def test_decode_keys_ignores_shorter_than_min_frames(self):
        pressed = 1 << (95 - BUTTON_BITS["cooler"])
        samples = make_panel96_samples([0, pressed, 0, 0], [0, 0, 0, 0])
        sync = find_rising_edges(samples, 6)
        clock = find_rising_edges(samples, 7)
        frames, _ = extract_frames(samples, sync, clock, 4, SAMPLE_OFFSET)
        self.assertEqual(decode_keys(frames, min_frames=2), [])

    def test_phase_stream_tolerates_slips(self):
        phase_a = frame_value(bytes([0xFF, 0xFF, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9]))
        phase_b = frame_value(bytes([0xFF, 0xFF, 0xFE, 0xFE, 0xFD, 0xFC,
                                     0xFB, 0xFA, 0xF9, 0xF8, 0xF7, 0xF6]))
        # strict alternation with a one-frame slip (b, b) in the middle
        sequence = [phase_a, phase_b, phase_a, phase_b, phase_b,
                    phase_a, phase_b, phase_a]
        frames = [Frame(i * FRAME_LEN, value.to_bytes(12, "big"))
                  for i, value in enumerate(sequence)]
        stream = select_phase_stream(frames)
        self.assertEqual(len(stream), 4)
        self.assertTrue(all(f.data == phase_a.to_bytes(12, "big") for f in stream))

    def test_decode_display_reports_changed_bytes(self):
        base = bytes([0xFF, 0xFF, 1, 2, 3, 4, 5, 6, 7, 8, 0xF2, 0x01])
        changed = bytes([0xFF, 0xFF, 1, 2, 3, 4, 5, 6, 7, 8, 0x80, 0x01])
        frames = [Frame(i * FRAME_LEN, value)
                  for i, value in enumerate([base, base, changed, changed])]
        events = decode_display(frames)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1].details["changed_bytes"],
                         [{"byte": 10, "from": "F2", "to": "80"}])

    def test_load_capture_reads_sr_with_chunks_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rec.sr"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("version", "2")
                archive.writestr("metadata.json", json.dumps({
                    "samplerate": "24 MHz",
                    "channels": ["D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7"],
                }))
                archive.writestr("logic-1-1", b"\x01\x02")
                archive.writestr("logic-1-2", b"\x03\x04")
            samples, metadata = load_capture(path)
            self.assertEqual(bytes(samples), b"\x01\x02\x03\x04")
            self.assertEqual(metadata_samplerate(metadata), 24_000_000)
            self.assertEqual(metadata_channels(metadata)[0], "D0")

    def test_channel_bit_positions_follow_device_order(self):
        positions = channel_bit_positions(["D5", "D4", "D7", "D6"])
        self.assertEqual(positions, {"D4": 0, "D5": 1, "D6": 2, "D7": 3})

    def test_calibrate_reports_flipped_segment_bit(self):
        # byte 3 (index 1 in segments 2..11) bit 1 turns ON (1->0) after
        base = bytearray([0xFF, 0xFF, 1, 0xFF, 3, 4, 5, 6, 7, 8, 9, 10])
        toggled = bytearray(base)
        toggled[3] = 0xFD  # byte 3, bit 1 -> 0 (segment on, active-low)
        sr = 24_000_000
        frames = []
        for i in range(200):
            value = bytes(base) if i < 100 else bytes(toggled)
            frames.append(Frame(int(i * 0.008 * sr), value))
        out = calibrate(frames, before=0.1, after=0.9, samplerate=sr, settle_s=0.5)
        self.assertIn("Byte  3 Bit 1", out)
        self.assertIn("Segment AN", out)

    def test_calibrate_reports_no_change(self):
        base = bytes([0xFF, 0xFF, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        sr = 24_000_000
        frames = [Frame(int(i * 0.008 * sr), base) for i in range(200)]
        out = calibrate(frames, before=0.1, after=0.9, samplerate=sr, settle_s=0.5)
        self.assertIn("Keine Segment-Änderung", out)


if __name__ == "__main__":
    unittest.main()
