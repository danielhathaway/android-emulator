#!/usr/bin/env python3
"""Portable Docker/ADB client. Python 3.12+, no third-party dependencies."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from time import monotonic, sleep
import uuid
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parent
SERIAL = "emulator-5554"
ANDROID_API = 36
UI_DUMP_NULL_ROOT = "ERROR: null root node returned by UiTestAutomationBridge."
UI_DUMP_NOT_IDLE = "ERROR: could not get idle state."
TRANSIENT_UI_ERRORS = {UI_DUMP_NULL_ROOT, UI_DUMP_NOT_IDLE}
UI_SELECTORS = ("resource-id", "text", "content-desc")
UI_FLAGS = ("clickable", "long-clickable", "checkable", "focusable", "scrollable")


class RunnerError(Exception):
    def __init__(self, message, *, code="COMMAND_FAILED"):
        super().__init__(message)
        self.code = code


class UiDumpError(RunnerError):
    def __init__(self, errors):
        self.transient = len(errors) == 1 and errors[0] in TRANSIENT_UI_ERRORS
        code = "UI_NOT_READY" if self.transient else "UI_DUMP_FAILED"
        advice = ("Wait for the screen to settle, then run inspect again." if self.transient
                  else "Check status and capture a screenshot for diagnosis.")
        super().__init__(f"UI hierarchy dump failed: {errors[0]} {advice}", code=code)


def describe_node(node):
    fields = ("class", "package", *UI_SELECTORS, "bounds")
    attributes = [f"{key}={node.get(key)!r}" for key in fields if node.get(key)]
    attributes.extend(flag for flag in UI_FLAGS if node.get(flag) == "true")
    if node.get("enabled") == "false":
        attributes.append("disabled")
    return " ".join(attributes)


def tap_center(node):
    bounds = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", node.get("bounds", ""))
    if bounds:
        left, top, right, bottom = map(int, bounds.groups())
        if 0 <= left < right and 0 <= top < bottom:
            return (left + right) // 2, (top + bottom) // 2


def ui_start_time_remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise RunnerError("Timed out waiting for the Android UI to become ready. Use status or boot-log to diagnose.",
                          code="UI_START_TIMEOUT")
    return remaining


@contextmanager
def cleanup_after(cleanup):
    try:
        yield
    except BaseException:
        try:
            cleanup()
        except (RunnerError, OSError) as exc:
            print(f"Warning: cleanup failed: {exc}", file=sys.stderr)
        raise
    else:
        cleanup()


class Runner:
    def __init__(self, session, context=None, env_file=None):
        if session is not None and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", session):
            raise RunnerError("Session must be 1–40 lowercase letters, digits, or hyphens, starting with a letter or digit.")
        self.session = session
        self.docker = ["docker"] + (["--context", context] if context else [])
        self.compose = self.docker + ["compose", "--project-directory", str(ROOT)]
        env_path = Path(env_file).resolve() if env_file else ROOT / ".env"
        if env_file or env_path.exists():
            self.compose += ["--env-file", str(env_path)]
        self.compose += ["-f", str(ROOT / "compose.yaml"), "-p", f"codex-android-{session or 'build'}"]

    @staticmethod
    def run(argv, *, capture=False, timeout=120, env=None, stdin=None):
        try:
            result = subprocess.run(argv, stdin=stdin, capture_output=capture, timeout=timeout, env=env, check=False)
        except FileNotFoundError as exc:
            raise RunnerError(f"Executable not found: {argv[0]}. Install Docker CLI with Compose v2.",
                              code="DOCKER_NOT_FOUND") from exc
        except subprocess.TimeoutExpired as exc:
            raise RunnerError(f"Command timed out after {timeout}s: {shlex.join(argv)}",
                              code="COMMAND_TIMEOUT") from exc
        if result.returncode:
            detail = result.stderr.decode(errors="replace").strip() if capture else "See command output above."
            raise RunnerError(f"Command failed ({result.returncode}): {shlex.join(argv)}\n{detail}")
        return result.stdout if capture else b""

    def container(self, required=True, *, timeout=120):
        ids = self.run(self.compose + ["ps", "--all", "--quiet", "emulator"],
                       capture=True, timeout=timeout).decode().split()
        if len(ids) > 1:
            raise RunnerError("Expected one emulator per session.")
        if not ids and required:
            raise RunnerError(f"Session {self.session!r} does not exist. Check --context or run start.",
                              code="SESSION_NOT_FOUND")
        return ids[0] if ids else None

    def adb(self, *args, capture=False, timeout=120, container=None):
        if container is None:
            container = self.container()
        return self.run(self.docker + ["exec", container, "adb", "-s", SERIAL, *args],
                        capture=capture, timeout=timeout)

    def shell(self, *args, capture=False, timeout=120, container=None):
        # adb shell joins its arguments into remote shell text. Quote each token
        # for Android's shell, independently of the local OS.
        return self.adb("shell", shlex.join(args), capture=capture, timeout=timeout, container=container)

    def artifact_path(self, name):
        path = Path(name)
        return Path("artifacts", self.session, f"{path.stem}-{uuid.uuid4().hex}{path.suffix}")

    def save(self, path, data):
        output = Path(path).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        print(output)

    def read_screenshot(self, *, container=None):
        data = self.adb("exec-out", "screencap", "-p", capture=True, container=container)
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RunnerError("Emulator did not return a PNG screenshot. Check status and retry screenshot.",
                              code="SCREENSHOT_INVALID")
        return data

    def install(self, path):
        apk = Path(path).resolve()
        if not apk.is_file() or apk.suffix.lower() != ".apk":
            raise RunnerError(f"Expected an existing APK file: {apk}")
        container = self.container()
        remote = f"/tmp/{uuid.uuid4().hex}.apk"
        with cleanup_after(lambda: self.run(self.docker + ["exec", container, "rm", "-f", remote])):
            # Stage the APK as the container user that runs ADB.
            with apk.open("rb") as source:
                self.run(self.docker + ["exec", "-i", container, "sh", "-c", 'umask 077; cat > "$1"', "sh", remote],
                         stdin=source)
            self.adb("install", "-r", remote, timeout=300, container=container)

    def launch(self, package, activity):
        if activity:
            self.shell("am", "start", "-W", "-n", activity)
            return

        resolved = self.shell("cmd", "package", "resolve-activity", "--brief", "-a",
                              "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER",
                              package, capture=True).decode().strip().splitlines()
        if not resolved or "/" not in resolved[-1]:
            raise RunnerError(f"No launcher activity found for {package}; pass --activity package/activity.",
                              code="LAUNCHER_NOT_FOUND")
        self.shell("am", "start", "-W", "-n", resolved[-1])

    def read_ui_dump(self, container, *, deadline=None):
        def read(*args):
            options = {} if deadline is None else {"timeout": min(120, ui_start_time_remaining(deadline))}
            return self.adb(*args, capture=True, container=container, **options)

        remote = f"/data/local/tmp/codex-window-{uuid.uuid4().hex}.xml"
        remove = shlex.join(("rm", "-f", remote))
        # Allow cleanup to finish even if the readiness deadline has expired.
        cleanup_options = {} if deadline is None else {"timeout": 5}
        with cleanup_after(lambda: self.adb("shell", remove, container=container, **cleanup_options)):
            # uiautomator can report an error on stderr with a zero exit status.
            dump = shlex.join(("uiautomator", "dump", remote)) + " 2>&1"
            status = read("shell", dump)
            errors = [line.strip() for line in status.decode(errors="replace").splitlines()
                      if line.lstrip().startswith("ERROR:")]
            if errors:
                raise UiDumpError(errors)
            data = read("exec-out", "cat", remote)
            try:
                hierarchy = ElementTree.fromstring(data)
                if hierarchy.tag != "hierarchy":
                    raise ValueError(f"Unexpected UI hierarchy root: {hierarchy.tag!r}")
            except (ElementTree.ParseError, LookupError, ValueError) as exc:
                raise RunnerError("Emulator did not return a valid UI hierarchy XML document. "
                                  "Check status and capture a screenshot for diagnosis.",
                                  code="UI_XML_INVALID") from exc
        return data

    def wait_for_ui(self, deadline):
        container = self.container(timeout=min(120, ui_start_time_remaining(deadline)))
        while True:
            ui_start_time_remaining(deadline)
            try:
                self.read_ui_dump(container, deadline=deadline)
                return
            except UiDumpError as exc:
                if not exc.transient:
                    raise
                sleep(min(3, ui_start_time_remaining(deadline)))

    def capture_ui(self, container):
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                return self.read_ui_dump(container)
            except UiDumpError as exc:
                if not exc.transient or attempt == max_attempts:
                    raise
                sleep(3)

    def inspect(self, container, output=None):
        directory = Path(output) if output else self.artifact_path("inspect")
        data = self.capture_ui(container)
        screenshot = self.read_screenshot(container=container)
        self.save(directory / "ui.xml", data)
        self.save(directory / "screen.png", screenshot)
        print("UI targets:")
        for node in ElementTree.fromstring(data).iter("node"):
            if node.get("text") or node.get("content-desc") or any(node.get(flag) == "true" for flag in UI_FLAGS):
                print(describe_node(node))

    def tap_target(self, selector, value, inspect_after, output=None):
        if not value:
            raise RunnerError(f"Pass a nonempty value for --{selector}. Run inspect to find selectors.",
                              code="TARGET_INVALID")
        container = self.container()
        hierarchy = ElementTree.fromstring(self.capture_ui(container))
        matches = [node for node in hierarchy.iter("node") if node.get(selector) == value]
        if not matches:
            raise RunnerError(f"No UI node matches {selector}={value!r}. Run inspect and check for a scrollable container.",
                              code="TARGET_NOT_FOUND")
        if len(matches) > 1:
            candidates = "\n".join(f"  {describe_node(node)}" for node in matches)
            raise RunnerError(f"{len(matches)} UI nodes match {selector}={value!r}. "
                              f"Choose a unique selector or use current bounds.\n{candidates}",
                              code="TARGET_AMBIGUOUS")

        node = matches[0]
        center = tap_center(node)
        if center is None or node.get("enabled") == "false":
            raise RunnerError(f"Matched node is disabled or has unusable bounds. Run inspect.\n  {describe_node(node)}",
                              code="TARGET_UNAVAILABLE")
        try:
            self.shell("input", "tap", *map(str, center), container=container)
        except (OSError, RunnerError) as exc:
            raise RunnerError(f"Tap delivery could not be confirmed. Run inspect before retrying. {exc}",
                              code="TAP_UNCONFIRMED") from exc
        print(f"Tap sent at {center}.")
        if inspect_after:
            try:
                self.inspect(container, output)
            except (OSError, RunnerError) as exc:
                raise RunnerError(f"Tap was sent, but evidence capture failed. Run inspect without repeating the tap. {exc}",
                                  code="POST_TAP_INSPECT_FAILED") from exc

    def instrument(self, component, output, timeout):
        result = self.shell("am", "instrument", "-w", "-r", component, capture=True, timeout=timeout)
        self.save(output, result)
        text = result.decode(errors="replace")
        if not re.search(r"(?m)^OK \(\d+ tests?\)", text) or any(marker in text for marker in
                ["FAILURES!!!", "INSTRUMENTATION_FAILED", "shortMsg=", "Process crashed"]):
            raise RunnerError("Instrumentation did not report a successful test run; inspect the saved output.",
                              code="INSTRUMENTATION_FAILED")

    def execute(self, args):
        command = args.command
        if command == "doctor":
            self.run(self.docker + ["version"], timeout=30)
            self.run(self.docker + ["compose", "version"], timeout=30)
            host = self.run(self.docker + ["info", "--format", "{{.OSType}}/{{.Architecture}}"], capture=True).decode().strip()
            if host not in {"linux/x86_64", "linux/amd64"}:
                raise RunnerError(f"Requires a Linux x86_64 Docker host; selected host reports {host}.")
            self.run(self.compose + ["config", "--quiet"])
            print("Docker host and configuration checked. start also checks KVM access and Android readiness.")
        elif command == "build":
            env = os.environ.copy()
            if args.accept_licenses:
                env["ACCEPT_ANDROID_LICENSES"] = "yes"
            self.run(self.compose + ["build", "emulator"], timeout=args.timeout, env=env)
        elif command == "start":
            if self.container(required=False):
                raise RunnerError("Session already exists. Use status, or choose a fresh session name.",
                                  code="SESSION_EXISTS")
            deadline = monotonic() + args.timeout
            try:
                self.run(self.compose + ["up", "--detach", "--no-build", "--wait", "--wait-timeout",
                                         str(args.timeout), "emulator"], timeout=args.timeout + 60)
            except RunnerError as exc:
                raise RunnerError(f"Session startup failed. Check status and boot-log before retrying. {exc}",
                                  code="START_FAILED") from exc
            self.wait_for_ui(deadline)
            print(f"Session {self.session} is ready (API {ANDROID_API}).")
        elif command == "stop":
            self.run(self.compose + ["down", "--volumes", "--remove-orphans"], timeout=120)
        elif command == "status":
            self.run(self.compose + ["ps", "--all"])
        elif command == "boot-log":
            self.run(self.compose + ["logs", "--no-color", "--tail", "200", "emulator"])
        elif command == "install":
            self.install(args.apk)
        elif command == "launch":
            self.launch(args.package, args.activity)
        elif command == "screenshot":
            self.save(args.output or self.artifact_path("screen.png"), self.read_screenshot())
        elif command == "ui":
            self.save(args.output or self.artifact_path("ui.xml"), self.capture_ui(self.container()))
        elif command == "inspect":
            self.inspect(self.container(), args.output)
        elif command == "logs":
            self.save(args.output or self.artifact_path("logcat.txt"),
                      self.adb("logcat", "-d", "-v", "threadtime", capture=True))
        elif command == "tap":
            self.shell("input", "tap", str(args.x), str(args.y))
        elif command == "tap-target":
            selector = next(key for key in UI_SELECTORS if getattr(args, key) is not None)
            self.tap_target(selector, getattr(args, selector), args.inspect, args.output)
        elif command == "swipe":
            self.shell("input", "swipe", *map(str, [args.x1, args.y1, args.x2, args.y2, args.duration]))
        elif command == "text":
            if not args.value.isascii() or "%" in args.value or any(ord(c) < 32 for c in args.value):
                raise RunnerError("input text supports printable ASCII without %. Use an instrumentation test for other text.")
            self.shell("input", "text", args.value.replace(" ", "%s"))
        elif command == "key":
            self.shell("input", "keyevent", args.code)
        elif command == "instrument":
            self.instrument(args.component, args.output or self.artifact_path("instrumentation.txt"), args.timeout)
        elif command == "adb":
            tail = args.arguments
            if tail[:1] == ["--"]:
                tail = tail[1:]
            if not tail:
                raise RunnerError("Provide an adb command after --.")
            self.adb(*tail, timeout=args.timeout)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session", help="Unique chat/session name; required except for build and doctor")
    p.add_argument("--context", help="Docker context, including SSH contexts for remote Linux hosts")
    p.add_argument("--env-file", help="Compose environment file (default: .env beside this script)")
    sub = p.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help=f"Build API {ANDROID_API} image on the selected Docker host")
    build.add_argument("--accept-licenses", action="store_true", help="Accept Android SDK licenses during image build")
    build.add_argument("--timeout", type=int, default=3600)
    sub.add_parser("doctor")
    start = sub.add_parser("start", help="Create a fresh session; refuses to replace an existing one")
    start.add_argument("--timeout", type=int, default=360)
    for name in ["stop", "status", "boot-log"]:
        sub.add_parser(name)
    sub.add_parser("install").add_argument("apk")
    launch = sub.add_parser("launch")
    launch.add_argument("package")
    launch.add_argument("--activity", help="Explicit package/activity component")
    for name in ("screenshot", "ui", "logs"):
        sub.add_parser(name).add_argument("--output", help="File path (default: unique file under artifacts/<session>/)")
    inspect = sub.add_parser("inspect", help="Print UI targets and save the current hierarchy and screenshot")
    inspect.add_argument("--output", metavar="DIR", help="Directory for ui.xml and screen.png (default: unique directory)")
    target = sub.add_parser("tap-target", help="Tap the center of a unique exact match from a fresh UI hierarchy")
    selectors = target.add_mutually_exclusive_group(required=True)
    for selector in UI_SELECTORS:
        selectors.add_argument(f"--{selector}", dest=selector, metavar="VALUE")
    target.add_argument("--inspect", action="store_true", help="Capture the resulting UI and screenshot after the tap")
    target.add_argument("--output", metavar="DIR", help="Directory for the post-tap capture (requires --inspect)")
    tap = sub.add_parser("tap")
    for coord in ["x", "y"]:
        tap.add_argument(coord, type=int)
    swipe = sub.add_parser("swipe")
    for coord in ["x1", "y1", "x2", "y2"]:
        swipe.add_argument(coord, type=int)
    swipe.add_argument("--duration", type=int, default=300)
    sub.add_parser("text").add_argument("value")
    sub.add_parser("key").add_argument("code", help="Android key code, e.g. KEYCODE_BACK")
    instrument = sub.add_parser("instrument")
    instrument.add_argument("component", help="test.package/androidx.test.runner.AndroidJUnitRunner")
    instrument.add_argument("--output", help="File path (default: unique file under artifacts/<session>/)")
    instrument.add_argument("--timeout", type=int, default=900)
    adb = sub.add_parser("adb", help="Pass through adb arguments; no local adb installation needed")
    adb.add_argument("--timeout", type=int, default=120)
    adb.add_argument("arguments", nargs=argparse.REMAINDER)
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.command not in {"build", "doctor"} and not args.session:
        p.error("--session is required for this command")
    if args.command == "tap-target" and args.output is not None and not args.inspect:
        p.error("tap-target --output requires --inspect")
    try:
        Runner(args.session, args.context, args.env_file).execute(args)
    except RunnerError as exc:
        print(f"Error [{exc.code}]: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Error [FILE_IO]: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted. The session may still be running. Use status and inspect before retrying.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
