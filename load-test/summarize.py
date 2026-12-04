#!/usr/bin/env python3
"""Summarize load-test evidence into comparison tables and charts (Phase 2).

Inputs can be a runner result directory (holding ``environment.json``), a ``matrix-*`` directory
(its ``matrix.json`` points at the result directory of each application ref) or a parent folder such as
``load-test/results``; everything below it is discovered.

Rules follow docs/phase-2/ke-hoach.md:
- a session is one ``run-matrix.py`` run (one Kaggle session); variants are only compared with the
  baseline measured in the same session, and runs of different sessions are never pooled;
- each (session, application ref, scenario, VU level) group reports the median of its runs with the
  min-max range; p95 values of different runs are never pooled;
- a variant that breaks correctness (unexpected statuses, failed checks, deadlocks, server errors,
  more than one contention winner) is rejected whatever its speed; its numbers stay in the tables;
- otherwise it is better or worse only when the gap between medians is larger than the min-max range
  of both groups and each side has at least ``--min-runs`` runs.

Outputs (in ``--out``): runs.csv, summary.csv, comparison.csv, stages.csv (S5 per-stage rows),
report.md and, when matplotlib is installed, PNG charts.
"""

import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import statistics
import sys

RUN_NAME = re.compile(r"^(?P<scenario>[a-z0-9-]+?)-(?:(?P<vus>\d+)vu-)?run(?P<repeat>\d+)$")
DEFAULT_BASELINE = "phase-1-baseline"

# Column, direction used by the comparison ("higher"/"lower" is better), label for reports.
COMPARED_METRICS = (
    ("throughput_rps", "higher", "Throughput (req/s)"),
    ("bookings_per_s", "higher", "Successful bookings/s"),
    ("max_sustainable_rate", "higher", "Max sustainable rate (req/s)"),
    ("read_p95_ms", "lower", "GET p95 (ms)"),
    ("booking_p95_ms", "lower", "POST booking p95 (ms)"),
    ("technical_error_rate", "lower", "Technical error rate"),
    ("dropped_iterations", "lower", "Dropped iterations"),
    ("deadlocks", "lower", "Deadlocks"),
)
CHART_METRICS = ("throughput_rps", "read_p95_ms", "booking_p95_ms", "technical_error_rate")
IDENTITY_COLUMNS = ("session", "app_ref", "app_commit", "scenario", "vus", "repeat", "result_dir")
BASE_COLUMNS = IDENTITY_COLUMNS + (
    "throughput_rps", "throughput_basis", "measure_seconds", "requests", "bookings_per_s", "max_sustainable_rate",
    "read_p50_ms", "read_p95_ms", "read_p99_ms",
    "booking_p50_ms", "booking_p95_ms", "booking_p99_ms",
    "technical_error_rate", "business_error_rate", "unexpected", "checks_rate",
    "dropped_iterations", "deadlocks", "correctness_issue", "failed_thresholds",
    "cpu_api_avg_pct", "cpu_api_max_pct", "cpu_database_avg_pct", "cpu_k6_avg_pct", "rss_api_max_mib",
    "lock_waiters_max", "active_connections_avg",
)
TEXT_COLUMNS = set(IDENTITY_COLUMNS) | {"throughput_basis", "correctness_issue", "failed_thresholds"}
STANDARD_COUNTERS = {
    "data_received", "data_sent", "http_reqs", "iterations", "measured_requests",
    "measured_unexpected", "dropped_iterations",
}
# Counters whose name says the outcome is wrong; any non-zero value is a correctness violation.
VIOLATION_COUNTER = re.compile(r"^(unexpected_.+|.+_server_errors|.+_deadlocks)$")
# Successful bookings per scenario, used for bookings_per_s.
BOOKING_SUCCESS_COUNTERS = ("overlap_success_bookings", "booking_winners")
GROUP_KEYS = ("session", "app_ref", "scenario", "vus")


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

def read_resources(path):
    row = {}
    if not path.exists():
        return row
    samples = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            if record.get("available") not in ("True", "true", "1"):
                continue
            group = samples.setdefault(record["group"], {"cpu": [], "rss": []})
            for key, column in (("cpu", "cpuPercentMachine"), ("rss", "summedRssMiB")):
                try:
                    group[key].append(float(record[column]))
                except (KeyError, TypeError, ValueError):
                    pass
    for group, values in samples.items():
        # The first sample has no previous reading, so its CPU is always zero.
        cpu = values["cpu"][1:] or values["cpu"]
        if cpu and group in ("api", "database", "k6"):
            row[f"cpu_{group}_avg_pct"] = statistics.fmean(cpu)
        if cpu and group == "api":
            row["cpu_api_max_pct"] = max(cpu)
        if values["rss"] and group == "api":
            row["rss_api_max_mib"] = max(values["rss"])
    return row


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
    if (row.get("unexpected") or 0) > 0:
        issues.append("unexpected statuses")
    if row.get("checks_rate") is not None and row["checks_rate"] < 1:
        issues.append("failed checks")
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
    row.update(read_resources(result_dir / f"{name}-resources.csv"))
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
    row["correctness_issue"] = "; ".join(correctness_issues(scenario, row, summary))
    row["failed_thresholds"] = "; ".join(failed_thresholds(summary))
    stages = []
    for stage in document.get("stages", []) or []:
        stages.append({
            "session": session, "app_ref": row["app_ref"], "scenario": scenario, "repeat": row["repeat"],
            "target_rate": stage.get("targetRate"), "achieved_rate": stage.get("achievedRate"),
            "p50_ms": stage.get("p50Ms"), "p95_ms": stage.get("p95Ms"), "p99_ms": stage.get("p99Ms"),
            "technical_error_rate": stage.get("technicalErrorRate"), "missing_rate": stage.get("missingRate"),
            "unexpected": stage.get("unexpectedStatuses"), "sustainable": stage.get("sustainable"),
        })
    return row, stages


def collect(found):
    runs, stages = [], []
    for result_dir, session in sorted(found.result_dirs.items()):
        environment = load_json(result_dir / "environment.json")
        for summary_path in sorted(result_dir.glob("*.json")):
            match = RUN_NAME.match(summary_path.stem)
            if match:
                row, stage_rows = read_run(result_dir, session, environment, summary_path, match)
                runs.append(row)
                stages.extend(stage_rows)
    return runs, stages


# ---------------------------------------------------------------- aggregation

def group_key(row):
    return tuple(row[key] for key in GROUP_KEYS)


def sort_key(key):
    session, app, scenario, vus = key
    return session, scenario, vus if isinstance(vus, int) else -1, app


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
                group_session, app, scenario, vus = key
                cand_key = (session, candidate_ref, scenario, vus)
                if group_session != session or app != baseline_ref or cand_key not in groups:
                    continue
                base_rows, cand_rows = groups[key], groups[cand_key]
                base_issue, cand_issue = group_issue(base_rows), group_issue(cand_rows)
                # Every run on both sides must divide by the same kind of window, or the ratio means nothing.
                throughput_kinds = {throughput_kind(row["throughput_basis"]) for row in base_rows + cand_rows
                                    if row.get("throughput_rps") is not None}
                for column, direction, label in COMPARED_METRICS:
                    base = spread(row.get(column) for row in base_rows)
                    cand = spread(row.get(column) for row in cand_rows)
                    if base is None and cand is None:
                        continue
                    change = None
                    if base and cand and base["median"]:
                        change = (cand["median"] - base["median"]) / abs(base["median"]) * 100
                    comparison.append({
                        "session": session, "scenario": scenario, "vus": vus, "metric": column, "label": label,
                        "better_when": direction, "baseline_ref": baseline_ref,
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


def escape(text):
    return str(text).replace("|", "\\|")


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
                  "Các phiên bản này không có số liệu trong bảng; xem log của runner trước khi kết luận.", "",
                  "| Phiên | Phiên bản | Trạng thái | Lỗi |", "|---|---|---|---|"]
        for session, entry in problems:
            lines.append(f"| `{session}` | `{entry.get('appRef')}` | {entry.get('status')} | {escape(entry.get('error', '-'))} |")
    lines += [
        "", "## Từng nhóm", "",
        "| Phiên | Phiên bản | Kịch bản | VU | Lượt | Throughput (req/s) | GET p95 (ms) | POST p95 (ms) | Lỗi kỹ thuật | Tính đúng |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for entry in summary:
        lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            entry["session"], entry["app_ref"], entry["scenario"], entry["vus"] or "-", entry["runs"],
            cell(entry, "throughput_rps", 1), cell(entry, "read_p95_ms"), cell(entry, "booking_p95_ms"),
            cell(entry, "technical_error_rate", 4), escape(entry["correctness_issue"]) or "ok"))
    if any("whole k6 run" in entry["throughput_basis"] for entry in summary):
        lines += ["", "Throughput của nhóm có cách tính `whole k6 run` chia cho toàn bộ thời gian chạy k6, "
                      "gồm cả setup và teardown, nên thấp hơn thực tế. Cột `throughput_basis` trong `runs.csv` ghi rõ cách tính."]
    if comparison:
        lines += ["", "## So với baseline cùng phiên", "",
                  "| Phiên | Phiên bản | Kịch bản | VU | Chỉ số | Baseline | Phiên bản này | Thay đổi | Kết luận |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for row in comparison:
            lines.append("| `{}` | `{}` | {} | {} | {} | {} | {} | {} | {} |".format(
                row["session"], row["candidate_ref"], row["scenario"], row["vus"] or "-", row["label"],
                fmt(row["baseline_median"]), fmt(row["candidate_median"]),
                "-" if row["change_pct"] is None else f"{row['change_pct']:+.1f}%", row["verdict"]))
        rejected = sorted({(row["session"], row["candidate_ref"], row["correctness_issue"])
                           for row in comparison if row["verdict"].startswith(("rejected", "baseline invalid"))})
        if rejected:
            lines += ["", "Lý do loại:", ""] + [f"- `{session}` `{ref}`: {issue}" for session, ref, issue in rejected]
    if context["charts"]:
        lines += ["", "## Biểu đồ", ""] + [f"![{chart.stem}]({chart.name})" for chart in context["charts"]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def draw_charts(out_dir, summary, stages):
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
                   if (entry["session"], entry["scenario"]) == (session, scenario) and entry["vus"] != ""]
        for column in CHART_METRICS:
            series = [entry for entry in entries if entry.get(f"{column}_median") is not None]
            if not series:
                continue
            figure, axis = plt.subplots(figsize=(7, 4))
            for app in sorted({entry["app_ref"] for entry in series}):
                points = sorted((entry for entry in series if entry["app_ref"] == app), key=lambda entry: entry["vus"])
                y = [entry[f"{column}_median"] for entry in points]
                low = [value - entry[f"{column}_min"] for value, entry in zip(y, points)]
                high = [entry[f"{column}_max"] - value for value, entry in zip(y, points)]
                rejected = any(entry["correctness_issue"] for entry in points)
                axis.errorbar([entry["vus"] for entry in points], y, yerr=[low, high], marker="o", capsize=4,
                              linestyle="--" if rejected else "-",
                              label=app + (" (vi phạm tính đúng)" if rejected else ""))
            axis.set_title(f"{session} · {scenario}: {labels.get(column, column)}")
            axis.set_xlabel("VU")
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
    for session, scenario in sorted({key[:2] for key in stage_groups}):
        figure, (left, right) = plt.subplots(1, 2, figsize=(11, 4))
        for app in sorted({key[2] for key in stage_groups if key[:2] == (session, scenario)}):
            targets = sorted(key[3] for key in stage_groups if key[:3] == (session, scenario, app))
            achieved = [spread(row["achieved_rate"] for row in stage_groups[(session, scenario, app, t)]) for t in targets]
            p95 = [spread(row["p95_ms"] for row in stage_groups[(session, scenario, app, t)]) for t in targets]
            left.plot(targets, [s["median"] if s else None for s in achieved], marker="o", label=app)
            right.plot(targets, [s["median"] if s else None for s in p95], marker="o", label=app)
        all_targets = sorted({key[3] for key in stage_groups if key[:2] == (session, scenario)})
        left.plot(all_targets, all_targets, linestyle="--", color="grey", label="target")
        left.set_title(f"{session} · {scenario}: achieved vs target rate")
        left.set_xlabel("target (req/s)")
        left.set_ylabel("achieved (req/s)")
        right.set_title(f"{session} · {scenario}: GET p95 per stage")
        right.set_xlabel("target (req/s)")
        right.set_ylabel("p95 (ms)")
        for axis in (left, right):
            axis.grid(alpha=0.3)
            axis.legend()
        figure.tight_layout()
        chart = out_dir / f"chart-{safe(session)}-{scenario}-stages.png"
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
    runs, stages = collect(found)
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
    charts = [] if args.no_charts else draw_charts(out_dir, summary, stages)
    write_report(out_dir / "report.md", summary, comparison, {
        "inputs": args.inputs, "baseline": baseline_ref, "min_runs": args.min_runs,
        "same_session": args.same_session, "without_baseline": without_baseline,
        "matrix_entries": found.matrix_entries, "charts": charts,
    })
    print(f"{len(runs)} runs in {len(summary)} groups across {len({row['session'] for row in runs})} session(s), "
          f"baseline {baseline_ref}; output: {out_dir}")
    return out_dir


if __name__ == "__main__":
    main()
