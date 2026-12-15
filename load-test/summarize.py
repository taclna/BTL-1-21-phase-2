#!/usr/bin/env python3
"""Summarize load-test evidence into comparison tables and charts (Phase 2).

Inputs can be a runner result directory (holding ``environment.json``), a ``matrix-*`` directory
(its ``matrix.json`` points at the result directory of each application ref) or a parent folder such as
``load-test/results``; everything below it is discovered.

Rules follow docs/phase-2/ke-hoach-thuc-nghiem.md:
- a session is one ``run-matrix.py`` run (one Kaggle session); variants are only compared with the
  baseline measured in the same session, and runs of different sessions are never pooled;
- each (session, application ref, scenario, load level) group reports the median of its runs with the
  min-max range; p95 values of different runs are never pooled. The load level is a VU count
  (``<scenario>-<n>vu-run<k>``) or, for the open-model S2/S6 runs, a target rate (``<scenario>-<n>rps-run<k>``);
- a variant that breaks correctness (unexpected statuses, failed checks, deadlocks, server errors,
  more than one contention winner) is rejected whatever its speed; its numbers stay in the tables.
  S2, S5 and S6 push the API past saturation on purpose, so there 5xx and timeouts are a measured
  result (technical error rate, failed rate), and only the other off-contract statuses are violations;
- otherwise it is better or worse only when the gap between medians is larger than the min-max range
  of both groups and each side has at least ``--min-runs`` runs.

S2 (hot-showtime) and S6 (overload) runs are read from the ``result`` block their scripts write: achieved
booking rate, POST p95 per half, goodput, share of 429, failed rate, p95 of accepted requests and the
recovery time after a spike. A spike that never recovers is recorded as the after-spike length (a lower
bound, shown as "≥" in the report).

CPU per S5 stage and per S6 window comes from ``<run>-resources.csv``. The runner samples from k6 start but
does not know when k6 finished its init and setup, so each stage window is shifted by the largest possible
delay (``metadata.measuredAt`` minus the planned end) and only samples that lie inside the stage for every
possible delay are used; ``cpu_seconds`` says how much of the stage that covers.

Outputs (in ``--out``): runs.csv, summary.csv, comparison.csv, stages.csv (S5 per-stage rows),
windows.csv (S6 per-window rows), report.md and, when matplotlib is installed, PNG charts.
"""

import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import statistics
import sys

RUN_NAME = re.compile(
    r"^(?P<scenario>[a-z0-9-]+?)-(?:(?P<vus>\d+)vu-|(?P<rate>\d+)rps-)?run(?P<repeat>\d+)$")
DEFAULT_BASELINE = "phase-1-baseline"

# Column, direction used by the comparison ("higher"/"lower" is better, None = reported only), label.
COMPARED_METRICS = (
    ("throughput_rps", "higher", "Throughput (req/s)"),
    ("bookings_per_s", "higher", "Successful bookings/s"),
    ("goodput_rps", "higher", "Goodput (2xx/s)"),
    ("max_sustainable_rate", "higher", "Max sustainable rate (req/s)"),
    ("read_p95_ms", "lower", "GET p95 (ms)"),
    ("booking_p95_ms", "lower", "POST booking p95 (ms)"),
    ("accepted_p95_ms", "lower", "Accepted p95 (ms)"),
    ("technical_error_rate", "lower", "Technical error rate"),
    ("failed_rate", "lower", "Failed rate (5xx, timeout)"),
    ("rejected_rate", None, "Rejected rate (429)"),
    ("missing_rate", "lower", "Missing rate (load not sent)"),
    ("recovery_seconds", "lower", "Recovery after spike (s)"),
    ("dropped_iterations", "lower", "Dropped iterations"),
    ("deadlocks", "lower", "Deadlocks"),
)
# Open-model scenarios that run past saturation on purpose: 5xx and timeouts there are results, not violations.
OVERLOAD_SCENARIOS = frozenset({"stress-read", "hot-showtime", "overload", "overload-spike"})
# Metrics that mean something else in a scenario: S2 counts POST + DELETE + failures (bookings_per_s is the
# result); S6 counts 429 answers as requests and as fast reads (goodput and accepted p95 are the result).
NOT_COMPARED = {
    "hot-showtime": {"throughput_rps"},
    "overload": {"throughput_rps", "read_p95_ms"},
    "overload-spike": {"throughput_rps", "read_p95_ms"},
}
CHART_METRICS = ("throughput_rps", "bookings_per_s", "goodput_rps", "read_p95_ms", "booking_p95_ms",
                 "accepted_p95_ms", "technical_error_rate", "failed_rate", "rejected_rate")
IDENTITY_COLUMNS = ("session", "app_ref", "app_commit", "scenario", "vus", "rate", "repeat", "result_dir")
BASE_COLUMNS = IDENTITY_COLUMNS + (
    "throughput_rps", "throughput_basis", "measure_seconds", "requests", "bookings_per_s", "max_sustainable_rate",
    "read_p50_ms", "read_p95_ms", "read_p99_ms",
    "booking_p50_ms", "booking_p95_ms", "booking_p99_ms",
    "post_p95_first_half_ms", "post_p95_second_half_ms", "cancel_p95_ms",
    "offered_rps", "goodput_rps", "rejected_rate", "failed_rate", "missing_rate",
    "accepted_p50_ms", "accepted_p95_ms", "accepted_p99_ms", "recovery_seconds", "recovery_limit_ms",
    "sustainable", "recovered",
    "technical_error_rate", "business_error_rate", "unexpected", "checks_rate",
    "dropped_iterations", "deadlocks", "correctness_issue", "failed_thresholds",
    "cpu_api_avg_pct", "cpu_api_max_pct", "cpu_database_avg_pct", "cpu_k6_avg_pct", "rss_api_max_mib",
    "lock_waiters_max", "active_connections_avg",
)
TEXT_COLUMNS = set(IDENTITY_COLUMNS) | {"throughput_basis", "correctness_issue", "failed_thresholds",
                                        "sustainable", "recovered"}
CPU_GROUPS = ("api", "database", "k6")
STANDARD_COUNTERS = {
    "data_received", "data_sent", "http_reqs", "iterations", "measured_requests",
    "measured_unexpected", "dropped_iterations",
}
# Counters whose name says the outcome is wrong; any non-zero value is a correctness violation.
VIOLATION_COUNTER = re.compile(r"^(unexpected_.+|.+_server_errors|.+_deadlocks)$")
# Successful bookings per scenario, used for bookings_per_s.
BOOKING_SUCCESS_COUNTERS = ("overlap_success_bookings", "booking_winners")
GROUP_KEYS = ("session", "app_ref", "scenario", "vus", "rate")


def load_json(path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def metric_values(summary, name):
    metric = summary.get("metrics", {}).get(name)
    return metric.get("values", {}) if metric else {}


# ---------------------------------------------------------------- discovery

class Discovery:
    def __init__(self):
        self.result_dirs = {}       # resolved result directory -> session name
        self.matrix_entries = []    # (session, entry) for the report, including failed refs


def resolve_result_directory(matrix_dir, relative):
    relative = pathlib.PurePosixPath(relative)
    candidates = []
    if len(matrix_dir.parents) >= 3:
        # resultDirectory is relative to the harness checkout: <root>/load-test/results/<run>.
        candidates.append(matrix_dir.parents[2].joinpath(*relative.parts))
    # Copied or unzipped evidence keeps the run folder next to matrix-*.
    candidates.append(matrix_dir.parent / relative.name)
    for candidate in candidates:
        if (candidate / "environment.json").exists():
            return candidate.resolve()
    return None


def session_labels(directories):
    """Maps each resolved directory to a short unique label: its name, plus parent folders only on a clash.

    Sessions are identified by their directory, never by their name: two Kaggle sessions copied into different
    evidence folders can carry the same matrix-<time> name and must not be compared with each other.
    """
    labels = {}
    for directory in directories:
        depth = 1
        while True:
            label = "/".join(directory.parts[-depth:])
            clash = [other for other in directories if other != directory and other.parts[-depth:] == directory.parts[-depth:]]
            if not clash or depth >= len(directory.parts):
                labels[directory] = label if not clash else str(directory)
                break
            depth += 1
    return labels


def discover(paths, same_session):
    found = Discovery()
    matrices, environments = set(), set()
    for path in map(pathlib.Path, paths):
        if not path.exists():
            raise SystemExit(f"input does not exist: {path}")
        if path.is_file():
            target = {"matrix.json": matrices, "environment.json": environments}.get(path.name)
            if target is None:
                raise SystemExit(f"unsupported input file: {path}")
            target.add(path.resolve())
            continue
        matrices.update(item.resolve() for item in path.rglob("matrix.json"))
        environments.update(item.resolve() for item in path.rglob("environment.json"))
        for name, target in (("matrix.json", matrices), ("environment.json", environments)):
            if (path / name).exists():
                target.add((path / name).resolve())

    matrix_labels = session_labels(sorted({manifest.parent for manifest in matrices}))
    for manifest in sorted(matrices):
        session = matrix_labels[manifest.parent]
        for entry in load_json(manifest).get("applications", []):
            found.matrix_entries.append((session, entry))
            if entry.get("resultDirectory"):
                result_dir = resolve_result_directory(manifest.parent, entry["resultDirectory"])
                if result_dir is None:
                    entry = dict(entry, status="missing", error=f"result directory not found: {entry['resultDirectory']}")
                    found.matrix_entries[-1] = (session, entry)
                else:
                    found.result_dirs[result_dir] = session
    # Runs not listed in any matrix were measured on their own: each is its own session.
    standalone = sorted({environment.parent for environment in environments} - set(found.result_dirs))
    standalone_labels = session_labels(standalone)
    for directory in standalone:
        found.result_dirs[directory] = "standalone/" + standalone_labels[directory]
    if same_session:
        found.result_dirs = {directory: "combined" for directory in found.result_dirs}
    return found


# ---------------------------------------------------------------- one run

def parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)


def optional_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_resource_samples(path):
    """Returns ({group: [(previous time, time, cpu, rss)]}, time of the first sample).

    The runner takes its first sample right after starting k6, so the first timestamp is the k6 start.
    A sample's CPU is the usage since the previous sample of the same group.
    """
    samples, k6_start = {}, None
    if not path.exists():
        return samples, k6_start
    with path.open(encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            moment = parse_time(record.get("timestampUtc"))
            if k6_start is None and moment is not None:
                k6_start = moment
            if record.get("available") not in ("True", "true", "1"):
                continue
            group = samples.setdefault(record.get("group"), [])
            previous = group[-1][1] if group else None
            group.append((previous, moment, optional_float(record.get("cpuPercentMachine")),
                          optional_float(record.get("summedRssMiB"))))
    return samples, k6_start


def read_resources(samples):
    row = {}
    for group, values in samples.items():
        cpu = [sample[2] for sample in values if sample[2] is not None]
        rss = [sample[3] for sample in values if sample[3] is not None]
        # The first sample has no previous reading, so its CPU is always zero.
        cpu = cpu[1:] or cpu
        if cpu and group in CPU_GROUPS:
            row[f"cpu_{group}_avg_pct"] = statistics.fmean(cpu)
        if cpu and group == "api":
            row["cpu_api_max_pct"] = max(cpu)
        if rss and group == "api":
            row["rss_api_max_mib"] = max(rss)
    return row


def window_cpu(samples, start, end):
    """Average CPU of each group over the samples whose whole interval lies inside [start, end]."""
    row = {}
    for group in CPU_GROUPS:
        values = [cpu for begin, finish, cpu, _rss in samples.get(group, [])
                  if cpu is not None and begin is not None and finish is not None and start <= begin and finish <= end]
        if values:
            row[f"cpu_{group}_avg_pct"] = statistics.fmean(values)
            if group == "api":
                row["cpu_api_max_pct"] = max(values)
    if row:
        row["cpu_total_avg_pct"] = sum(row.get(f"cpu_{group}_avg_pct", 0) for group in CPU_GROUPS)
    return row


def segment_cpu(samples, k6_start, measured_at, warmup, total, segments):
    """CPU per measure segment; segments are (key, offset, length) in seconds from the start of the measure phase.

    The measure phase starts at k6 start + delay + warmup. The delay (VU init and setup()) is not recorded, but
    handleSummary writes measuredAt only after the measure phase has ended, so the delay is at most
    measuredAt - (k6 start + warmup + total). Each window keeps only the part that lies inside its segment for
    every delay up to that bound, so no sample of a neighbouring stage or ramp is ever mixed in.
    """
    if k6_start is None or measured_at is None or warmup is None or not total:
        return {}
    slack = (measured_at - k6_start).total_seconds() - warmup - total
    if slack < 0:
        return {}   # the run ended early or the clocks disagree; no safe window
    windows = {}
    for key, offset, length in segments:
        start = k6_start + dt.timedelta(seconds=warmup + offset + slack)
        end = k6_start + dt.timedelta(seconds=warmup + offset + length)
        row = window_cpu(samples, start, end) if end > start else {}
        row["cpu_seconds"] = max((end - start).total_seconds(), 0)
        windows[key] = row
    return windows


def stress_read_segments(metadata):
    """S5 schedule: hold stage 0, then ramp and hold each next stage (stress-read.js measureStages)."""
    rates = metadata.get("stages")
    length, ramp = number(metadata.get("stageSeconds")), number(metadata.get("rampSeconds")) or 0
    if not isinstance(rates, list) or not rates or not length:
        return [], None
    segments = [(rate, index * (length + ramp), length) for index, rate in enumerate(rates)]
    return segments, len(rates) * length + (len(rates) - 1) * ramp


def overload_segments(windows):
    """S6 windows follow each other from the start of the measure phase (overload.js windowAt)."""
    segments, offset = [], 0
    for window in windows:
        seconds = number(window.get("seconds"))
        if not seconds:
            return [], None
        segments.append((window.get("window"), offset, seconds))
        offset += seconds
    return segments, offset


def yes_no(value):
    return {True: "yes", False: "no"}.get(value, "")


def hot_showtime_columns(outcome):
    """S2 result block (hot-showtime.js handleSummary)."""
    columns = {
        "bookings_per_s": number(outcome.get("achievedRate")),
        "missing_rate": number(outcome.get("missingRate")),
        "dropped_iterations": number(outcome.get("droppedIterations")),
        "post_p95_first_half_ms": number(outcome.get("postP95FirstHalfMs")),
        "post_p95_second_half_ms": number(outcome.get("postP95SecondHalfMs")),
        "cancel_p95_ms": number(outcome.get("cancelP95Ms")),
        "sustainable": yes_no(outcome.get("sustainable")),
    }
    return {key: value for key, value in columns.items() if value not in (None, "")}


def overload_columns(outcome):
    """S6 result block (overload.js handleSummary): the steady window, or the spike window of a spike run."""
    windows = outcome.get("windows") or []
    spike = outcome.get("profile") == "spike"
    main = next((window for window in windows if window.get("window") == ("spike" if spike else "steady")), None)
    columns = {"dropped_iterations": number(outcome.get("droppedIterations"))}
    if main:
        for column, key in (("offered_rps", "offeredRate"), ("goodput_rps", "goodput"),
                            ("rejected_rate", "rejectedRate"), ("failed_rate", "failedRate"),
                            ("missing_rate", "missingRate"), ("accepted_p50_ms", "acceptedP50Ms"),
                            ("accepted_p95_ms", "acceptedP95Ms"), ("accepted_p99_ms", "acceptedP99Ms")):
            columns[column] = number(main.get(key))
    if spike:
        recovered = number(outcome.get("recoverySeconds"))
        columns["recovery_limit_ms"] = number(outcome.get("recoveryLimitMs"))
        columns["recovered"] = "yes" if recovered is not None else "no"
        # Never recovered: the whole after-spike period is a lower bound, so the comparison keeps its direction.
        columns["recovery_seconds"] = recovered if recovered is not None else sum(
            number(window.get("seconds")) or 0 for window in windows if str(window.get("window")).startswith("after"))
    return {key: value for key, value in columns.items() if value is not None}


def read_postgres(path):
    row = {}
    if not path.exists():
        return row
    waiters, connections = [], []
    with path.open(encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            for target, column in ((waiters, "lockWaiters"), (connections, "activeConnections")):
                try:
                    target.append(float(record[column]))
                except (KeyError, TypeError, ValueError):
                    pass
    if waiters:
        row["lock_waiters_max"] = max(waiters)
    if connections:
        row["active_connections_avg"] = statistics.fmean(connections)
    return row


def measure_window(environment, metadata, requests):
    """Returns (requests per second, seconds, basis) using the measurement window when it is known."""
    count = number(requests.get("count"))
    sustained = number(metadata.get("measuredThroughput"))
    if sustained is not None:
        seconds = number(metadata.get("durationSeconds"))
        return sustained, seconds, "measure window (k6 metadata)"
    for source, value in (("environment.json", environment.get("measureSeconds")),
                          ("k6 metadata", metadata.get("durationSeconds"))):
        seconds = number(value)
        if seconds and count is not None:
            return count / seconds, seconds, f"measure window ({source})"
    rate = number(requests.get("rate"))
    if rate is None:
        return None, None, ""
    return rate, None, "whole k6 run incl. setup and teardown"


def correctness_issues(scenario, row, summary):
    issues = []
    unexpected = row.get("unexpected") or 0
    if scenario in OVERLOAD_SCENARIOS:
        # Past saturation 5xx and timeouts (status 0) are the measured result; every one of them is also counted
        # as unexpected and fails the status check. Only what is left is a broken contract.
        technical = round((row.get("technical_error_rate") or 0) * (row.get("requests") or 0))
        if unexpected - technical > 0:
            issues.append(f"unexpected statuses other than 5xx/timeout={unexpected - technical:g}")
    else:
        if unexpected > 0:
            issues.append("unexpected statuses")
        if row.get("checks_rate") is not None and row["checks_rate"] < 1:
            issues.append("failed checks")
    if scenario == "hot-showtime" and (row.get("count_hot_seat_conflicts") or 0) > 0:
        # Every VU books and cancels its own seat, so a 409 means an earlier booking of that seat was not released.
        issues.append(f"hot_seat_conflicts={row['count_hot_seat_conflicts']:g} (expected 0: each VU owns its seat)")
    if (row.get("deadlocks") or 0) > 0:
        issues.append("deadlocks")
    for metric, content in sorted(summary.get("metrics", {}).items()):
        count = number(content.get("values", {}).get("count"))
        if content.get("type") == "counter" and VIOLATION_COUNTER.match(metric) and count:
            issues.append(f"{metric}={count:g}")
    if scenario == "contention":
        # S1 (H0): one seat, N buyers. Exactly one wins and the other N-1 get 409 SEAT_ALREADY_BOOKED.
        # Anything else is a double booking, a lost seat or a buyer without an answer, so the run is invalid.
        winners = row.get("count_booking_winners") or 0
        conflicts = row.get("count_expected_seat_conflicts") or 0
        if winners != 1:
            issues.append(f"booking_winners={winners:g} (expected 1)")
        if isinstance(row.get("vus"), int) and conflicts != row["vus"] - 1:
            issues.append(f"seat_conflicts={conflicts:g} (expected {row['vus'] - 1})")
    return issues


def failed_thresholds(summary):
    failed = []
    for metric, content in sorted(summary.get("metrics", {}).items()):
        for expression, result in (content.get("thresholds") or {}).items():
            if isinstance(result, dict) and result.get("ok") is False:
                failed.append(f"{metric}: {expression}")
    return failed


def read_run(result_dir, session, environment, summary_path, match):
    document = load_json(summary_path)
    summary = document.get("summary", {})
    metadata = document.get("metadata", {})
    name = summary_path.stem
    scenario = match["scenario"]
    read = metric_values(summary, "measured_read_latency")
    booking = metric_values(summary, "measured_booking_latency")
    requests = metric_values(summary, "measured_requests")
    throughput, seconds, basis = measure_window(environment, metadata, requests)
    row = {
        "session": session,
        "app_ref": environment.get("appRef") or str(environment.get("gitCommit", "unknown"))[:12],
        "app_commit": environment.get("appGitCommit") or environment.get("gitCommit", ""),
        "scenario": scenario,
        "vus": int(match["vus"]) if match["vus"] else "",
        "rate": int(match["rate"]) if match["rate"] else "",
        "repeat": int(match["repeat"]),
        "result_dir": result_dir.name,
        "throughput_rps": throughput,
        "throughput_basis": basis,
        "measure_seconds": seconds,
        "requests": number(requests.get("count")),
        "max_sustainable_rate": number(metadata.get("maxSustainableRate")),
        "read_p50_ms": number(read.get("med")),
        "read_p95_ms": number(read.get("p(95)")),
        "read_p99_ms": number(read.get("p(99)")),
        "booking_p50_ms": number(booking.get("med")),
        "booking_p95_ms": number(booking.get("p(95)")),
        "booking_p99_ms": number(booking.get("p(99)")),
        "technical_error_rate": number(metric_values(summary, "measured_technical_error").get("rate")),
        "business_error_rate": number(metric_values(summary, "measured_business_error").get("rate")),
        "unexpected": number(metric_values(summary, "measured_unexpected").get("count")),
        "checks_rate": number(metric_values(summary, "checks").get("rate")),
        "dropped_iterations": number(metric_values(summary, "dropped_iterations").get("count")) or 0,
    }
    deadlock_path = result_dir / f"{name}-deadlocks.json"
    if deadlock_path.exists():
        row["deadlocks"] = number(load_json(deadlock_path).get("delta"))
    samples, k6_start = read_resource_samples(result_dir / f"{name}-resources.csv")
    row.update(read_resources(samples))
    row.update(read_postgres(result_dir / f"{name}-postgres.csv"))
    # Scenario-specific counters (booking winners, seat conflicts, 429s ...) become count_<name> columns.
    for metric, content in summary.get("metrics", {}).items():
        if content.get("type") == "counter" and metric not in STANDARD_COUNTERS and "{" not in metric:
            row["count_" + metric] = number(content.get("values", {}).get("count"))
    if seconds:
        for counter in BOOKING_SUCCESS_COUNTERS:
            if scenario != "contention" and row.get("count_" + counter) is not None:
                row["bookings_per_s"] = row["count_" + counter] / seconds
                break
    outcome = document.get("result") if isinstance(document.get("result"), dict) else {}
    if scenario == "hot-showtime":
        row.update(hot_showtime_columns(outcome))
    elif outcome.get("windows") is not None:
        row.update(overload_columns(outcome))
    row["correctness_issue"] = "; ".join(correctness_issues(scenario, row, summary))
    row["failed_thresholds"] = "; ".join(failed_thresholds(summary))

    timing = (samples, k6_start, parse_time(metadata.get("measuredAt")), number(metadata.get("warmupSeconds")))
    detail = {"session": session, "app_ref": row["app_ref"], "scenario": scenario, "rate": row["rate"],
              "repeat": row["repeat"]}
    stages = []
    segments, total = stress_read_segments(metadata)
    stage_cpu = segment_cpu(*timing, total, segments)
    for stage in document.get("stages", []) or []:
        stages.append({
            **detail, "target_rate": stage.get("targetRate"), "achieved_rate": stage.get("achievedRate"),
            "p50_ms": stage.get("p50Ms"), "p95_ms": stage.get("p95Ms"), "p99_ms": stage.get("p99Ms"),
            "technical_error_rate": stage.get("technicalErrorRate"), "missing_rate": stage.get("missingRate"),
            "unexpected": stage.get("unexpectedStatuses"), "sustainable": stage.get("sustainable"),
            **stage_cpu.get(stage.get("targetRate"), {}),
        })
    windows = []
    segments, total = overload_segments(outcome.get("windows") or [])
    window_cpu_rows = segment_cpu(*timing, total, segments)
    for window in outcome.get("windows") or []:
        windows.append({
            **detail, "profile": outcome.get("profile"), "window": window.get("window"),
            "target_rate": window.get("targetRate"), "seconds": window.get("seconds"),
            "offered_rate": window.get("offeredRate"), "goodput": window.get("goodput"),
            "rejected_rate": window.get("rejectedRate"), "failed_rate": window.get("failedRate"),
            "missing_rate": window.get("missingRate"), "accepted_p50_ms": window.get("acceptedP50Ms"),
            "accepted_p95_ms": window.get("acceptedP95Ms"), "accepted_p99_ms": window.get("acceptedP99Ms"),
            **window_cpu_rows.get(window.get("window"), {}),
        })
    return row, stages, windows


def collect(found):
    runs, stages, windows = [], [], []
    for result_dir, session in sorted(found.result_dirs.items()):
        environment = load_json(result_dir / "environment.json")
        for summary_path in sorted(result_dir.glob("*.json")):
            match = RUN_NAME.match(summary_path.stem)
            if match:
                row, stage_rows, window_rows = read_run(result_dir, session, environment, summary_path, match)
                runs.append(row)
                stages.extend(stage_rows)
                windows.extend(window_rows)
    return runs, stages, windows


# ---------------------------------------------------------------- aggregation

def group_key(row):
    return tuple(row[key] for key in GROUP_KEYS)


def level_of(entry):
    """The load level of a row or group: its VU count or its target rate (None for a fixed profile)."""
    for key in ("vus", "rate"):
        if isinstance(entry.get(key), int):
            return entry[key]
    return None


def level_label(entry):
    if isinstance(entry.get("vus"), int):
        return str(entry["vus"])
    if isinstance(entry.get("rate"), int):
        return f"{entry['rate']}/s"
    return "-"


def sort_key(key):
    session, app, scenario, vus, rate = key
    level = level_of({"vus": vus, "rate": rate})
    return session, scenario, -1 if level is None else level, app


def runs_out_of(rows, column):
    """'2/3' when some runs report a yes/no column, '' otherwise."""
    values = [row.get(column) for row in rows if row.get(column)]
    return f"{values.count('yes')}/{len(values)}" if values else ""


def spread(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    return {"median": statistics.median(values), "min": min(values), "max": max(values), "n": len(values)}


def grouped(runs):
    groups = {}
    for row in runs:
        groups.setdefault(group_key(row), []).append(row)
    return groups


def group_issue(rows):
    issues = []
    for row in rows:
        for issue in filter(None, row["correctness_issue"].split("; ")):
            label = f"run{row['repeat']}: {issue}"
            if label not in issues:
                issues.append(label)
    return "; ".join(issues)


def metric_columns(runs):
    ordered = [column for column in BASE_COLUMNS if column not in TEXT_COLUMNS]
    extra = sorted({column for row in runs for column in row if column.startswith("count_")})
    return [column for column in ordered + extra if any(row.get(column) is not None for row in runs)]


def summarize(runs):
    columns = metric_columns(runs)
    groups = grouped(runs)
    summary = []
    for key in sorted(groups, key=sort_key):
        rows = groups[key]
        entry = dict(zip(GROUP_KEYS, key))
        entry["runs"] = len(rows)
        entry["app_commit"] = ",".join(sorted({row["app_commit"][:12] for row in rows if row["app_commit"]}))
        entry["correctness_issue"] = group_issue(rows)
        entry["throughput_basis"] = ",".join(sorted({row["throughput_basis"] for row in rows if row["throughput_basis"]}))
        entry["failed_thresholds"] = "; ".join(sorted({t for row in rows for t in row["failed_thresholds"].split("; ") if t}))
        entry["sustainable_runs"] = runs_out_of(rows, "sustainable")
        entry["recovered_runs"] = runs_out_of(rows, "recovered")
        for column in columns:
            stats = spread(row.get(column) for row in rows)
            for part in ("median", "min", "max"):
                entry[f"{column}_{part}"] = stats[part] if stats else None
        summary.append(entry)
    return summary


def throughput_kind(basis):
    """Measure-window throughput and whole-run throughput use different denominators."""
    if not basis:
        return None
    return "whole run" if basis.startswith("whole") else "measure window"


def verdict(baseline, candidate, direction, min_runs, baseline_issue, candidate_issue, comparable=True):
    if candidate_issue:
        return "rejected: correctness"
    if baseline_issue:
        return "baseline invalid: correctness"
    if not comparable:
        return "not comparable: throughput basis differs"
    if baseline is None or candidate is None:
        return "no data"
    if baseline["n"] < min_runs or candidate["n"] < min_runs:
        return f"not enough runs (need {min_runs})"
    gap = candidate["median"] - baseline["median"]
    if abs(gap) <= baseline["max"] - baseline["min"] or abs(gap) <= candidate["max"] - candidate["min"]:
        return "no clear difference"
    if direction is None:
        return "higher" if gap > 0 else "lower"
    improved = gap > 0 if direction == "higher" else gap < 0
    return "better" if improved else "worse"


def compare(runs, baseline_ref, min_runs):
    """Compares every ref with the baseline measured in the same session; returns rows and skipped sessions."""
    groups = grouped(runs)
    comparison, without_baseline = [], []
    for session in sorted({row["session"] for row in runs}):
        refs = sorted({row["app_ref"] for row in runs if row["session"] == session})
        if baseline_ref not in refs:
            if len(refs) > 0:
                without_baseline.append(session)
            continue
        for candidate_ref in refs:
            if candidate_ref == baseline_ref:
                continue
            for key in sorted(groups, key=sort_key):
                group_session, app, scenario, vus, rate = key
                cand_key = (session, candidate_ref, scenario, vus, rate)
                if group_session != session or app != baseline_ref or cand_key not in groups:
                    continue
                base_rows, cand_rows = groups[key], groups[cand_key]
                base_issue, cand_issue = group_issue(base_rows), group_issue(cand_rows)
                # Every run on both sides must divide by the same kind of window, or the ratio means nothing.
                throughput_kinds = {throughput_kind(row["throughput_basis"]) for row in base_rows + cand_rows
                                    if row.get("throughput_rps") is not None}
                for column, direction, label in COMPARED_METRICS:
                    if column in NOT_COMPARED.get(scenario, ()):
                        continue
                    base = spread(row.get(column) for row in base_rows)
                    cand = spread(row.get(column) for row in cand_rows)
                    if base is None and cand is None:
                        continue
                    change = None
                    if base and cand and base["median"]:
                        change = (cand["median"] - base["median"]) / abs(base["median"]) * 100
                    comparison.append({
                        "session": session, "scenario": scenario, "vus": vus, "rate": rate,
                        "metric": column, "label": label,
                        "better_when": direction or "reported only", "baseline_ref": baseline_ref,
                        "baseline_median": base and base["median"], "baseline_min": base and base["min"],
                        "baseline_max": base and base["max"], "baseline_runs": base["n"] if base else 0,
                        "candidate_ref": candidate_ref,
                        "candidate_median": cand and cand["median"], "candidate_min": cand and cand["min"],
                        "candidate_max": cand and cand["max"], "candidate_runs": cand["n"] if cand else 0,
                        "change_pct": change,
                        "verdict": verdict(base, cand, direction, min_runs, base_issue, cand_issue,
                                           comparable=column != "throughput_rps" or len(throughput_kinds) <= 1),
                        "correctness_issue": cand_issue or (base_issue and "baseline: " + base_issue),
                    })
    return comparison, without_baseline


# ---------------------------------------------------------------- output

def write_csv(path, rows, columns=None):
    if columns is None:
        columns = []
        for row in rows:
            columns.extend(column for column in row if column not in columns)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: format_cell(row.get(column)) for column in columns})


def format_cell(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".") if value == value else ""
    return value


def fmt(value, digits=2):
    if value is None:
        return "-"
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return f"{value:.0f}"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def cell(entry, column, digits=2):
    median = entry.get(f"{column}_median")
    if median is None:
        return "-"
    low, high = entry.get(f"{column}_min"), entry.get(f"{column}_max")
    if entry["runs"] > 1 and low != high:
        return f"{fmt(median, digits)} ({fmt(low, digits)}–{fmt(high, digits)})"
    return fmt(median, digits)


def percent_cell(entry, column):
    """A 0..1 rate as percent, median (min–max)."""
    scaled = {"runs": entry["runs"]}
    for part in ("median", "min", "max"):
        value = entry.get(f"{column}_{part}")
        scaled[f"{column}_{part}"] = None if value is None else value * 100
    text = cell(scaled, column)
    if text == "-":
        return text
    median, _, rest = text.partition(" (")
    return f"{median}% ({rest}" if rest else median + "%"


def escape(text):
    return str(text).replace("|", "\\|")


def detail_groups(rows, keys):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row.get(key) for key in keys), []).append(row)
    return groups


def detail_entry(rows, columns):
    """Median (min–max) of detail rows (stages or windows) of one group, in the shape cell() reads."""
    entry = {"runs": len(rows)}
    for column in columns:
        stats = spread(number(row.get(column)) for row in rows)
        for part in ("median", "min", "max"):
            entry[f"{column}_{part}"] = stats[part] if stats else None
    return entry


def highest_sustainable(entries):
    """Highest level where every run met the SLO, as did every run of every lower level; None if the first fails."""
    best = None
    for entry in sorted(entries, key=level_of):
        done, runs = entry["sustainable_runs"].split("/") if entry["sustainable_runs"] else ("0", "0")
        if entry["correctness_issue"] or runs == "0" or done != runs:
            break
        best = level_of(entry)
    return best


def hot_showtime_section(summary):
    entries = [entry for entry in summary if entry["scenario"] == "hot-showtime"]
    if not entries:
        return []
    lines = ["", "## S2 hot-showtime (E1)", "",
             "Mỗi lượt đặt rồi hủy ghế riêng của VU với tốc độ cố định. Đạt SLO: POST p95 dưới ngưỡng, lỗi kỹ thuật "
             "và tải thiếu dưới 1%, không có status lạ và không có xung đột ghế.", "",
             "| Phiên | Phiên bản | Mục tiêu (booking/s) | Lượt | Đạt (booking/s) | POST p95 (ms) | p95 nửa đầu → nửa sau (ms) "
             "| Tải thiếu | Lỗi kỹ thuật | Đạt SLO | Tính đúng |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for entry in entries:
        lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} → {} | {} | {} | {} | {} |".format(
            entry["session"], entry["app_ref"], level_label(entry), entry["runs"], cell(entry, "bookings_per_s"),
            cell(entry, "booking_p95_ms"), cell(entry, "post_p95_first_half_ms"), cell(entry, "post_p95_second_half_ms"),
            percent_cell(entry, "missing_rate"), percent_cell(entry, "technical_error_rate"),
            entry["sustainable_runs"] or "-", escape(entry["correctness_issue"]) or "ok"))
    lines += ["", "Tốc độ cao nhất mà mọi lượt, ở mức đó và mọi mức thấp hơn, đều đạt SLO:", ""]
    for (session, app), group in sorted(detail_groups(entries, ("session", "app_ref")).items()):
        best = highest_sustainable(group)
        lines.append(f"- `{session}` `{app}`: " + ("không mức nào" if best is None else f"{best} booking/s"))
    return lines


def stress_read_section(stages):
    if not stages:
        return []
    columns = ("achieved_rate", "p95_ms", "cpu_api_avg_pct", "cpu_database_avg_pct", "cpu_k6_avg_pct",
               "cpu_total_avg_pct", "cpu_seconds")
    lines = ["", "## S5 theo từng bậc", "",
             "CPU là phần trăm của cả máy (mọi vCPU), chỉ lấy các mẫu chắc chắn nằm trong bậc; cột \"Giây có CPU\" là "
             "độ dài phần đó (nhỏ nhất trong các lượt). Nếu CPU của k6 gần chạm trần trước API, bậc đó bị giới hạn bởi "
             "công cụ đo, không kết luận về API.", "",
             "| Phiên | Phiên bản | Bậc (req/s) | Lượt | Đạt (req/s) | p95 (ms) | Đạt SLO | CPU API | CPU DB | CPU k6 "
             "| CPU tổng | Giây có CPU |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    groups = detail_groups(stages, ("session", "scenario", "app_ref", "target_rate"))
    for key in sorted(groups, key=lambda key: (key[0], key[1], key[2], key[3] if isinstance(key[3], (int, float)) else -1)):
        session, _scenario, app, target = key
        rows = groups[key]
        entry = detail_entry(rows, columns)
        sustainable = [row.get("sustainable") for row in rows if isinstance(row.get("sustainable"), bool)]
        seconds = entry.get("cpu_seconds_min")
        lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            session, app, fmt(target), entry["runs"], cell(entry, "achieved_rate", 1), cell(entry, "p95_ms"),
            f"{sustainable.count(True)}/{len(sustainable)}" if sustainable else "-",
            cell(entry, "cpu_api_avg_pct", 1), cell(entry, "cpu_database_avg_pct", 1), cell(entry, "cpu_k6_avg_pct", 1),
            cell(entry, "cpu_total_avg_pct", 1), "-" if seconds is None else fmt(seconds, 0)))
    return lines


def overload_section(summary):
    entries = [entry for entry in summary if entry["scenario"] in ("overload", "overload-spike")]
    if not entries:
        return []
    lines = ["", "## S6 quá tải (E3)", "",
             "Request được nhận là 2xx; 429 là từ chối hợp lệ của throttling; lỗi là 5xx, timeout và status khác. Lượt "
             "spike lấy số liệu của cửa sổ spike. Lượt không hồi phục được ghi thời gian hồi phục bằng cả giai đoạn sau "
             "spike, tức là cận dưới. Chi tiết từng cửa sổ ở `windows.csv`.", "",
             "| Phiên | Phiên bản | Tải | Lượt | Gửi (req/s) | Goodput (2xx/s) | 429 | Lỗi | p95 request được nhận (ms) "
             "| Hồi phục (s) | Tính đúng |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for entry in entries:
        recovery = "-"
        if entry["recovered_runs"]:
            recovery = f"{cell(entry, 'recovery_seconds', 0)} (hồi phục {entry['recovered_runs']} lượt)"
        lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            entry["session"], entry["app_ref"], "spike" if entry["scenario"] == "overload-spike" else level_label(entry),
            entry["runs"], cell(entry, "offered_rps", 1), cell(entry, "goodput_rps", 1),
            percent_cell(entry, "rejected_rate"), percent_cell(entry, "failed_rate"), cell(entry, "accepted_p95_ms"),
            recovery, escape(entry["correctness_issue"]) or "ok"))
    return lines


def write_report(path, summary, comparison, context):
    lines = [
        "# Tổng hợp kết quả đo",
        "",
        f"- Tạo lúc: {dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- Nguồn: {', '.join(str(path) for path in context['inputs'])}",
        f"- Baseline: `{context['baseline']}`, chỉ so trong cùng một phiên đo (mỗi `matrix-*` là một phiên)",
        f"- Quy tắc: median của các lượt, ngoặc là min–max. Phiên bản vi phạm tính đúng bị loại dù nhanh hơn. "
        f"Chỉ kết luận khi mỗi bên có ít nhất {context['min_runs']} lượt và chênh lệch median lớn hơn khoảng "
        "min–max của cả hai bên.",
    ]
    if context["same_session"]:
        lines.append("- **Đã gộp mọi đầu vào thành một phiên theo `--same-session`**; chỉ hợp lệ khi chúng thật sự đo cùng phiên.")
    if context["without_baseline"]:
        lines.append("- Phiên không có baseline nên không so sánh: " + ", ".join(f"`{s}`" for s in context["without_baseline"]))
    problems = [(session, entry) for session, entry in context["matrix_entries"] if entry.get("status") != "completed"]
    if problems:
        lines += ["", "## Phiên bản đo không hoàn tất", "",
                  "Các lượt có summary vẫn nằm trong bảng; xem log của runner và các cột lỗi trước khi kết luận.", "",
                  "| Phiên | Phiên bản | Trạng thái | Lỗi |", "|---|---|---|---|"]
        for session, entry in problems:
            lines.append(f"| `{session}` | `{entry.get('appRef')}` | {entry.get('status')} | {escape(entry.get('error', '-'))} |")
    lines += [
        "", "## Từng nhóm", "",
        "| Phiên | Phiên bản | Kịch bản | VU / tốc độ | Lượt | Throughput (req/s) | GET p95 (ms) | POST p95 (ms) | Lỗi kỹ thuật | Tính đúng |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for entry in summary:
        # S6 reads include fast 429 answers; its own section reports the p95 of accepted requests instead.
        read_p95 = "-" if "read_p95_ms" in NOT_COMPARED.get(entry["scenario"], ()) else cell(entry, "read_p95_ms")
        lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            entry["session"], entry["app_ref"], entry["scenario"], level_label(entry), entry["runs"],
            cell(entry, "throughput_rps", 1), read_p95, cell(entry, "booking_p95_ms"),
            cell(entry, "technical_error_rate", 4), escape(entry["correctness_issue"]) or "ok"))
    if any("whole k6 run" in entry["throughput_basis"] for entry in summary):
        lines += ["", "Throughput của nhóm có cách tính `whole k6 run` chia cho toàn bộ thời gian chạy k6, "
                      "gồm cả setup và teardown, nên thấp hơn thực tế. Cột `throughput_basis` trong `runs.csv` ghi rõ cách tính."]
    if any(entry["scenario"] in OVERLOAD_SCENARIOS for entry in summary):
        lines += ["", "S2, S5 và S6 cố ý đẩy tải quá điểm bão hòa, nên 5xx và timeout ở đó là kết quả đo (lỗi kỹ thuật), "
                      "không phải vi phạm tính đúng; status lạ khác vẫn là vi phạm."]
    lines += hot_showtime_section(summary)
    lines += stress_read_section(context.get("stages", []))
    lines += overload_section(summary)
    if comparison:
        lines += ["", "## So với baseline cùng phiên", "",
                  "| Phiên | Phiên bản | Kịch bản | VU / tốc độ | Chỉ số | Baseline | Phiên bản này | Thay đổi | Kết luận |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for row in comparison:
            lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} | {} | {} |".format(
                row["session"], row["candidate_ref"], row["scenario"], level_label(row), row["label"],
                fmt(row["baseline_median"]), fmt(row["candidate_median"]),
                "-" if row["change_pct"] is None else f"{row['change_pct']:+.1f}%", row["verdict"]))
        rejected = sorted({(row["session"], row["candidate_ref"], row["correctness_issue"])
                           for row in comparison if row["verdict"].startswith(("rejected", "baseline invalid"))})
        if rejected:
            lines += ["", "Lý do loại:", ""] + [f"- `{session}` `{ref}`: {issue}" for session, ref, issue in rejected]
    if context["charts"]:
        lines += ["", "## Biểu đồ", ""] + [f"![{chart.stem}]({chart.name})" for chart in context["charts"]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def draw_charts(out_dir, summary, stages, windows=()):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is not installed; skipping charts", file=sys.stderr)
        return []
    charts = []
    labels = {column: label for column, _direction, label in COMPARED_METRICS}
    for session, scenario in sorted({(entry["session"], entry["scenario"]) for entry in summary}):
        entries = [entry for entry in summary
                   if (entry["session"], entry["scenario"]) == (session, scenario) and level_of(entry) is not None]
        by_rate = any(isinstance(entry["rate"], int) for entry in entries)
        for column in CHART_METRICS:
            if column in NOT_COMPARED.get(scenario, ()):
                continue
            series = [entry for entry in entries if entry.get(f"{column}_median") is not None]
            if not series:
                continue
            figure, axis = plt.subplots(figsize=(7, 4))
            for app in sorted({entry["app_ref"] for entry in series}):
                points = sorted((entry for entry in series if entry["app_ref"] == app), key=level_of)
                y = [entry[f"{column}_median"] for entry in points]
                low = [value - entry[f"{column}_min"] for value, entry in zip(y, points)]
                high = [entry[f"{column}_max"] - value for value, entry in zip(y, points)]
                rejected = any(entry["correctness_issue"] for entry in points)
                axis.errorbar([level_of(entry) for entry in points], y, yerr=[low, high], marker="o", capsize=4,
                              linestyle="--" if rejected else "-",
                              label=app + (" (vi phạm tính đúng)" if rejected else ""))
            if by_rate and column in ("bookings_per_s", "goodput_rps"):
                targets = sorted({level_of(entry) for entry in series})
                axis.plot(targets, targets, linestyle=":", color="grey", label="target")
            axis.set_title(f"{session} · {scenario}: {labels.get(column, column)}")
            axis.set_xlabel("target rate (/s)" if by_rate else "VU")
            axis.set_ylabel(labels.get(column, column))
            axis.grid(alpha=0.3)
            axis.legend()
            figure.tight_layout()
            chart = out_dir / f"chart-{safe(session)}-{scenario}-{column}.png"
            figure.savefig(chart, dpi=120)
            plt.close(figure)
            charts.append(chart)
    stage_groups = {}
    for row in stages:
        if row["target_rate"] is not None:
            stage_groups.setdefault((row["session"], row["scenario"], row["app_ref"], row["target_rate"]), []).append(row)
    def median_of(rows, column):
        stats = spread(number(row.get(column)) for row in rows)
        return stats["median"] if stats else None

    for session, scenario in sorted({key[:2] for key in stage_groups}):
        figure, (left, middle, right) = plt.subplots(1, 3, figsize=(16, 4))
        for app in sorted({key[2] for key in stage_groups if key[:2] == (session, scenario)}):
            targets = sorted(key[3] for key in stage_groups if key[:3] == (session, scenario, app))
            groups = [stage_groups[(session, scenario, app, target)] for target in targets]
            left.plot(targets, [median_of(rows, "achieved_rate") for rows in groups], marker="o", label=app)
            (line,) = middle.plot(targets, [median_of(rows, "p95_ms") for rows in groups], marker="o", label=app)
            right.plot(targets, [median_of(rows, "cpu_api_avg_pct") for rows in groups], marker="o",
                       color=line.get_color(), label=f"{app} API")
            right.plot(targets, [median_of(rows, "cpu_k6_avg_pct") for rows in groups], marker="x", linestyle=":",
                       color=line.get_color(), label=f"{app} k6")
        all_targets = sorted({key[3] for key in stage_groups if key[:2] == (session, scenario)})
        left.plot(all_targets, all_targets, linestyle="--", color="grey", label="target")
        left.set_title(f"{session} · {scenario}: achieved vs target rate")
        left.set_ylabel("achieved (req/s)")
        middle.set_title(f"{session} · {scenario}: GET p95 per stage")
        middle.set_ylabel("p95 (ms)")
        right.set_title(f"{session} · {scenario}: CPU per stage")
        right.set_ylabel("% of all vCPUs")
        for axis in (left, middle, right):
            axis.set_xlabel("target (req/s)")
            axis.grid(alpha=0.3)
            axis.legend()
        figure.tight_layout()
        chart = out_dir / f"chart-{safe(session)}-{scenario}-stages.png"
        figure.savefig(chart, dpi=120)
        plt.close(figure)
        charts.append(chart)

    spike_groups = {}
    for row in windows:
        if row.get("profile") == "spike":
            spike_groups.setdefault((row["session"], row["scenario"], row["app_ref"]), []).append(row)
    for session, scenario in sorted({key[:2] for key in spike_groups}):
        figure, (left, right) = plt.subplots(1, 2, figsize=(13, 4))
        for app in sorted({key[2] for key in spike_groups if key[:2] == (session, scenario)}):
            rows = spike_groups[(session, scenario, app)]
            order = list(dict.fromkeys(row["window"] for row in rows))
            per_window = [[row for row in rows if row["window"] == window] for window in order]
            left.plot(order, [median_of(group, "goodput") for group in per_window], marker="o", label=app)
            right.plot(order, [median_of(group, "accepted_p95_ms") for group in per_window], marker="o", label=app)
        left.set_title(f"{session} · {scenario}: goodput per window")
        left.set_ylabel("2xx/s")
        right.set_title(f"{session} · {scenario}: accepted p95 per window")
        right.set_ylabel("p95 (ms)")
        for axis in (left, right):
            axis.set_xlabel("window")
            axis.tick_params(axis="x", labelrotation=60)
            axis.grid(alpha=0.3)
            axis.legend()
        figure.tight_layout()
        chart = out_dir / f"chart-{safe(session)}-{scenario}-windows.png"
        figure.savefig(chart, dpi=120)
        plt.close(figure)
        charts.append(chart)
    return charts


def safe(value):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-") or "session"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="+", help="runner result, matrix-* or results directories")
    parser.add_argument("--out", type=pathlib.Path,
                        help="output directory (default: load-test/results/summary-<UTC time>)")
    parser.add_argument("--baseline", help=f"application ref used as baseline (default: {DEFAULT_BASELINE})")
    parser.add_argument("--min-runs", type=int, default=3, help="runs required on each side for a verdict")
    parser.add_argument("--same-session", action="store_true",
                        help="treat all inputs as one session; only for runs measured in the same session "
                             "without run-matrix.py")
    parser.add_argument("--no-charts", action="store_true", help="skip PNG charts")
    args = parser.parse_args(argv)

    found = discover(args.inputs, args.same_session)
    runs, stages, windows = collect(found)
    if not runs:
        raise SystemExit("no k6 run summaries found; pass a runner result, matrix-* or results directory")
    refs = sorted({row["app_ref"] for row in runs})
    baseline_ref = args.baseline or DEFAULT_BASELINE
    if args.baseline and args.baseline not in refs:
        raise SystemExit(f"baseline {args.baseline!r} is not in the results; refs found: {', '.join(refs)}")

    out_dir = args.out or pathlib.Path(__file__).resolve().parent / "results" / (
        "summary-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S"))
    out_dir.mkdir(parents=True, exist_ok=True)

    runs.sort(key=lambda row: (*sort_key(group_key(row)), row["repeat"]))
    summary = summarize(runs)
    comparison, without_baseline = compare(runs, baseline_ref, args.min_runs)
    write_csv(out_dir / "runs.csv", runs, list(BASE_COLUMNS) + sorted(
        {column for row in runs for column in row if column.startswith("count_")}))
    write_csv(out_dir / "summary.csv", summary)
    write_csv(out_dir / "comparison.csv", comparison)
    if stages:
        write_csv(out_dir / "stages.csv", stages)
    if windows:
        write_csv(out_dir / "windows.csv", windows)
    charts = [] if args.no_charts else draw_charts(out_dir, summary, stages, windows)
    write_report(out_dir / "report.md", summary, comparison, {
        "inputs": args.inputs, "baseline": baseline_ref, "min_runs": args.min_runs,
        "same_session": args.same_session, "without_baseline": without_baseline,
        "matrix_entries": found.matrix_entries, "charts": charts, "stages": stages,
    })
    print(f"{len(runs)} runs in {len(summary)} groups across {len({row['session'] for row in runs})} session(s), "
          f"baseline {baseline_ref}; output: {out_dir}")
    return out_dir


if __name__ == "__main__":
    main()
