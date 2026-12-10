import importlib.util
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock


MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "run-matrix.py"
SPEC = importlib.util.spec_from_file_location("run_matrix", MODULE_PATH)
run_matrix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run_matrix)


class RunMatrixTest(unittest.TestCase):

    def test_safe_name_normalizes_branch_separators(self):
        self.assertEqual(
            "feature-phase2-idempotency",
            run_matrix.safe_name("feature/phase2-idempotency"),
        )

    def test_resolve_ref_finds_baseline_tag(self):
        expected = run_matrix.git_value(
            run_matrix.HARNESS_ROOT,
            "rev-parse",
            "phase-1-baseline^{commit}",
        )
        self.assertEqual(
            expected,
            run_matrix.resolve_ref(run_matrix.HARNESS_ROOT, "phase-1-baseline"),
        )

    @mock.patch.object(run_matrix, "git_value", return_value="")
    @mock.patch.object(run_matrix, "run")
    def test_fresh_app_checkout_uses_a_normal_clone(self, run_command, _git_value):
        with tempfile.TemporaryDirectory() as temporary_directory:
            app_dir = pathlib.Path(temporary_directory) / "app"

            def create_checkout(command, **_kwargs):
                if command[:2] == ["git", "clone"]:
                    (app_dir / ".git").mkdir(parents=True)

            run_command.side_effect = create_checkout
            run_matrix.ensure_app_checkout("https://example.test/repo.git", app_dir)

        clone_command = run_command.call_args_list[0].args[0]
        self.assertEqual(["git", "clone"], clone_command[:2])
        self.assertNotIn("--no-checkout", clone_command)

    @mock.patch.object(run_matrix, "run")
    @mock.patch.object(
        run_matrix,
        "postgres_values",
        return_value=("db.example.com", "5432", "cinema", "cinema"),
    )
    def test_database_reset_rejects_non_load_test_database(self, _values, run_command):
        with self.assertRaisesRegex(RuntimeError, "refusing to reset"):
            run_matrix.reset_test_schema("psql")
        run_command.assert_not_called()

    @mock.patch.dict("os.environ", {"PGPASSWORD": "secret"}, clear=False)
    @mock.patch.object(run_matrix, "run")
    @mock.patch.object(
        run_matrix,
        "postgres_values",
        return_value=("127.0.0.1", "5432", "cinema_load_e7", "cinema_load"),
    )
    def test_database_reset_allows_local_load_test_database(self, _values, run_command):
        run_matrix.reset_test_schema("custom-psql")
        command = run_command.call_args.args[0]
        environment = run_command.call_args.kwargs["env"]
        self.assertEqual("custom-psql", command[0])
        self.assertIn("DROP SCHEMA IF EXISTS public CASCADE", command[-1])
        self.assertEqual("phase2-matrix", environment["PGAPPNAME"])

    def test_bookings_read_scenarios_use_the_large_seed(self):
        for scenario in ("bookings-read", "admin-bookings-read"):
            self.assertEqual("large", run_matrix.resolve_seed_scope("auto", scenario))
            _parser, args = run_matrix.parse_args(["--app-ref", "phase-2-query", "--scenario", scenario])
            self.assertEqual(scenario, args.scenario)

    def test_overlap_uses_all_seed_scope_and_forwards_scenario_to_runner(self):
        self.assertEqual("all", run_matrix.resolve_seed_scope("auto", "overlap"))
        _parser, args = run_matrix.parse_args([
            "--app-ref", "phase-1-baseline",
            "--scenario", "overlap",
            "--levels", "25", "50",
        ])
        self.assertEqual("overlap", args.scenario)
        self.assertEqual([25, 50], args.levels)

    @mock.patch.object(run_matrix, "result_directories")
    @mock.patch.object(run_matrix.subprocess, "run")
    def test_failed_measurement_keeps_its_result_directory(self, run_command, directories):
        with tempfile.TemporaryDirectory() as temporary_directory:
            result_dir = pathlib.Path(temporary_directory) / "results"
            directories.side_effect = [set(), {result_dir}]
            run_command.return_value.returncode = 99
            args = SimpleNamespace(
                scenario="overlap", levels=[25], repeats=3,
                database_pid=123, skip_postgres=False, skip_prometheus=False,
            )

            self.assertEqual(
                (result_dir, 99),
                run_matrix.run_measurement(args, {}, "phase-2-share-lock", "commit", 456),
            )

    def test_instances_default_to_a_direct_api_and_accept_two(self):
        _, args = run_matrix.parse_args(["--app-ref", "phase-2-final"])
        self.assertEqual(0, args.instances)
        _, args = run_matrix.parse_args([
            "--app-ref", "phase-2-final", "--instances", "2", "--database-cpus", "2",
        ])
        self.assertEqual((2, ["0", "1"], "3", "2,3", "2"),
                         (args.instances, args.api_cpus, args.nginx_cpu, args.k6_cpus, args.database_cpus))

    def test_nginx_config_lists_each_instance_without_retries(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            runtime = pathlib.Path(temporary_directory) / "nginx"
            text = run_matrix.write_nginx_config(runtime, 8080, [8081, 8082]).read_text(encoding="utf-8")
        self.assertIn("server 127.0.0.1:8081 max_fails=0;", text)
        self.assertIn("server 127.0.0.1:8082 max_fails=0;", text)
        self.assertIn("listen 127.0.0.1:8080;", text)
        self.assertIn("proxy_next_upstream off;", text)
        self.assertEqual([8081, 8082], [run_matrix.instance_port(8080, index) for index in range(2)])

    @mock.patch.object(run_matrix, "result_directories")
    @mock.patch.object(run_matrix.subprocess, "run")
    def test_instances_pin_the_runner_and_pass_every_api_pid(self, run_command, directories):
        result_dir = pathlib.Path("results")
        directories.side_effect = [set(), {result_dir}]
        run_command.return_value.returncode = 0
        args = SimpleNamespace(
            scenario="stress-read", levels=[2], repeats=3, database_pid=123,
            skip_postgres=False, skip_prometheus=False, instances=2, k6_cpus="2,3",
        )
        run_matrix.run_measurement(args, {}, "phase-2-final", "commit", [11, 22])
        command = run_command.call_args.args[0]
        self.assertEqual(["taskset", "-c", "2,3"], command[:3])
        start = command.index("--api-pid")
        self.assertEqual(["11", "22"], command[start + 1:start + 3])

    def test_failed_variant_is_recorded_and_next_variant_runs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = pathlib.Path(temporary_directory)
            results = root / "load-test" / "results"
            app_dir = root / "app"
            results.mkdir(parents=True)
            first = results / "first"
            second = results / "second"
            first.mkdir()
            second.mkdir()
            args = SimpleNamespace(
                app_ref=["phase-2-share-lock", "phase-2-seat-lock"],
                repo_url="unused", app_dir=app_dir, scenario="overlap",
                seed_scope="auto", levels=[25], repeats=3, database_pid=123,
                psql="psql", port=8080, movie_count=10, deleted_count=1,
                api_timeout=1,
            )
            process = mock.Mock(pid=456)
            process.poll.return_value = 0
            path_exists = pathlib.Path.exists

            with mock.patch.object(run_matrix, "HARNESS_ROOT", root), \
                    mock.patch.object(run_matrix, "RESULTS_ROOT", results), \
                    mock.patch.object(run_matrix, "parse_args", return_value=(mock.Mock(), args)), \
                    mock.patch.object(pathlib.Path, "exists", autospec=True,
                                      side_effect=lambda path: str(path) == "/proc/self/stat" or path_exists(path)), \
                    mock.patch.object(run_matrix, "git_value", side_effect=["", "harness-commit"]), \
                    mock.patch.object(run_matrix, "ensure_app_checkout"), \
                    mock.patch.object(run_matrix, "checkout_ref", return_value="app-commit"), \
                    mock.patch.object(run_matrix, "reset_test_schema"), \
                    mock.patch.object(run_matrix, "build_application", return_value=root / "app.jar"), \
                    mock.patch.object(run_matrix.subprocess, "Popen", return_value=process), \
                    mock.patch.object(run_matrix, "wait_for_api"), \
                    mock.patch.object(run_matrix, "seed_application", return_value={}), \
                    mock.patch.object(run_matrix, "seed_evidence", return_value={}), \
                    mock.patch.object(run_matrix, "run_measurement",
                                      side_effect=[(first, 99), (second, 0)]) as measure:
                with self.assertRaisesRegex(SystemExit, "measurements failed"):
                    run_matrix.main()

            self.assertEqual(2, measure.call_count)
            manifest = next(results.glob("matrix-*/matrix.json"))
            entries = json.loads(manifest.read_text(encoding="utf-8"))["applications"]
            self.assertEqual(["failed", "completed"], [entry["status"] for entry in entries])
            self.assertEqual(
                [str(first.relative_to(root)), str(second.relative_to(root))],
                [entry["resultDirectory"] for entry in entries],
            )


if __name__ == "__main__":
    unittest.main()
