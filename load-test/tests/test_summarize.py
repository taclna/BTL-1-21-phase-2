import csv
import importlib.util
import json
import pathlib
import tempfile
import unittest

MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "summarize.py"
SPEC = importlib.util.spec_from_file_location("summarize", MODULE_PATH)
summarize = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(summarize)


def k6_summary(throughput=None, read_p95=10, booking_p95=20, *, count=None, rate=None, technical=0.0,
               unexpected=0, checks=1.0, counters=None, thresholds=None, metadata=None):
    """A k6 handleSummary document as written by load-test/lib/common.js."""
    count = count if count is not None else (throughput or 0) * 120
    metrics = {
        "measured_requests": {"type": "counter", "values": {"count": count, "rate": rate if rate is not None else 1}},
        "measured_read_latency": {"type": "trend", "values": {"med": read_p95 / 2, "p(95)": read_p95, "p(99)": read_p95 * 2}},
        "measured_booking_latency": {"type": "trend", "values": {"med": 1, "p(95)": booking_p95, "p(99)": booking_p95 * 2}},
        "measured_technical_error": {"type": "rate", "values": {"rate": technical}},
        "measured_business_error": {"type": "rate", "values": {"rate": 0.0}},
        "measured_unexpected": {"type": "counter", "values": {"count": unexpected}},
        "checks": {"type": "rate", "values": {"rate": checks}},
        "http_reqs": {"type": "counter", "values": {"count": 1, "rate": 1}},
    }
    for name, value in (counters or {}).items():
        metrics[name] = {"type": "counter", "values": {"count": value, "rate": 0}}
    for name, results in (thresholds or {}).items():
        metrics.setdefault(name, {"type": "counter", "values": {"count": 0}})["thresholds"] = results
    meta = {"measuredThroughput": throughput}
    meta.update(metadata or {})
    return {"metadata": meta, "summary": {"metrics": metrics}}


class Harness:
    """Writes evidence exactly where run-matrix.py and run-baseline.py put it.

    <root>/load-test/results/matrix-<time>/matrix.json   (manifest; resultDirectory is relative to <root>)
    <root>/load-test/results/matrix-<time>/<ref>/api.log
    <root>/load-test/results/<time>/environment.json and <scenario>-<vus>vu-run<n>.json  (next to matrix-*)
    """

    def __init__(self, root):
        self.root = pathlib.Path(root)
        self.results = self.root / "load-test" / "results"
        self.results.mkdir(parents=True)
        self.counter = 0

    def result_dir(self, app_ref, scenario, measure_seconds="one iteration per VU"):
        self.counter += 1
        directory = self.results / f"20261208-0{self.counter:05d}"
        directory.mkdir()
        (directory / "environment.json").write_text(json.dumps({
            "appRef": app_ref, "appGitCommit": f"{self.counter:040d}", "scenario": scenario,
            "measureSeconds": measure_seconds,
        }), encoding="utf-8")
        return directory

    @staticmethod
    def run(directory, name, document, deadlocks=None, resources=None):
        (directory / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
        # Side files share the prefix and must never be read as run summaries.
        (directory / f"{name}-raw.json").write_text("{}", encoding="utf-8")
        if deadlocks is not None:
            (directory / f"{name}-deadlocks.json").write_text(json.dumps({"delta": deadlocks}), encoding="utf-8")
        if resources:
            with (directory / f"{name}-resources.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["timestampUtc", "group", "available", "processCount", "cpuPercentMachine", "summedRssMiB"])
                writer.writerows(resources)

    def matrix(self, name, entries):
        """entries: list of (app_ref, result directory or None, status, error)."""
        matrix_dir = self.results / name
        applications = []
        for app_ref, directory, status, error in entries:
            (matrix_dir / app_ref.replace("/", "-")).mkdir(parents=True, exist_ok=True)
            entry = {"appRef": app_ref, "appGitCommit": "c", "status": status,
                     "resultDirectory": directory and directory.relative_to(self.root).as_posix()}
            if error:
                entry["error"] = error
            applications.append(entry)
        matrix_dir.mkdir(parents=True, exist_ok=True)
        (matrix_dir / "matrix.json").write_text(json.dumps({"applications": applications}), encoding="utf-8")
        return matrix_dir

    def session(self, name, variants, scenario="booking", vus=50, measure_seconds=120):
        """variants: {app_ref: [summary documents, one per run]} measured in one run-matrix session."""
        entries = []
        for app_ref, documents in variants.items():
            directory = self.result_dir(app_ref, scenario, measure_seconds)
            for repeat, document in enumerate(documents, start=1):
                self.run(directory, f"{scenario}-{vus}vu-run{repeat}", document)
            entries.append((app_ref, directory, "completed", None))
        return self.matrix(name, entries)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def runs_of(*pairs):
    return [k6_summary(throughput, p95) for throughput, p95 in pairs]


class SummarizeTest(unittest.TestCase):

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.harness = Harness(self.temporary.name)
        self.out = pathlib.Path(self.temporary.name) / "out"

    def tearDown(self):
        self.temporary.cleanup()

    def summarize(self, *inputs, **options):
        argv = [str(path) for path in (inputs or [self.harness.results])] + ["--out", str(self.out), "--no-charts"]
        for key, value in options.items():
            flag = "--" + key.replace("_", "-")
            argv += [flag] if value is True else [flag, str(value)]
        summarize.main(argv)
        return {path.stem: read_csv(path) for path in self.out.glob("*.csv")}

    def verdicts(self, output, metric="throughput_rps"):
        return [(row["session"], row["candidate_ref"], row["vus"], row["verdict"])
                for row in output["comparison"] if row["metric"] == metric]

    # ---- P1: matrix layout ------------------------------------------------------------------------

    def test_matrix_folder_finds_result_directories_next_to_it(self):
        matrix = self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10), (110, 30), (90, 20)),
            "phase-2-cache": runs_of((200, 5), (210, 6), (190, 7)),
        })

        output = self.summarize(matrix)

        self.assertEqual(6, len(output["runs"]))
        self.assertEqual({"matrix-20261208-010000"}, {row["session"] for row in output["runs"]})
        self.assertEqual([("matrix-20261208-010000", "phase-2-cache", "50", "better")], self.verdicts(output))

    def test_matrix_json_file_and_copied_evidence_also_work(self):
        matrix = self.harness.session("matrix-20261208-010000", {"phase-1-baseline": runs_of((100, 10))})
        copied = pathlib.Path(self.temporary.name) / "evidence"
        copied.mkdir()
        for folder in (matrix, *[d for d in self.harness.results.iterdir() if d.name.startswith("2026")]):
            target = copied / folder.name
            target.mkdir()
            for item in folder.iterdir():
                if item.is_file():
                    (target / item.name).write_bytes(item.read_bytes())

        output = self.summarize(copied / matrix.name / "matrix.json")

        self.assertEqual(1, len(output["runs"]))

    def test_failed_matrix_entry_is_reported_not_dropped_silently(self):
        baseline = self.harness.result_dir("phase-1-baseline", "contention")
        self.harness.run(baseline, "contention-25vu-run1",
                         k6_summary(1, counters={"booking_winners": 1, "expected_seat_conflicts": 24}))
        self.harness.matrix("matrix-20261208-010000", [
            ("phase-1-baseline", baseline, "completed", None),
            ("phase-2-share-lock", None, "failed", "Command ... returned non-zero exit status 99."),
        ])

        self.summarize(self.harness.results / "matrix-20261208-010000")

        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("## Phiên bản đo không hoàn tất", report)
        self.assertIn("`phase-2-share-lock` | failed | Command ... returned non-zero exit status 99.", report)

    # ---- P1: correctness before speed --------------------------------------------------------------

    def test_double_booking_is_rejected_even_when_twice_as_fast(self):
        def contention(rate, winners):
            return k6_summary(count=25, rate=rate, counters={
                "booking_winners": winners, "expected_seat_conflicts": 25 - winners,
                "unexpected_contention_outcomes": 0})

        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": [contention(10, 1)] * 3,
            "phase-2-share-lock": [contention(20, 2), contention(21, 2), contention(19, 2)],
        }, scenario="contention", vus=25, measure_seconds="one iteration per VU")

        output = self.summarize()

        verdicts = {row["metric"]: row["verdict"] for row in output["comparison"]}
        self.assertEqual("rejected: correctness", verdicts["throughput_rps"])
        cand = next(row for row in output["summary"] if row["app_ref"] == "phase-2-share-lock")
        self.assertIn("booking_winners=2 (expected 1)", cand["correctness_issue"])
        self.assertEqual("20", cand["throughput_rps_median"], "speed numbers stay available for reference")
        base = next(row for row in output["summary"] if row["app_ref"] == "phase-1-baseline")
        self.assertEqual("", base["correctness_issue"])
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("`phase-2-share-lock`: run1: booking_winners=2 (expected 1)", report)

    def test_contention_with_a_missing_seat_conflict_is_rejected(self):
        # One VU never got an answer (e.g. interrupted by maxDuration): 1 winner + 23 conflicts out of 25,
        # no unexpected outcome recorded. H0 requires exactly 1 winner and N-1 conflicts.
        def contention(rate, conflicts):
            return k6_summary(count=25, rate=rate, counters={
                "booking_winners": 1, "expected_seat_conflicts": conflicts, "unexpected_contention_outcomes": 0})

        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": [contention(10, 24), contention(10.1, 24), contention(9.9, 24)],
            "phase-2-share-lock": [contention(5, 23), contention(5.1, 24), contention(4.9, 24)],
        }, scenario="contention", vus=25, measure_seconds="one iteration per VU")

        output = self.summarize()

        verdicts = {row["metric"]: row["verdict"] for row in output["comparison"]}
        self.assertEqual("rejected: correctness", verdicts["throughput_rps"])
        cand = next(row for row in output["summary"] if row["app_ref"] == "phase-2-share-lock")
        self.assertIn("run1: seat_conflicts=23 (expected 24)", cand["correctness_issue"])
        base = next(row for row in output["summary"] if row["app_ref"] == "phase-1-baseline")
        self.assertEqual("", base["correctness_issue"])

    def test_throughput_on_different_bases_is_not_compared(self):
        # Same 6000 requests: one side divides by the whole k6 run, the other by a 60 s measure window.
        for app_ref, seconds, rate in (("phase-1-baseline", "one iteration per VU", 50), ("phase-2-seat-lock", 60, 50)):
            directory = self.harness.result_dir(app_ref, "overlap", seconds)
            for repeat in (1, 2, 3):
                self.harness.run(directory, f"overlap-25vu-run{repeat}", k6_summary(count=6000, rate=rate + repeat / 100))
        directories = sorted(d for d in self.harness.results.iterdir() if d.name.startswith("2026"))
        self.harness.matrix("matrix-20261208-010000", [
            ("phase-1-baseline", directories[0], "completed", None),
            ("phase-2-seat-lock", directories[1], "completed", None)])

        output = self.summarize()

        self.assertEqual([("matrix-20261208-010000", "phase-2-seat-lock", "25", "not comparable: throughput basis differs")],
                         self.verdicts(output))
        bases = {row["app_ref"]: row["throughput_basis"] for row in output["runs"]}
        self.assertEqual("whole k6 run incl. setup and teardown", bases["phase-1-baseline"])
        self.assertEqual("measure window (environment.json)", bases["phase-2-seat-lock"])
        self.assertEqual({"50.02", "100"}, {row["throughput_rps_median"] for row in output["summary"]},
                         "each side keeps its own number")

    def test_measure_window_from_environment_or_k6_metadata_is_the_same_basis(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10), (110, 30), (90, 20)),
            "phase-2-cache": [k6_summary(None, 5, count=24000 + i, metadata={"measuredThroughput": None})
                              for i in (0, 1200, -1200)],
        })

        output = self.summarize()

        self.assertEqual("better", self.verdicts(output)[0][3])
        self.assertEqual({"measure window (k6 metadata)", "measure window (environment.json)"},
                         {row["throughput_basis"] for row in output["runs"]})

    def test_independent_manifests_with_the_same_name_are_separate_sessions(self):
        roots = []
        for folder, app_ref, p95 in (("kaggle-1", "phase-1-baseline", 100), ("kaggle-2", "phase-2-cache", 10)):
            harness = Harness(pathlib.Path(self.temporary.name) / folder)
            harness.session("matrix-20261203-080000", {app_ref: runs_of((50, p95), (50, p95 + 1), (50, p95 + 2))})
            roots.append(harness.results)

        output = self.summarize(*roots)

        self.assertEqual([], output["comparison"])
        sessions = {row["app_ref"]: row["session"] for row in output["runs"]}
        self.assertNotEqual(sessions["phase-1-baseline"], sessions["phase-2-cache"])
        self.assertTrue(all(session.endswith("matrix-20261203-080000") for session in sessions.values()))
        self.assertIn("kaggle-1", sessions["phase-1-baseline"], "label names the folder that tells them apart")

    def test_standalone_runs_with_the_same_folder_name_are_separate_sessions(self):
        for folder, app_ref in (("a", "phase-1-baseline"), ("b", "phase-2-cache")):
            directory = pathlib.Path(self.temporary.name) / folder / "20261203-080000"
            directory.mkdir(parents=True)
            (directory / "environment.json").write_text(json.dumps(
                {"appRef": app_ref, "measureSeconds": 120}), encoding="utf-8")
            self.harness.run(directory, "booking-50vu-run1", k6_summary(50))

        output = self.summarize(pathlib.Path(self.temporary.name) / "a", pathlib.Path(self.temporary.name) / "b")

        self.assertEqual(2, len({row["session"] for row in output["runs"]}))

    def test_violation_counters_deadlocks_and_checks_are_flagged(self):
        directory = self.harness.result_dir("phase-2-share-lock", "overlap", 60)
        self.harness.run(directory, "overlap-25vu-run1", k6_summary(count=600), deadlocks=2)
        self.harness.run(directory, "overlap-25vu-run2", k6_summary(count=600, counters={"overlap_server_errors": 3}), deadlocks=0)
        self.harness.run(directory, "overlap-50vu-run1", k6_summary(count=600, unexpected=4, checks=0.9), deadlocks=0)

        output = self.summarize()

        issues = {row["vus"]: row["correctness_issue"] for row in output["summary"]}
        self.assertEqual("run1: deadlocks; run2: overlap_server_errors=3", issues["25"])
        self.assertEqual("run1: unexpected statuses; run1: failed checks", issues["50"])

    def test_baseline_with_correctness_issue_blocks_the_verdict(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": [k6_summary(100, unexpected=1)] * 3,
            "phase-2-cache": [k6_summary(200)] * 3,
        })

        output = self.summarize()

        self.assertEqual("baseline invalid: correctness", self.verdicts(output)[0][3])

    def test_failed_latency_threshold_is_recorded_but_is_not_a_correctness_issue(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": [k6_summary(100, thresholds={"measured_read_latency": {"p(95)<500": {"ok": False}}})] * 3,
        })

        row = self.summarize()["runs"][0]

        self.assertEqual("measured_read_latency: p(95)<500", row["failed_thresholds"])
        self.assertEqual("", row["correctness_issue"])

    # ---- P1: compare only within one session and fail on a wrong baseline --------------------------

    def test_variants_from_different_sessions_are_never_compared_or_pooled(self):
        self.harness.session("matrix-20261208-010000", {"phase-1-baseline": runs_of((100, 10), (100, 11), (100, 12))})
        self.harness.session("matrix-20261209-010000", {
            "phase-1-baseline": runs_of((80, 10), (80, 11), (80, 12)),
            "phase-2-cache": runs_of((200, 5), (200, 6), (200, 7)),
        })
        self.harness.session("matrix-20261210-010000", {"phase-2-share-lock": runs_of((300, 5), (300, 6), (300, 7))})

        output = self.summarize()

        groups = {(row["session"], row["app_ref"]): row for row in output["summary"]}
        self.assertEqual("3", groups[("matrix-20261208-010000", "phase-1-baseline")]["runs"])
        self.assertEqual("3", groups[("matrix-20261209-010000", "phase-1-baseline")]["runs"])
        self.assertEqual([("matrix-20261209-010000", "phase-2-cache", "50", "better")], self.verdicts(output))
        comparison = next(row for row in output["comparison"] if row["metric"] == "throughput_rps")
        self.assertEqual("80", comparison["baseline_median"], "baseline comes from the same session")
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("Phiên không có baseline nên không so sánh: `matrix-20261210-010000`", report)

    def test_mistyped_baseline_stops_with_the_valid_refs(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10)), "phase-2-cache": runs_of((200, 5)),
        })

        with self.assertRaises(SystemExit) as failure:
            self.summarize(baseline="phase-1-basline")

        self.assertIn("baseline 'phase-1-basline' is not in the results", str(failure.exception))
        self.assertIn("phase-1-baseline, phase-2-cache", str(failure.exception))

    def test_results_without_the_default_baseline_are_summarized_without_comparison(self):
        self.harness.session("matrix-20261208-010000", {"phase-2-share-lock": runs_of((100, 10))})

        output = self.summarize()

        self.assertEqual(1, len(output["summary"]))
        self.assertEqual([], output["comparison"])

    def test_standalone_runs_are_separate_sessions_unless_combined_explicitly(self):
        for app_ref, throughput in (("phase-1-baseline", 100), ("phase-2-cache", 200)):
            directory = self.harness.result_dir(app_ref, "booking", 120)
            for repeat in (1, 2, 3):
                self.harness.run(directory, f"booking-50vu-run{repeat}", k6_summary(throughput + repeat))

        self.assertEqual([], self.summarize()["comparison"])
        self.assertEqual([("combined", "phase-2-cache", "50", "better")],
                         self.verdicts(self.summarize(same_session=True)))
        self.assertIn("--same-session", (self.out / "report.md").read_text(encoding="utf-8"))

    # ---- P2: throughput over the measurement window ---------------------------------------------

    def test_throughput_divides_by_the_measure_window_when_known(self):
        directory = self.harness.result_dir("phase-1-baseline", "overlap", 60)
        # 7636 requests in a 60 s window; k6's own rate also counts setup and teardown time.
        self.harness.run(directory, "overlap-25vu-run1", k6_summary(
            count=7636, rate=111.68, counters={"overlap_success_bookings": 1200}))

        row = self.summarize()["runs"][0]

        self.assertEqual("127.2667", row["throughput_rps"])
        self.assertEqual("measure window (environment.json)", row["throughput_basis"])
        self.assertEqual("20", row["bookings_per_s"])

    def test_unknown_window_falls_back_to_k6_rate_and_says_so(self):
        directory = self.harness.result_dir("phase-1-baseline", "overlap")
        self.harness.run(directory, "overlap-25vu-run1", k6_summary(count=7636, rate=111.68))

        self.summarize()
        row = read_csv(self.out / "runs.csv")[0]

        self.assertEqual("111.68", row["throughput_rps"])
        self.assertEqual("whole k6 run incl. setup and teardown", row["throughput_basis"])
        self.assertIn("gồm cả setup và teardown", (self.out / "report.md").read_text(encoding="utf-8"))

    # ---- general behaviour ------------------------------------------------------------------------

    def test_median_and_range_without_pooling_runs(self):
        self.harness.session("matrix-20261208-010000", {"phase-1-baseline": runs_of((100, 10), (110, 30), (90, 20))})

        base = self.summarize()["summary"][0]

        self.assertEqual(("3", "100", "90", "110", "20"), (base["runs"], base["throughput_rps_median"],
                         base["throughput_rps_min"], base["throughput_rps_max"], base["read_p95_ms_median"]))

    def test_gap_inside_either_range_is_not_a_difference_and_worse_is_reported(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10), (101, 11), (99, 12)),
            "phase-2-cache": runs_of((95, 40), (115, 41), (135, 42)),
        })

        output = self.summarize()

        self.assertEqual("no clear difference", self.verdicts(output)[0][3])
        self.assertEqual("worse", self.verdicts(output, "read_p95_ms")[0][3])

    def test_too_few_runs_never_gets_a_verdict(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10)), "phase-2-cache": runs_of((300, 1)),
        })

        self.assertEqual("not enough runs (need 3)", self.verdicts(self.summarize())[0][3])

    def test_scenario_counters_and_resources_are_kept(self):
        directory = self.harness.result_dir("phase-1-baseline", "contention")
        self.harness.run(directory, "contention-10vu-run1",
                         k6_summary(count=10, counters={"booking_winners": 1, "expected_seat_conflicts": 9}),
                         resources=[["t1", "api", "True", "1", "0", "300"], ["t2", "api", "True", "1", "40", "320"],
                                    ["t3", "api", "True", "1", "60", "310"], ["t1", "database", "False", "0", "0", "0"]])

        row = self.summarize()["runs"][0]

        self.assertEqual(("1", "9", "50", "320", ""), (row["count_booking_winners"], row["count_expected_seat_conflicts"],
                         row["cpu_api_avg_pct"], row["rss_api_max_mib"], row["cpu_database_avg_pct"]))

    def test_stress_read_stages_and_max_sustainable_rate(self):
        directory = self.harness.result_dir("phase-1-baseline", "stress-read", "STAGES x STAGE_SECONDS plus ramps")
        document = k6_summary(metadata={"maxSustainableRate": 1000})
        document["stages"] = [
            {"targetRate": 500, "achievedRate": 499.5, "p95Ms": 12, "missingRate": 0.001, "sustainable": True},
            {"targetRate": 1000, "achievedRate": 990, "p95Ms": 180, "missingRate": 0.01, "sustainable": True},
            {"targetRate": 1500, "achievedRate": 1100, "p95Ms": 900, "missingRate": 0.26, "sustainable": False},
        ]
        self.harness.run(directory, "stress-read-run1", document)

        output = self.summarize()

        self.assertEqual(("", "1000"), (output["runs"][0]["vus"], output["runs"][0]["max_sustainable_rate"]))
        self.assertEqual(["500", "1000", "1500"], [row["target_rate"] for row in output["stages"]])

    def test_report_lists_groups_and_verdicts(self):
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10), (110, 30), (90, 20)),
            "phase-2-cache": runs_of((200, 5), (210, 6), (190, 7)),
        })
        self.summarize()

        report = (self.out / "report.md").read_text(encoding="utf-8")

        self.assertIn("| `matrix-20261208-010000` | `phase-1-baseline` | booking | 50 | 3 | 100 (90–110) | 20 (10–30) | 20 | 0 | ok |", report)
        self.assertIn("| `matrix-20261208-010000` | `phase-2-cache` | booking | 50 | Throughput (req/s) | 100 | 200 | +100.0% | better |", report)

    def test_charts_are_drawn_when_matplotlib_is_available(self):
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib not installed")
        self.harness.session("matrix-20261208-010000", {
            "phase-1-baseline": runs_of((100, 10)) * 3, "phase-2-cache": runs_of((200, 5)) * 3,
        })

        summarize.main([str(self.harness.results), "--out", str(self.out)])

        chart = "chart-matrix-20261208-010000-booking-throughput_rps.png"
        self.assertTrue((self.out / chart).exists())
        self.assertIn(chart, (self.out / "report.md").read_text(encoding="utf-8"))

    def test_empty_input_fails_with_a_clear_message(self):
        with self.assertRaises(SystemExit) as failure:
            summarize.main([str(self.harness.results), "--out", str(self.out)])
        self.assertIn("no k6 run summaries found", str(failure.exception))


if __name__ == "__main__":
    unittest.main()
