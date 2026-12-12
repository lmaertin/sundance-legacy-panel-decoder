import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.sundance_live_capture import (
    analyze_actions,
    analyze_segment,
    analyze_samples,
    channel_positions,
    collect_actions,
    decode_sample,
    parse_samplerate,
    profile_similarity,
    resolve_device_spec,
    write_results,
)
from scripts.sundance_live_monitor import (
    count_button_frames,
    extract_button_frames,
    run_monitor,
)
from scripts.sundance_guided_button_capture import (
    build_command,
    parse_press_times,
)


def make_framed_samples(frames):
    frame_length = 1_000
    samples = bytearray(1 + len(frames) * frame_length)
    for frame_index, bits in enumerate(frames):
        frame_start = 1 + frame_index * frame_length
        samples[frame_start] |= 0x40
        for bit_index, bit in enumerate(bits):
            edge = frame_start + 10 + bit_index * 10
            samples[edge] |= 0x80
            samples[edge + 1] &= ~0x80
            if bit == "1":
                samples[edge + 5] |= 0x10
    return bytes(samples)


class DecodeSampleTests(unittest.TestCase):
    def test_decodes_channels_in_configured_order(self):
        self.assertEqual(decode_sample(0b00000101, 3), (1, 0, 1))

    def test_rejects_more_channels_than_binary_sample_can_hold(self):
        with self.assertRaises(ValueError):
            decode_sample(0, 9)

    def test_parses_common_sigrok_sample_rate_units(self):
        self.assertEqual(parse_samplerate("1 MHz"), 1_000_000)
        self.assertEqual(parse_samplerate("250k"), 250_000)

    def test_guided_button_capture_uses_two_cues_with_preroll(self):
        self.assertEqual(parse_press_times("3,7", 10), [3.0, 7.0])

    def test_press_cues_must_be_inside_capture_and_ordered(self):
        for value in ("0,5", "3,10", "7,3", "3,3", "bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_press_times(value, 10)

    def test_guided_button_capture_command_is_time_bounded(self):
        command = build_command(
            "fx2lafw:conn=0.3",
            ["D0", "D4", "D7"],
            "24 MHz",
            10,
        )
        self.assertIn("--time", command)
        self.assertEqual(command[command.index("--time") + 1], "10000")
        self.assertIn("--driver", command)

    def test_analyzes_transition_counts_and_pulse_widths(self):
        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "samples.bin"
            raw_path.write_bytes(bytes([0, 0, 1, 1, 0, 2, 2, 0]))

            result = analyze_segment(raw_path, 0, 8, 2, 1_000)

        self.assertEqual(result["transitions"], 4)
        self.assertEqual(result["edges_per_channel"], [2, 2])
        self.assertEqual(result["pulse_width_bins"], {"0": 1, "1": 3})

    def test_analyzes_physical_d4_to_d7_bits_in_sigrok_samples(self):
        samples = bytes([0x00, 0x10, 0x30, 0x20, 0xA0, 0x00])
        result = analyze_samples(
            samples,
            4,
            1_000,
            channel_positions(["D4", "D5", "D6", "D7"]),
        )

        self.assertEqual(result["edges_per_channel"], [2, 2, 0, 2])
        self.assertEqual(result["transitions"], 5)

    def test_identical_signal_profiles_have_full_similarity(self):
        profile = {
            "edge_rates_per_second": [10.0, 5.0],
            "pulse_width_bins": {"2": 4, "3": 2},
        }
        self.assertAlmostEqual(profile_similarity(profile, profile), 1.0)

    def test_guided_sequence_records_two_second_jet_on_off_pairs(self):
        responses = ["", "", "", ""]
        capture_results = [
            subprocess.CompletedProcess([], 0, stdout=b"\x00" * 1_000, stderr=b"")
            for _ in range(4)
        ]
        with (
            tempfile.TemporaryFile() as raw_file,
            patch("builtins.input", side_effect=responses),
            patch(
                "scripts.sundance_live_capture.subprocess.run",
                side_effect=capture_results,
            ) as run_capture,
        ):
            actions = collect_actions(
                raw_file,
                ["sigrok-cli", "--driver", "fx2lafw:conn=0.3"],
                1_000,
                repeats=2,
            )

        self.assertEqual(run_capture.call_count, 4)
        self.assertTrue(
            all(call.args[0][-2:] == ["--time", "1000"] for call in run_capture.call_args_list)
        )
        self.assertEqual(
            [action["action"] for action in actions],
            ["jet1-on", "jet1-off", "jet1-on", "jet1-off"],
        )
        self.assertEqual(
            [action["end_sample"] - action["start_sample"] for action in actions],
            [1_000] * 4,
        )
        self.assertEqual(
            [
                action["reference_end_sample"] - action["reference_start_sample"]
                for action in actions
            ],
            [1_000] * 4,
        )
        self.assertEqual(
            [action["reference_start_sample"] for action in actions],
            [
                actions[1]["start_sample"],
                actions[0]["start_sample"],
                actions[3]["start_sample"],
                actions[2]["start_sample"],
            ],
        )

    def test_completed_phase_is_retained_when_later_phase_fails(self):
        actions = []
        with (
            tempfile.TemporaryFile() as raw_file,
            patch("builtins.input", side_effect=["", ""]),
            patch(
                "scripts.sundance_live_capture.subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess([], 0, stdout=b"\x00" * 1_000, stderr=b""),
                    subprocess.CompletedProcess(
                        [], 1, stdout=b"", stderr=b"No devices found"
                    ),
                ],
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "No devices found"):
                collect_actions(
                    raw_file,
                    ["sigrok-cli"],
                    1_000,
                    repeats=2,
                    actions=actions,
                )

        self.assertEqual([action["action"] for action in actions], ["jet1-on"])
        self.assertEqual(actions[0]["reference_start_sample"], None)

    def test_partial_capture_results_can_be_analyzed_and_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw_path = root / "samples.bin"
            raw_path.write_bytes(b"\x00" * 1_000)
            actions = [
                {
                    "action": "jet1-on",
                    "trial": 1,
                    "observation": "Jet 1 AUS -> EIN",
                    "start_sample": 0,
                    "end_sample": 1_000,
                    "reference_start_sample": None,
                    "reference_end_sample": None,
                }
            ]

            analyze_actions(actions, raw_path, ["D0"], 1_000)
            write_results(
                actions,
                root / "actions.csv",
                root / "analysis.json",
                ["D0"],
            )

            self.assertIn("jet1-on", (root / "actions.csv").read_text())

    def test_driver_name_resolves_to_scanned_device_identifier(self):
        with patch(
            "scripts.sundance_live_capture.subprocess.run",
            return_value=subprocess.CompletedProcess(
                [], 0, stdout="fx2lafw:conn=0.3 - Saleae Logic\n", stderr=""
            ),
        ):
            self.assertEqual(resolve_device_spec("fx2lafw"), "fx2lafw:conn=0.3")

    def test_monitor_extracts_warmer_and_cooler_candidates_from_frames(self):
        warmer = ["0"] * 96
        warmer[13] = "1"
        cooler = ["0"] * 96
        cooler[12] = "1"
        samples = make_framed_samples(["".join(warmer), "".join(cooler), "0" * 96])

        frames = extract_button_frames(
            samples, ["D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7"]
        )

        self.assertEqual(len(frames), 2)
        self.assertEqual(count_button_frames(frames), {"warmer": 1, "cooler": 1})

    def test_monitor_ignores_idle_frames(self):
        samples = make_framed_samples(["0" * 96] * 3)

        frames = extract_button_frames(samples, ["D4", "D6", "D7"])

        self.assertEqual(len(frames), 2)
        self.assertEqual(count_button_frames(frames), {"warmer": 0, "cooler": 0})

    def test_monitor_requires_physical_sync_and_data_channels(self):
        with self.assertRaisesRegex(ValueError, "include D4, D6, and D7"):
            extract_button_frames(b"", ["D0", "D1"])

    def test_monitor_repeats_bounded_24mhz_sigrok_captures_until_interrupted(self):
        args = SimpleNamespace(
            channels="D0,D1,D2,D3,D4,D5,D6,D7",
            samplerate="24 MHz",
            minimum_frames=2,
            capture_ms=250,
            release_windows=2,
            duration=None,
            device=None,
            log=None,
        )
        with (
            patch("scripts.sundance_live_monitor.shutil.which", return_value="sigrok-cli"),
            patch("scripts.sundance_live_monitor.extract_button_frames", return_value=[]),
            patch(
                "scripts.sundance_live_monitor.subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess(
                        [], 0, stdout=b"\x00" * 6_000_000, stderr=b""
                    ),
                    KeyboardInterrupt,
                ],
            ) as start_capture,
        ):
            result = run_monitor(args)

        self.assertEqual(result, 0)
        self.assertEqual(start_capture.call_count, 2)
        command = start_capture.call_args_list[0].args[0]
        self.assertIn("--time", command)
        self.assertEqual(command[command.index("--time") + 1], "250")
        self.assertEqual(command[command.index("--channels") + 1], args.channels)
        self.assertIn("samplerate=24 MHz", command)


if __name__ == "__main__":
    unittest.main()
