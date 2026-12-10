import importlib.util
import pathlib
import unittest
from unittest import mock


MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "run-baseline.py"
SPEC = importlib.util.spec_from_file_location("run_baseline", MODULE_PATH)
run_baseline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run_baseline)


class RunBaselineTest(unittest.TestCase):

    def test_api_cpu_sums_every_instance(self):
        table = {10: (1, 100, 1024), 11: (10, 50, 0), 20: (1, 200, 2048), 30: (1, 0, 0), 40: (1, 0, 0)}
        rows = []
        writer = type("Writer", (), {"writerow": lambda self, row: rows.append(row)})()
        previous = {"api": 0, "database": 0, "k6": 0}
        with mock.patch.object(run_baseline, "proc_table", return_value=table),                 mock.patch.object(run_baseline.os, "sysconf", return_value=100, create=True):
            run_baseline.sample_resources(40, [10, 20], 30, writer, previous, 0.0, 1)
        api = next(row for row in rows if row["group"] == "api")
        self.assertEqual(3, api["processCount"])
        self.assertEqual(350, previous["api"])
        self.assertEqual(3.0, api["summedRssMiB"])

    def test_api_pid_accepts_one_value_per_instance(self):
        _parser, args = run_baseline.parse_args(["--api-pid", "11", "22"])
        self.assertEqual([11, 22], args.api_pid)
        _parser, args = run_baseline.parse_args(["--api-pid", "11"])
        self.assertEqual([11], args.api_pid)

    def test_parse_args_accepts_overlap_scenario(self):
        _parser, args = run_baseline.parse_args(["--scenario", "overlap", "--levels", "25", "50"])
        self.assertEqual("overlap", args.scenario)
        self.assertEqual([25, 50], args.levels)

    def test_resolve_duration_seconds_defaults_by_scenario(self):
        self.assertEqual(60, run_baseline.resolve_duration_seconds("overlap", {}))
        for scenario in ("movie-read", "booking", "hot-showtime", "overload"):
            self.assertEqual(120, run_baseline.resolve_duration_seconds(scenario, {}), scenario)
        for scenario in ("contention", "stress-read", "overload-spike"):
            self.assertIsNone(run_baseline.resolve_duration_seconds(scenario, {}), scenario)

    def test_bookings_read_scenarios_share_a_script_and_differ_by_target(self):
        for scenario, target in (("bookings-read", "user"), ("admin-bookings-read", "admin")):
            _parser, args = run_baseline.parse_args(["--scenario", scenario, "--levels", "50"])
            self.assertEqual(scenario, args.scenario)
            self.assertEqual(120, run_baseline.resolve_duration_seconds(scenario, {}))
            self.assertIn(scenario, run_baseline.WARMUP_SCENARIOS)
            script = run_baseline.SCRIPT_FILES.get(scenario, f"{scenario}.js")
            self.assertTrue((MODULE_PATH.parent / script).is_file(), script)
            env = run_baseline.build_k6_env(
                {"TARGET": "stale"}, scenario, 50, 30, 120, "deadbeef", pathlib.Path("summary.json"))
            self.assertEqual((target, "50", "120"), (env["TARGET"], env["VUS"], env["DURATION_SECONDS"]))

    def test_resolve_duration_seconds_respects_env_override_and_rejects_invalid(self):
        self.assertEqual(15, run_baseline.resolve_duration_seconds("overlap", {"DURATION_SECONDS": "15"}))
        self.assertEqual(45, run_baseline.resolve_duration_seconds("booking", {"DURATION_SECONDS": "45"}))
        for bad in ("0", "-5", "abc"):
            with self.assertRaises(ValueError):
                run_baseline.resolve_duration_seconds("overlap", {"DURATION_SECONDS": bad})

    def test_build_k6_env_sets_continuous_duration_for_overlap_and_omits_for_contention(self):
        overlap_env = run_baseline.build_k6_env(
            {},
            "overlap",
            25,
            0,
            60,
            "deadbeef",
            pathlib.Path("summary.json"),
        )
        self.assertEqual("25", overlap_env["VUS"])
        self.assertEqual("0", overlap_env["WARMUP_SECONDS"])
        self.assertEqual("60", overlap_env["DURATION_SECONDS"])

        contention_env = run_baseline.build_k6_env(
            {"DURATION_SECONDS": "1"},
            "contention",
            10,
            0,
            None,
            "deadbeef",
            pathlib.Path("summary.json"),
            contention_index=3,
        )
        self.assertEqual("10", contention_env["VUS"])
        self.assertEqual("3", contention_env["CONTENTION_RUN_INDEX"])
        self.assertNotIn("DURATION_SECONDS", contention_env)


if __name__ == "__main__":
    unittest.main()

