from contextlib import redirect_stderr, redirect_stdout
import importlib.util
from io import StringIO
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import ANY, call, patch


spec = importlib.util.spec_from_file_location("android_runner", Path(__file__).resolve().parents[1] / "android_runner.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class RunnerTests(unittest.TestCase):
    def parse(self, *argv):
        return runner.parser().parse_args(["--session", "chat-one", *argv])

    def test_emulator_api_and_port_configuration_stay_in_sync(self):
        def read_config(name):
            source = (runner.ROOT / name).read_text(encoding="utf-8")
            return re.sub(r"(?m)^[ \t]*#.*$", "", source)

        dockerfile = read_config("Dockerfile")
        compose = read_config("compose.yaml")
        entrypoint = read_config("entrypoint.sh")
        api = str(runner.ANDROID_API)
        api_variable = "${ANDROID_API}"
        system_image = r'"system-images;android-([^;"]+);'
        api_checks = [
            ("Dockerfile API default", dockerfile, r"^ARG[ \t]+ANDROID_API=(\d+)$", api),
            ("Compose build API", compose, r'^\s*ANDROID_API:[ \t]*["\']?(\d+)["\']?[ \t]*$', api),
            ("Compose image tag", compose, r"^\s*image:[ \t]*codex-android-emulator:api(\d+)[ \t]*$", api),
            ("Dockerfile runtime API", dockerfile.replace("\\\n", " "),
             r"^ENV[ \t]+.*\bANDROID_API=(\S+)", api_variable),
            ("Dockerfile system image", dockerfile, system_image, api_variable),
            ("Entrypoint system image", entrypoint, system_image, api_variable),
        ]
        for setting, source, pattern, expected in api_checks:
            with self.subTest(setting=setting):
                self.assertEqual(re.findall(pattern, source, re.MULTILINE), [expected])

        ports = re.findall(r"^exec[ \t]+emulator\b.*[ \t]-port[ \t]+(\d+)\b",
                           entrypoint.replace("\\\n", " "), re.MULTILINE)
        self.assertEqual([f"emulator-{port}" for port in ports], [runner.SERIAL], "Entrypoint emulator port")

        healthcheck = "\n".join(re.findall(r"^[ \t]+test:[^\n]*", compose, re.MULTILINE))
        serials = re.findall(r"\badb\b(?:[ \t]+-s[ \t]+([^\s\"']+))?", healthcheck)
        self.assertEqual(set(serials), {runner.SERIAL}, "Compose health-check ADB targets")

    def test_session_names_and_remote_context_isolation(self):
        for name in ["../other", "Chat One", "-p-other", "", "x" * 41]:
            with self.assertRaises(runner.RunnerError):
                runner.Runner(name)
        one = runner.Runner("chat-one", context="ssh-linux")
        two = runner.Runner("chat-two", context="ssh-linux")
        self.assertEqual(one.docker, ["docker", "--context", "ssh-linux"])
        self.assertEqual(one.compose[-1], "codex-android-chat-one")
        self.assertNotEqual(one.compose, two.compose)

    def test_start_refuses_to_replace_device(self):
        service = runner.Runner("chat-one")
        with patch.object(service, "container", return_value="existing"), patch.object(service, "run") as run:
            with self.assertRaises(runner.RunnerError):
                service.execute(self.parse("start"))
            run.assert_not_called()

    def test_start_waits_for_a_valid_ui_hierarchy_after_compose_is_healthy(self):
        service = runner.Runner("chat-one")
        stdout = StringIO()
        null_root = runner.UI_DUMP_NULL_ROOT.encode()
        idle = b"ERROR: could not get idle state."
        replies = iter([null_root, b"", idle, b"", null_root, b"", b"", b"<hierarchy><node/></hierarchy>", b""])

        def adb_reply(*args, **kwargs):
            run.assert_called_once()
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(kwargs["container"], "container-id")
            return next(replies)

        with patch.object(service, "container", side_effect=[None, "container-id"]) as lookup, \
                patch.object(service, "run") as run, patch.object(service, "adb", side_effect=adb_reply) as adb, \
                patch.object(runner, "monotonic", return_value=10), patch.object(runner, "sleep") as sleep, \
                redirect_stdout(stdout):
            service.execute(self.parse("start", "--timeout", "30"))

        self.assertEqual(lookup.call_args_list, [call(required=False), call(timeout=30)])
        self.assertEqual(sleep.call_args_list, [call(3)] * 3)
        self.assertEqual(adb.call_count, 9)
        read = adb.call_args_list[-2]
        remote = shlex.split(adb.call_args_list[-3].args[1])[2]
        self.assertEqual(read, call("exec-out", "cat", remote, capture=True, container="container-id", timeout=30))
        self.assertEqual(adb.call_args, call("shell", f"rm -f {remote}", container="container-id", timeout=5))
        self.assertIn("Session chat-one is ready", stdout.getvalue())

    def test_start_ui_wait_uses_the_remaining_startup_timeout(self):
        service = runner.Runner("chat-one")
        now = 0
        stdout = StringIO()

        def compose_up(*args, **kwargs):
            nonlocal now
            now += 8

        def advance(seconds):
            nonlocal now
            now += seconds

        with patch.object(service, "container", side_effect=[None, "container-id"]) as lookup, \
                patch.object(service, "run", side_effect=compose_up) as run, \
                patch.object(service, "adb", side_effect=[runner.UI_DUMP_NULL_ROOT.encode(), b""]) as adb, \
                patch.object(runner, "monotonic", side_effect=lambda: now), \
                patch.object(runner, "sleep", side_effect=advance) as sleep, redirect_stdout(stdout):
            with self.assertRaisesRegex(runner.RunnerError, "Timed out waiting for the Android UI"):
                service.execute(self.parse("start", "--timeout", "10"))

        self.assertEqual(lookup.call_args, call(timeout=2))
        sleep.assert_called_once_with(2)
        run.assert_called_once()
        self.assertEqual(adb.call_count, 2)
        self.assertEqual(adb.call_args_list[0].kwargs["timeout"], 2)
        self.assertTrue(adb.call_args.args[1].startswith("rm -f "))
        self.assertEqual(stdout.getvalue(), "")

    def test_android_shell_text_is_quoted(self):
        service = runner.Runner("chat-one")
        with patch.object(service, "adb") as adb:
            service.execute(self.parse("text", "hello; $(touch /tmp/no)"))
            adb.assert_called_once_with("shell", "input text 'hello;%s$(touch%s/tmp/no)'", capture=False,
                                        timeout=120, container=None)

    def test_binary_screenshot_roundtrip(self):
        data = b"\x89PNG\r\n\x1a\n\x00\xff\r\n"
        service = runner.Runner("chat-one")
        with tempfile.TemporaryDirectory() as directory, patch.object(service, "adb", return_value=data):
            output = Path(directory) / "nested" / "screen.png"
            service.execute(self.parse("screenshot", "--output", str(output)))
            self.assertEqual(output.read_bytes(), data)
        with patch.object(service, "adb", return_value=b"error: offline"):
            with self.assertRaises(runner.RunnerError):
                service.execute(self.parse("screenshot"))

    def test_install_uses_one_container_and_cleans_upload_after_adb_failure(self):
        service = runner.Runner("chat-one", context="remote")
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app with spaces.apk"
            apk.write_bytes(b"apk")
            with patch.object(service, "container", side_effect=["container-id", "replacement"]) as lookup, \
                    patch.object(service, "run", side_effect=[b"", runner.RunnerError("install failed"), b""]) as run:
                with self.assertRaisesRegex(runner.RunnerError, "install failed"):
                    service.execute(self.parse("install", str(apk)))
                lookup.assert_called_once_with()
                docker = ["docker", "--context", "remote"]
                remote = run.call_args_list[0].args[0][-1]
                self.assertRegex(remote, r"^/tmp/[0-9a-f]{32}\.apk$")
                self.assertEqual(run.call_args_list, [
                    call(docker + ["exec", "-i", "container-id", "sh", "-c", 'umask 077; cat > "$1"', "sh", remote],
                         stdin=ANY),
                    call(docker + ["exec", "container-id", "adb", "-s", runner.SERIAL, "install", "-r", remote],
                         capture=False, timeout=300),
                    call(docker + ["exec", "container-id", "rm", "-f", remote]),
                ])

    def test_install_streams_apk_bytes_to_docker_stdin(self):
        service = runner.Runner("chat-one")
        data = b"PK\x03\x04\x00\xff\r\n"

        def run_subprocess(argv, *, stdin, **kwargs):
            if argv[1:3] == ["exec", "-i"]:
                self.assertEqual(stdin.read(), data)
            else:
                self.assertIsNone(stdin)
            return subprocess.CompletedProcess(argv, 0)

        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app with spaces.apk"
            apk.write_bytes(data)
            with patch.object(service, "container", return_value="container-id"), \
                    patch.object(subprocess, "run", side_effect=run_subprocess) as run:
                service.execute(self.parse("install", str(apk)))

        stage, install, cleanup = run.call_args_list
        remote = stage.args[0][-1]
        self.assertEqual(stage.args[0][:4], ["docker", "exec", "-i", "container-id"])
        self.assertEqual(install.args[0][-3:], ["install", "-r", remote])
        self.assertEqual(cleanup.args[0][-3:], ["rm", "-f", remote])

    def test_install_preserves_primary_failure_when_cleanup_fails(self):
        service = runner.Runner("chat-one")
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            apk.write_bytes(b"apk")
            for stage, completed in [("upload", []), ("install", [b""])]:
                with self.subTest(stage=stage):
                    errors = StringIO()
                    results = completed + [runner.RunnerError(f"{stage} failed"), runner.RunnerError("remove failed")]
                    with patch.object(service, "container", return_value="container-id"), \
                            patch.object(service, "run", side_effect=results) as run, redirect_stderr(errors):
                        with self.assertRaisesRegex(runner.RunnerError, f"^{stage} failed$"):
                            service.execute(self.parse("install", str(apk)))
                    self.assertEqual(run.call_args.args[0][-3:-1], ["rm", "-f"])
                    self.assertIn("remove failed", errors.getvalue())

    def test_ui_reads_and_removes_a_unique_dump_for_each_capture(self):
        service = runner.Runner("chat-one")
        data = b'<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0"/>'
        paths = []
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ui.xml"
            args = self.parse("ui", "--output", str(output))
            for _ in range(2):
                with patch.object(service, "container", return_value="container-id") as lookup, \
                        patch.object(service, "adb", side_effect=[b"", data, b""]) as adb:
                    service.execute(args)
                lookup.assert_called_once_with()
                remote = adb.call_args_list[1].args[2]
                self.assertRegex(remote, r"^/data/local/tmp/codex-window-[0-9a-f]{32}\.xml$")
                self.assertEqual(shlex.split(adb.call_args_list[0].args[1]),
                                 ["uiautomator", "dump", remote, "2>&1"])
                self.assertEqual(adb.call_args_list[1:], [
                    call("exec-out", "cat", remote, capture=True, container="container-id"),
                    call("shell", f"rm -f {remote}", container="container-id"),
                ])
                self.assertEqual(output.read_bytes(), data)
                paths.append(remote)
        self.assertNotEqual(*paths)

    def test_ui_dump_error_does_not_read_or_overwrite_prior_output(self):
        service = runner.Runner("chat-one")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ui.xml"
            output.write_bytes(b'<hierarchy rotation="1"/>')
            with patch.object(service, "container", return_value="container-id"), \
                    patch.object(service, "adb", side_effect=[b"ERROR: permanent failure\n", b""]) as adb:
                with self.assertRaisesRegex(runner.RunnerError, "permanent failure") as error:
                    service.execute(self.parse("ui", "--output", str(output)))
            self.assertEqual(error.exception.code, "UI_DUMP_FAILED")
            dump, cleanup = adb.call_args_list
            remote = shlex.split(dump.args[1])[2]
            self.assertEqual(cleanup, call("shell", f"rm -f {remote}", container="container-id"))
            self.assertEqual(output.read_bytes(), b'<hierarchy rotation="1"/>')

    def test_ui_retries_transient_errors_with_a_fresh_dump_path(self):
        service = runner.Runner("chat-one")
        data = b'<hierarchy rotation="0"/>'
        for transient in (runner.UI_DUMP_NULL_ROOT, runner.UI_DUMP_NOT_IDLE):
            with self.subTest(transient=transient), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "ui.xml"
                with patch.object(service, "container", return_value="container-id") as lookup, \
                        patch.object(service, "adb", side_effect=[transient.encode(), b"", b"", data, b""]) as adb, \
                        patch.object(runner, "sleep") as sleep:
                    service.execute(self.parse("ui", "--output", str(output)))
                self.assertEqual(output.read_bytes(), data)
                lookup.assert_called_once_with()
                sleep.assert_called_once_with(3)
                first_dump, first_cleanup, second_dump, read, second_cleanup = adb.call_args_list
                first_path = shlex.split(first_dump.args[1])[2]
                second_path = shlex.split(second_dump.args[1])[2]
                self.assertNotEqual(first_path, second_path)
                self.assertEqual(first_cleanup, call("shell", f"rm -f {first_path}", container="container-id"))
                self.assertEqual(read, call("exec-out", "cat", second_path, capture=True, container="container-id"))
                self.assertEqual(second_cleanup, call("shell", f"rm -f {second_path}", container="container-id"))

    def test_ui_stops_retrying_after_three_null_roots(self):
        service = runner.Runner("chat-one")
        null_root = b"ERROR: null root node returned by UiTestAutomationBridge.\n"
        original = b'<hierarchy rotation="1"/>'
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ui.xml"
            output.write_bytes(original)
            with patch.object(service, "container", return_value="container-id"), \
                    patch.object(service, "adb", side_effect=[null_root, b""] * 3) as adb, \
                    patch.object(runner, "sleep") as sleep:
                with self.assertRaisesRegex(runner.RunnerError, "null root node") as error:
                    service.execute(self.parse("ui", "--output", str(output)))
                self.assertEqual(error.exception.code, "UI_NOT_READY")
            self.assertEqual(output.read_bytes(), original)
        self.assertEqual(sleep.call_args_list, [call(3), call(3)])
        self.assertEqual(adb.call_count, 6)
        for dump, cleanup in zip(adb.call_args_list[::2], adb.call_args_list[1::2]):
            remote = shlex.split(dump.args[1])[2]
            self.assertEqual(cleanup, call("shell", f"rm -f {remote}", container="container-id"))

    def test_ui_rejects_missing_malformed_or_unrelated_xml(self):
        service = runner.Runner("chat-one")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ui.xml"
            args = self.parse("ui", "--output", str(output))
            for data in [b"", b"<hierarchy>", b"<other/>"]:
                with self.subTest(data=data), patch.object(service, "container", return_value="container-id"), \
                        patch.object(service, "adb", side_effect=[b"", data, b""]) as adb:
                    with self.assertRaisesRegex(runner.RunnerError, "valid UI hierarchy XML"):
                        service.execute(args)
                    self.assertTrue(adb.call_args.args[1].startswith("rm -f "))
                    self.assertFalse(output.exists())

    def test_tap_target_reports_ambiguous_candidates_without_tapping(self):
        data = b"""<hierarchy>
            <node text="Open" resource-id="app:id/first" bounds="[10,20][30,40]"/>
            <node text="Open" resource-id="app:id/second" bounds="[50,60][70,80]"/>
            <node text="Open menu" resource-id="app:id/menu" bounds="[90,100][110,120]"/>
        </hierarchy>"""
        stderr = StringIO()
        with patch.object(runner.Runner, "container", return_value="selected"), \
                patch.object(runner.Runner, "adb", side_effect=[b"", data, b""]) as adb, redirect_stderr(stderr):
            code = runner.main(["--session", "chat-one", "tap-target", "--text", "Open", "--inspect"])
        self.assertEqual(code, 1)
        self.assertIn("Error [TARGET_AMBIGUOUS]: 2 UI nodes", stderr.getvalue())
        self.assertIn("app:id/first", stderr.getvalue())
        self.assertIn("app:id/second", stderr.getvalue())
        self.assertNotIn("app:id/menu", stderr.getvalue())
        self.assertEqual(adb.call_count, 3)

    def test_tap_target_captures_post_tap_evidence_from_same_container(self):
        service = runner.Runner("chat-one", context="remote")
        before = b'<hierarchy><node resource-id="app:id/open" bounds="[10,20][30,40]"/></hierarchy>'
        after = b'<hierarchy><node text="Details"/><node class="android.view.View" bounds="[0,0][1,1]"/></hierarchy>'
        png = b"\x89PNG\r\n\x1a\nimage"
        stdout = StringIO()
        replies = [b"", before, b"", b"", b"", after, b"", png]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(service, "artifact_path", return_value=Path(directory)), \
                patch.object(service, "container", return_value="selected") as lookup, \
                patch.object(service, "adb", side_effect=replies) as adb, redirect_stdout(stdout):
            service.execute(self.parse("tap-target", "--resource-id", "app:id/open", "--inspect"))
            self.assertEqual((Path(directory) / "ui.xml").read_bytes(), after)
            self.assertEqual((Path(directory) / "screen.png").read_bytes(), png)
        lookup.assert_called_once()
        self.assertTrue(all(request.kwargs["container"] == "selected" for request in adb.call_args_list))
        self.assertEqual(adb.call_args_list[3].args, ("shell", "input tap 20 30"))
        self.assertIn("text='Details'", stdout.getvalue())
        self.assertNotIn("android.view.View", stdout.getvalue())

    def test_tap_target_reports_capture_failure_after_sending_input(self):
        service = runner.Runner("chat-one")
        data = b'<hierarchy><node content-desc="Open menu" bounds="[0,0][20,20]"/></hierarchy>'
        with patch.object(service, "container", return_value="selected"), \
                patch.object(service, "adb", side_effect=[b"", data, b"", b""]) as adb, \
                patch.object(service, "inspect", side_effect=runner.RunnerError("capture failed")), \
                redirect_stdout(StringIO()):
            with self.assertRaisesRegex(runner.RunnerError, "Tap was sent") as error:
                service.execute(self.parse("tap-target", "--content-desc", "Open menu", "--inspect"))
        self.assertEqual(error.exception.code, "POST_TAP_INSPECT_FAILED")
        self.assertEqual(adb.call_count, 4)
        self.assertEqual(adb.call_args.args, ("shell", "input tap 10 10"))

    def test_default_artifacts_are_unique_per_capture_and_session(self):
        data = b"<hierarchy/>"
        png = b"\x89PNG\r\n\x1a\nimage"
        commands = [
            (("ui",), ".xml"),
            (("screenshot",), ".png"),
            (("logs",), ".txt"),
            (("instrument", "example.test/Runner"), ".txt"),
            (("inspect",), ""),
        ]
        seen = set()
        for session in ("chat-one", "chat-two"):
            service = runner.Runner(session)
            with patch.object(service, "container", return_value="selected"), \
                    patch.object(service, "capture_ui", return_value=data), \
                    patch.object(service, "read_screenshot", return_value=png), \
                    patch.object(service, "adb", return_value=b"logs"), \
                    patch.object(service, "shell", return_value=b"OK (1 test)"), \
                    patch.object(service, "save") as save, redirect_stdout(StringIO()):
                for argv, suffix in commands:
                    args = runner.parser().parse_args(["--session", session, *argv])
                    for _ in range(2):
                        save.reset_mock()
                        service.execute(args)
                        paths = [request.args[0] for request in save.call_args_list]
                        if argv == ("inspect",):
                            self.assertEqual([path.name for path in paths], ["ui.xml", "screen.png"])
                            self.assertEqual(paths[0].parent, paths[1].parent)
                            paths = [paths[0].parent]
                        else:
                            self.assertEqual(len(paths), 1)
                        path = paths[0]
                        self.assertEqual(path.parent, Path("artifacts", session))
                        self.assertEqual(path.suffix, suffix)
                        self.assertNotIn(path, seen)
                        seen.add(path)

    def test_instrumentation_failure_despite_zero_adb_exit(self):
        service = runner.Runner("chat-one")
        with tempfile.TemporaryDirectory() as directory:
            output = str(Path(directory) / "instrument.txt")
            args = self.parse("instrument", "example.test/Runner", "--output", output)
            for data in [b"FAILURES!!!\nTests run: 1", b"INSTRUMENTATION_FAILED", b"", b"OK (1 test)\nshortMsg=crash"]:
                with self.subTest(data=data), patch.object(service, "shell", return_value=data):
                    with self.assertRaises(runner.RunnerError):
                        service.execute(args)
                    self.assertEqual(Path(output).read_bytes(), data)
            with patch.object(service, "shell", return_value=b"Time: 1.0\n\nOK (2 tests)\n"):
                service.execute(args)

    def test_timeout_and_nonzero_docker_exit_are_errors(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("docker", 10)):
            with self.assertRaisesRegex(runner.RunnerError, "timed out"):
                runner.Runner.run(["docker", "info"], timeout=10)
        failure = subprocess.CompletedProcess(["docker"], 1, b"", b"permission denied")
        with patch.object(subprocess, "run", return_value=failure):
            with self.assertRaisesRegex(runner.RunnerError, "permission denied"):
                runner.Runner.run(["docker", "info"], capture=True)

    def test_adb_targets_only_its_session_and_serial(self):
        service = runner.Runner("chat-one", context="remote")
        with patch.object(service, "container", return_value="only-this-container"), patch.object(service, "run") as run:
            service.execute(self.parse("adb", "--", "shell", "getprop", "ro.build.version.sdk"))
            self.assertEqual(run.call_args.args[0], ["docker", "--context", "remote", "exec",
                             "only-this-container", "adb", "-s", runner.SERIAL,
                             "shell", "getprop", "ro.build.version.sdk"])


if __name__ == "__main__":
    unittest.main()
