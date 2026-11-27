import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from run_social_test import ensure_ollama, main, queue_codex_review


class SocialTestRunnerTests(unittest.TestCase):
    def test_running_server_is_reused(self):
        with patch("run_social_test.installed_models", return_value={"gemma4:12b"}):
            with patch("run_social_test.subprocess.Popen") as launch:
                self.assertEqual(ensure_ollama(Path("unused.log")), {"gemma4:12b"})
        launch.assert_not_called()

    def test_starts_portable_server_with_its_model_directory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "ollama.exe"
            executable.touch()
            model_dir = root / "models"
            model_dir.mkdir()
            with (patch("run_social_test.PORTABLE_OLLAMA", executable),
                  patch("run_social_test.PORTABLE_MODELS", model_dir),
                  patch.dict("run_social_test.os.environ", {}, clear=True),
                  patch("run_social_test.installed_models", side_effect=[None, {"gemma4:12b"}]),
                  patch("run_social_test.subprocess.Popen") as launch,
                  redirect_stdout(io.StringIO())):
                self.assertEqual(ensure_ollama(root / "server.log"), {"gemma4:12b"})
        self.assertEqual(launch.call_args.args[0], [str(executable), "serve"])
        self.assertEqual(launch.call_args.kwargs["env"]["OLLAMA_MODELS"], str(model_dir))
        self.assertEqual(launch.call_args.kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11434")

    def test_modes_forward_benchmark_flags_and_preserve_the_exit_code(self):
        modes = (([], "quick", "--diagnose-promise-keeping"),
                 (["--full"], "full", "--diagnose-promise-keeping"),
                 (["--cost-sweep"], "cost_sweep", "--cost-sweep"))
        for args, mode, flag in modes:
            with self.subTest(mode=mode):
                with (patch("run_social_test.ensure_ollama", return_value={"gemma4:12b"}),
                      patch("run_social_test.subprocess.run") as run,
                      redirect_stdout(io.StringIO())):
                    run.return_value.returncode = 7
                    self.assertEqual(main([*args, "--no-codex"]), 7)
                command = run.call_args.args[0]
                self.assertIn(flag, command)
                self.assertIn(f"social_benchmark_{mode}_", command[command.index("--out") + 1])
                if mode == "quick":
                    self.assertEqual(command[-2:], ["--seeds", "17"])
                else:
                    self.assertNotIn("--seeds", command)

    def test_missing_model_exits_before_running_the_benchmark(self):
        error = io.StringIO()
        with (patch("run_social_test.ensure_ollama", return_value={"phi4-mini:3.8b"}),
              patch("run_social_test.subprocess.run") as run,
              redirect_stderr(error)):
            self.assertEqual(main(["--no-codex"]), 1)
        run.assert_not_called()
        self.assertIn("gemma4:12b", error.getvalue())

    def test_runner_queues_review_after_benchmark_exit(self):
        with (patch("run_social_test.ensure_ollama", return_value={"gemma4:12b"}),
              patch("run_social_test.subprocess.run") as run,
              patch("run_social_test.queue_codex_review") as review,
              redirect_stdout(io.StringIO())):
            run.return_value.returncode = 1
            self.assertEqual(main(["--cost-sweep"]), 1)
        command = run.call_args.args[0]
        report = Path(command[command.index("--out") + 1])
        review.assert_called_once_with(report, 1, 18)

    def test_runner_forwards_resume_report(self):
        with (patch("run_social_test.ensure_ollama", return_value={"gemma4:12b"}),
              patch("run_social_test.subprocess.run") as run,
              redirect_stdout(io.StringIO())):
            run.return_value.returncode = 0
            self.assertEqual(main(["--cost-sweep", "--resume", "partial.json", "--no-codex"]), 0)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--resume") + 1], str(Path("partial.json").resolve()))

    def test_scored_modes_use_distinct_report_names_and_reach_the_benchmark(self):
        for mode in ("advisory", "hybrid"):
            with self.subTest(mode=mode):
                with (patch("run_social_test.ensure_ollama", return_value={"gemma4:12b"}),
                      patch("run_social_test.subprocess.run") as run,
                      redirect_stdout(io.StringIO())):
                    run.return_value.returncode = 0
                    self.assertEqual(main(["--cost-sweep", "--decision-mode", mode, "--no-codex"]), 0)
                command = run.call_args.args[0]
                self.assertEqual(command[command.index("--decision-mode") + 1], mode)
                self.assertIn(f"social_benchmark_cost_sweep_{mode}_", command[command.index("--out") + 1])

    def test_custom_content_is_forwarded_and_uses_its_case_count(self):
        from society.content import DEFAULT_CONTENT_PATH
        content = DEFAULT_CONTENT_PATH.with_name("workshop_mutual_aid.json")
        with (patch("run_social_test.ensure_ollama", return_value={"gemma4:12b"}),
              patch("run_social_test.subprocess.run") as run,
              patch("run_social_test.queue_codex_review") as review,
              redirect_stdout(io.StringIO())):
            run.return_value.returncode = 0
            self.assertEqual(main(["--cost-sweep", "--decision-mode", "hybrid", "--content", str(content)]), 0)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--content") + 1], str(content.resolve()))
        self.assertEqual(review.call_args.args[2], 12)

    def test_general_value_sweep_runs_twelve_decisions(self):
        with (patch("run_social_test.ensure_ollama", return_value={"gemma4:12b"}),
              patch("run_social_test.subprocess.run") as run,
              patch("run_social_test.queue_codex_review") as review,
              redirect_stdout(io.StringIO())):
            run.return_value.returncode = 0
            self.assertEqual(main(["--value-sweep", "--decision-mode", "advisory"]), 0)
        command = run.call_args.args[0]
        self.assertIn("--value-sweep", command)
        self.assertEqual(command[command.index("--decision-mode") + 1], "advisory")
        self.assertEqual(review.call_args.args[2], 12)

    def test_review_targets_the_configured_thread_with_the_exact_report(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config.json"
            wrapper = root / "codex.exe"
            wrapper.touch()
            thread = "00000000-0000-4000-8000-000000000001"
            config.write_text(json.dumps({"thread_id": thread, "codex_executable": str(wrapper)}),
                              encoding="utf8")
            report = root / "report.json"
            with (patch("run_social_test.CODEX_REVIEW_CONFIG", config),
                  patch("run_social_test.subprocess.run") as run,
                  patch.dict("run_social_test.os.environ", {"USERPROFILE": str(root),
                                                            "CODEX_HOME": str(root / ".codex-second-account")}),
                  redirect_stdout(io.StringIO())):
                run.return_value.returncode = 0
                queue_codex_review(report, 0, 18)
            command = run.call_args.args[0]
            self.assertEqual(command[:5], [str(wrapper), "queue", "--thread", thread, "--message"])
            self.assertIn(str(report), command[5])
            self.assertIn("expected 18 decisions", command[5])
            self.assertIn("exit code 0", command[5])
            self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], str(root / ".codex"))

    @unittest.skipUnless(os.name == "nt", "Windows desktop package discovery")
    def test_review_recovers_stale_desktop_executable_without_path_entry(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config.json"
            installed = root / "new-package"
            wrapper = installed / "app" / "resources" / "codex.exe"
            wrapper.parent.mkdir(parents=True)
            wrapper.touch()
            config.write_text(json.dumps({
                "thread_id": "00000000-0000-4000-8000-000000000001",
                "codex_executable": str(root / "stale-package" / "codex.exe"),
                "account": 1,
            }), encoding="utf8")
            with (patch("run_social_test.CODEX_REVIEW_CONFIG", config),
                  patch("run_social_test.shutil.which", side_effect=lambda name: "powershell.exe" if name == "powershell.exe" else None),
                  patch("run_social_test.subprocess.run", side_effect=[
                      SimpleNamespace(returncode=0, stdout=str(installed) + "\n"),
                      SimpleNamespace(returncode=0),
                  ]) as run,
                  patch.dict("run_social_test.os.environ", {"USERPROFILE": str(root)}),
                  redirect_stdout(io.StringIO())):
                queue_codex_review(root / "report.json", 0, 18)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.args[0][:2], [str(wrapper), "queue"])
            self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], str(root / ".codex"))

    def test_unconfigured_review_does_not_invoke_codex(self):
        with TemporaryDirectory() as directory:
            with (patch("run_social_test.CODEX_REVIEW_CONFIG", Path(directory) / "missing.json"),
                  patch("run_social_test.subprocess.run") as run):
                queue_codex_review(Path("report.json"), 0, 4)
        run.assert_not_called()
