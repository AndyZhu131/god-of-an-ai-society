import unittest
from datetime import datetime, timezone

from .gpu_telemetry import device_metrics, parse_samples


class GpuTelemetryTests(unittest.TestCase):
    def test_parse_keeps_missing_fields_and_rejects_bad_or_duplicate_times(self):
        rows, rejected = parse_samples([
            "2026/11/26 20:25:00.000, 1199, 0, 6.74, 41\n",
            "2026/11/26 20:25:00.100, N/A, 12, [Not Supported], 42\n",
            "2026/11/26 20:25:00.100, 1199, 2, 7, 41\n",
            "NVIDIA driver message\n",
        ], -18000)
        self.assertEqual(rejected, 2)
        self.assertEqual(rows[0][0], datetime(2026, 11, 27, 1, 25, tzinfo=timezone.utc).timestamp())
        self.assertEqual(rows[0][1:], (1199, 0, 6.74, 41))
        self.assertEqual(rows[1][1:], (None, 12, None, 42))

    def test_energy_clips_boundaries_and_uses_trapezoids(self):
        samples = [(0.0, 100, 0, 10, 40), (0.1, 120, 20, 30, 42), (0.2, 140, 40, 50, 44)]
        result = device_metrics(samples, 0.05, 0.15)
        self.assertEqual(result["samples"], 1)
        self.assertAlmostEqual(result["energy"]["observed_joules"], 3)
        self.assertAlmostEqual(result["energy"]["coverage_fraction"], 1)
        self.assertAlmostEqual(result["metrics"]["power_watts"]["mean"], 30)
        self.assertAlmostEqual(result["metrics"]["power_watts"]["peak"], 40)

    def test_missing_power_and_long_gaps_are_not_integrated(self):
        samples = [(0.0, 100, 0, 10, 40), (0.1, 100, 0, None, 40), (0.2, 100, 0, 10, 40),
                   (0.9, 100, 0, 30, 40), (1.0, 100, 0, 30, 40)]
        result = device_metrics(samples, 0, 1)
        self.assertAlmostEqual(result["energy"]["observed_joules"], 3)
        self.assertAlmostEqual(result["energy"]["coverage_fraction"], 0.1)
        self.assertEqual(result["metrics"]["power_watts"]["missing_samples"], 1)
        self.assertEqual(result["gaps_over_350ms"], 1)
        self.assertIsNone(device_metrics(samples[:1], 0, 0.005)["energy"]["observed_joules"])
