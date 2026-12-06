import csv
import datetime as dt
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


def hot_showtime(rate, achieved, post_p95=100, *, halves=(90, 110), sustainable=True, conflicts=0,
                 count=None, technical=0.0, unexpected=0):
    """An S2 document as written by hot-showtime.js (metadata, result, summary)."""
    document = k6_summary(count=count if count is not None else achieved * 240, booking_p95=post_p95,
                          technical=technical, unexpected=unexpected,
                          counters={"hot_iterations": rate * 120, "hot_bookings_created": achieved * 120,
                                    "hot_seat_conflicts": conflicts})
    document["metadata"] = {"script": "hot-showtime", "targetRate": rate, "durationSeconds": 120}
    document["result"] = {
        "targetRate": rate, "achievedRate": achieved, "bookingsCreated": achieved * 120,
        "droppedIterations": 0, "missingRate": max(0, 1 - achieved / rate), "postP95Ms": post_p95,
        "postP95FirstHalfMs": halves[0], "postP95SecondHalfMs": halves[1], "cancelP95Ms": 50,
        "seatConflicts": conflicts, "technicalErrorRate": technical, "unexpectedStatuses": unexpected,
        "sustainable": sustainable,
    }
    return document


def overload_window(window, target, seconds, goodput, rejected=0.0, failed=0.0, p95=30.0):
    return {"window": window, "targetRate": target, "seconds": seconds, "offeredRate": target, "goodput": goodput,
            "rejectedRate": rejected, "failedRate": failed, "missingRate": 0,
            "acceptedP50Ms": p95 / 3, "acceptedP95Ms": p95, "acceptedP99Ms": p95 * 2}


def overload(windows, *, profile="steady", recovery=None, technical=0.0, unexpected=0, count=180000, metadata=None):
    """An S6 document as written by overload.js; 429 is expected, so it is never unexpected."""
    document = k6_summary(count=count, technical=technical, unexpected=unexpected, read_p95=5)
    document["metadata"] = {"script": "overload", "profile": profile, "warmupSeconds": 30, **(metadata or {})}
    document["result"] = {"profile": profile, "windows": windows, "droppedIterations": 0}
    if profile == "spike":
        document["result"].update({"recoveryLimitMs": 60, "recoverySeconds": recovery,
                                   "recoveredWithinRun": recovery is not None})
    return document


def spike_windows(spike_goodput, spike_p95, after_p95):
    """before 60 s, spike 60 s, then twelve 10 s windows after the spike."""
    rows = [overload_window("before", 500, 60, 500, p95=30), overload_window("spike", 2000, 60, spike_goodput, p95=spike_p95)]
    rows += [overload_window(f"after-{index * 10}", 500, 10, 500, p95=p95) for index, p95 in enumerate(after_p95)]
    return rows


def iso(moment):
    return moment.isoformat()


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

    def measured(self, scenario, variants, measure_seconds=120, matrix="matrix-20261208-010000"):
        """variants: {app_ref: {level: [documents]}}; level is '25rps', '50vu' or '' as run-baseline.py names runs."""
        entries = []
        for app_ref, levels in variants.items():
            directory = self.harness.result_dir(app_ref, scenario, measure_seconds)
            for level, documents in levels.items():
                prefix = f"{scenario}-{level}" if level else scenario
                for repeat, document in enumerate(documents, start=1):
                    self.harness.run(directory, f"{prefix}-run{repeat}", document)
            entries.append((app_ref, directory, "completed", None))
        return self.harness.matrix(matrix, entries)

    def comparison(self, output, metric):
        return {(row["candidate_ref"], row["rate"]): row for row in output["comparison"] if row["metric"] == metric}

    # ---- S2 hot-showtime and S6 overload (PR #18 scripts) ------------------------------------------

    def test_rate_named_runs_keep_their_scenario_and_group_by_rate(self):
        self.measured("hot-showtime", {"phase-1-baseline": {
            "25rps": [hot_showtime(25, 25), hot_showtime(25, 24.9)], "50rps": [hot_showtime(50, 49)]}})
        directory = self.harness.result_dir("phase-1-baseline", "overload")
        self.harness.run(directory, "overload-1500rps-run1", overload([overload_window("steady", 1500, 120, 1100)]))

        output = self.summarize()

        groups = [(row["scenario"], row["vus"], row["rate"], row["runs"]) for row in output["summary"]]
        self.assertEqual([("hot-showtime", "", "25", "2"), ("hot-showtime", "", "50", "1"),
                          ("overload", "", "1500", "1")], groups)
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("| hot-showtime | 25/s | 2 |", report)

    def test_hot_showtime_reads_the_result_block(self):
        self.measured("hot-showtime", {"phase-1-baseline": {
            "25rps": [hot_showtime(25, 25, 80, halves=(70, 90)), hot_showtime(25, 24.8, 85), hot_showtime(25, 25, 90)],
            "50rps": [hot_showtime(50, 50, 400), hot_showtime(50, 49.6, 600), hot_showtime(50, 44, 1500, sustainable=False)],
            "75rps": [hot_showtime(75, 75, 300)] * 3,
        }})

        output = self.summarize()

        run = next(row for row in output["runs"] if row["rate"] == "25" and row["repeat"] == "1")
        self.assertEqual(("25", "70", "90", "50", "yes", "0"), (
            run["bookings_per_s"], run["post_p95_first_half_ms"], run["post_p95_second_half_ms"],
            run["cancel_p95_ms"], run["sustainable"], run["missing_rate"]))
        group = next(row for row in output["summary"] if row["rate"] == "50")
        self.assertEqual(("2/3", "49.6", ""), (group["sustainable_runs"], group["bookings_per_s_median"],
                                                group["correctness_issue"]))
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("## S2 hot-showtime (E1)", report)
        self.assertIn("| `phase-1-baseline` | 50/s | 3 | 49.60 (44–50) | 600 (400–1500) |", report)
        # 75/s held in every run, but 50/s did not, so the highest level that holds from the bottom up is 25/s.
        self.assertIn("- `matrix-20261208-010000` `phase-1-baseline`: 25 booking/s", report)

    def test_hot_showtime_compares_bookings_not_raw_requests(self):
        self.measured("hot-showtime", {
            "phase-1-baseline": {"100rps": [hot_showtime(100, value, 2000, sustainable=False) for value in (60, 62, 61)]},
            "phase-2-seat-lock": {"100rps": [hot_showtime(100, value, 200) for value in (99, 100, 98)]},
        })

        output = self.summarize()

        self.assertEqual("better", self.comparison(output, "bookings_per_s")[("phase-2-seat-lock", "100")]["verdict"])
        self.assertEqual("better", self.comparison(output, "booking_p95_ms")[("phase-2-seat-lock", "100")]["verdict"])
        self.assertEqual({}, self.comparison(output, "throughput_rps"), "S2 requests mix POST, DELETE and failures")

    def test_hot_showtime_seat_conflict_is_a_correctness_issue(self):
        self.measured("hot-showtime", {"phase-2-seat-lock": {"50rps": [hot_showtime(50, 50, conflicts=3, unexpected=3)]}})

        issue = self.summarize()["runs"][0]["correctness_issue"]

        self.assertIn("hot_seat_conflicts=3 (expected 0: each VU owns its seat)", issue)
        self.assertIn("unexpected statuses other than 5xx/timeout=3", issue)

    def test_timeouts_past_saturation_are_results_but_other_statuses_still_violate(self):
        # 10000 measured requests with 2% 5xx/timeouts: 200 of them, all counted as unexpected and failed checks.
        self.measured("stress-read", {"phase-1-baseline": {"": [
            k6_summary(count=10000, technical=0.02, unexpected=200, checks=0.98),
            k6_summary(count=10000, technical=0.02, unexpected=203, checks=0.97),
        ]}}, measure_seconds="STAGES x STAGE_SECONDS plus ramps")
        directory = self.harness.result_dir("phase-1-baseline", "booking", 120)
        self.harness.run(directory, "booking-50vu-run1", k6_summary(50, technical=0.02, unexpected=200, checks=0.98))

        output = self.summarize()

        issues = {(row["scenario"], row["repeat"]): row["correctness_issue"] for row in output["runs"]}
        self.assertEqual("", issues[("stress-read", "1")], "5xx/timeouts are the measured overload")
        self.assertEqual("unexpected statuses other than 5xx/timeout=3", issues[("stress-read", "2")])
        self.assertEqual("unexpected statuses; failed checks", issues[("booking", "1")], "closed-model rule unchanged")

    def test_overload_compares_goodput_and_accepted_latency_not_raw_reads(self):
        def steady(goodput, rejected, failed, p95, technical):
            return overload([overload_window("steady", 2000, 120, goodput, rejected, failed, p95)],
                            count=240000, technical=technical, unexpected=round(technical * 240000))

        self.measured("overload", {
            "phase-1-baseline": {"2000rps": [steady(900, 0, 0.3, 4000, 0.3), steady(950, 0, 0.25, 3500, 0.25),
                                             steady(880, 0, 0.32, 4200, 0.32)]},
            "phase-2-ratelimit": {"2000rps": [steady(1150, 0.42, 0, 31, 0), steady(1160, 0.41, 0, 29, 0),
                                              steady(1140, 0.43, 0, 33, 0)]},
        })

        output = self.summarize()

        verdicts = {row["metric"]: row["verdict"] for row in output["comparison"]}
        self.assertEqual(("better", "better", "better", "higher"), (
            verdicts["goodput_rps"], verdicts["accepted_p95_ms"], verdicts["failed_rate"], verdicts["rejected_rate"]))
        self.assertNotIn("throughput_rps", verdicts, "429 answers would count as throughput")
        self.assertNotIn("read_p95_ms", verdicts, "fast 429 answers would lower the GET p95")
        base = next(row for row in output["summary"] if row["app_ref"] == "phase-1-baseline")
        self.assertEqual(("", "900", "0.3"), (base["correctness_issue"], base["goodput_rps_median"],
                                              base["failed_rate_median"]))
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("| `phase-2-ratelimit` | 2000/s | 3 | 2000 | 1150 (1140–1160) | 42% (41–43) | 0% | 31 (29–33) "
                      "| - | ok |", report)

    def test_spike_that_never_recovers_counts_the_whole_after_period(self):
        slow = [3000] * 12
        fast = [200] + [30] * 11
        self.measured("overload-spike", {
            "phase-1-baseline": {"": [overload(spike_windows(700, 5000, slow), profile="spike")] * 3},
            "phase-2-ratelimit": {"": [overload(spike_windows(1150, 40, fast), profile="spike", recovery=10)] * 3},
        }, measure_seconds="BEFORE + SPIKE + AFTER seconds")

        output = self.summarize()

        groups = {row["app_ref"]: row for row in output["summary"]}
        self.assertEqual(("120", "0/3", "700"), (groups["phase-1-baseline"]["recovery_seconds_median"],
                         groups["phase-1-baseline"]["recovered_runs"], groups["phase-1-baseline"]["goodput_rps_median"]))
        self.assertEqual(("10", "3/3"), (groups["phase-2-ratelimit"]["recovery_seconds_median"],
                                         groups["phase-2-ratelimit"]["recovered_runs"]))
        verdicts = {row["metric"]: row["verdict"] for row in output["comparison"]}
        self.assertEqual("better", verdicts["recovery_seconds"])
        windows = [row for row in output["windows"] if row["app_ref"] == "phase-2-ratelimit" and row["repeat"] == "1"]
        self.assertEqual(["before", "spike", "after-0", "after-10"], [row["window"] for row in windows[:4]])
        self.assertEqual("200", windows[2]["accepted_p95_ms"])
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("| spike | 3 | ", report)
        self.assertIn("| 120 (hồi phục 0/3 lượt) |", report)

    # ---- CPU per S5 stage and per S6 window ---------------------------------------------------------

    @staticmethod
    def timeline(start, delay, phases, seconds):
        """Resource samples every second from k6 start; phases: [(from s, to s, api CPU)] after start + delay."""
        rows = []
        for second in range(seconds + 1):
            moment = start + dt.timedelta(seconds=second)
            # The sample at `second` covers (second - 1, second]; give it the CPU of that interval.
            api = next((cpu for begin, end, cpu in phases if begin < second - delay <= end), 5)
            rows.append([iso(moment), "api", "True", "1", str(api), "300"])
            rows.append([iso(moment), "database", "True", "1", str(api / 10), "100"])
            rows.append([iso(moment), "k6", "True", "1", "7", "200"])
        return rows

    def test_cpu_per_stage_uses_only_samples_inside_each_stage(self):
        start = dt.datetime(2026, 12, 8, 10, 0, tzinfo=dt.timezone.utc)
        delay = 3   # VU init and setup(): not recorded anywhere
        # warm-up 30 s, stage 500 for 60 s, ramp 10 s, stage 1000 for 60 s; the measure phase starts at 30 + delay.
        phases = [(0, 30, 10), (30, 90, 20), (90, 100, 50), (100, 160, 40)]
        document = k6_summary(metadata={
            "stages": [500, 1000], "stageSeconds": 60, "rampSeconds": 10, "warmupSeconds": 30,
            # handleSummary ran 2 s after the measure phase ended, so the delay could be up to 5 s.
            "measuredAt": iso(start + dt.timedelta(seconds=30 + 130 + delay + 2)).replace("+00:00", "Z")})
        document["stages"] = [{"targetRate": 500, "achievedRate": 500, "p95Ms": 12, "sustainable": True},
                              {"targetRate": 1000, "achievedRate": 990, "p95Ms": 300, "sustainable": True}]
        directory = self.harness.result_dir("phase-1-baseline", "stress-read", "STAGES x STAGE_SECONDS plus ramps")
        self.harness.run(directory, "stress-read-run1", document,
                         resources=self.timeline(start, delay, phases, 30 + 130 + delay + 2))

        stages = self.summarize()["stages"]

        self.assertEqual([("500", "20", "2", "7", "29", "55"), ("1000", "40", "4", "7", "51", "55")],
                         [(row["target_rate"], row["cpu_api_avg_pct"], row["cpu_database_avg_pct"],
                           row["cpu_k6_avg_pct"], row["cpu_total_avg_pct"], row["cpu_seconds"]) for row in stages])
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("| `phase-1-baseline` | 1000 | 1 | 990 | 300 | 1/1 | 40 | 4 | 7 | 51 | 55 |", report)

    def test_cpu_per_stage_is_left_empty_without_a_safe_window(self):
        start = dt.datetime(2026, 12, 8, 10, 0, tzinfo=dt.timezone.utc)
        for repeat, measured_at in ((1, None), (2, iso(start + dt.timedelta(seconds=80)))):  # missing; before the planned end
            document = k6_summary(metadata={"stages": [500], "stageSeconds": 60, "rampSeconds": 0,
                                            "warmupSeconds": 30, "measuredAt": measured_at})
            document["stages"] = [{"targetRate": 500, "achievedRate": 500, "p95Ms": 12, "sustainable": True}]
            directory = self.harness.result_dir("phase-1-baseline", "stress-read", "x")
            self.harness.run(directory, f"stress-read-run{repeat}", document,
                             resources=self.timeline(start, 0, [(0, 100, 20)], 100))

        stages = self.summarize()["stages"]

        self.assertEqual([None, None], [row.get("cpu_api_avg_pct") for row in stages])

    def test_cpu_per_overload_window(self):
        start = dt.datetime(2026, 12, 8, 10, 0, tzinfo=dt.timezone.utc)
        phases = [(0, 30, 10), (30, 90, 30), (90, 150, 80)] + [(150 + i * 10, 160 + i * 10, 30) for i in range(12)]
        document = overload(spike_windows(1150, 40, [30] * 12), profile="spike", recovery=0,
                            metadata={"measuredAt": iso(start + dt.timedelta(seconds=30 + 240 + 1))})
        directory = self.harness.result_dir("phase-2-ratelimit", "overload-spike", "x")
        self.harness.run(directory, "overload-spike-run1", document, resources=self.timeline(start, 0, phases, 271))

        windows = {row["window"]: row for row in self.summarize()["windows"]}

        self.assertEqual(("30", "80", "30"), (windows["before"]["cpu_api_avg_pct"], windows["spike"]["cpu_api_avg_pct"],
                                              windows["after-110"]["cpu_api_avg_pct"]))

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

    def test_failed_matrix_entry_with_its_result_directory_keeps_the_numbers(self):
        # A runner that keeps measuring after k6 exits non-zero (e.g. exit 99 on a failed threshold) still points
        # at the result directory; the runs are summarized and the entry is still listed as not completed.
        directories = {}
        for app_ref, deadlocks in (("phase-1-baseline", 0), ("phase-2-share-lock", 2)):
            directories[app_ref] = self.harness.result_dir(app_ref, "overlap", 60)
            for repeat in (1, 2, 3):
                self.harness.run(directories[app_ref], f"overlap-25vu-run{repeat}", k6_summary(count=6000),
                                 deadlocks=deadlocks)
        self.harness.matrix("matrix-20261208-010000", [
            ("phase-1-baseline", directories["phase-1-baseline"], "completed", None),
            ("phase-2-share-lock", directories["phase-2-share-lock"], "failed", "k6 exit status 99")])

        output = self.summarize()

        self.assertEqual({"phase-1-baseline", "phase-2-share-lock"}, {row["app_ref"] for row in output["runs"]})
        self.assertEqual("rejected: correctness", self.verdicts(output)[0][3])
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("`phase-2-share-lock` | failed | k6 exit status 99 |", report)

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

    def test_rate_stage_and_spike_charts_are_drawn(self):
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib not installed")
        self.measured("hot-showtime", {"phase-1-baseline": {"25rps": [hot_showtime(25, 25)], "50rps": [hot_showtime(50, 45)]}})
        self.measured("overload-spike", {"phase-1-baseline": {"": [overload(spike_windows(700, 900, [300] * 12),
                                                                            profile="spike")]}},
                      matrix="matrix-20261208-020000")
        stress = k6_summary()
        stress["stages"] = [{"targetRate": 500, "achievedRate": 500, "p95Ms": 12, "sustainable": True}]
        self.measured("stress-read", {"phase-1-baseline": {"": [stress]}}, matrix="matrix-20261208-030000")

        summarize.main([str(self.harness.results), "--out", str(self.out)])

        for chart in ("chart-matrix-20261208-010000-hot-showtime-bookings_per_s.png",
                      "chart-matrix-20261208-020000-overload-spike-windows.png",
                      "chart-matrix-20261208-030000-stress-read-stages.png"):
            self.assertTrue((self.out / chart).exists(), chart)

    def test_empty_input_fails_with_a_clear_message(self):
        with self.assertRaises(SystemExit) as failure:
            summarize.main([str(self.harness.results), "--out", str(self.out)])
        self.assertIn("no k6 run summaries found", str(failure.exception))


if __name__ == "__main__":
    unittest.main()
