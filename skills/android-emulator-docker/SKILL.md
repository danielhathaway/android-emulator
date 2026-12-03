---
name: android-emulator-docker
description: Use this repository's Android emulator runner for Docker-backed app QA, UI interaction, evidence capture, and instrumentation from local or SSH Docker clients.
---

# Android emulator in Docker

If an Android Emulator MCP connection is available for this chat, use its
`start`, `inspect`, and `tap_target` tools. The server assigns the session name,
fixes the Docker context, and returns screenshots directly. Collect `logs` and
call `stop` before disconnecting. Use the CLI for host setup, image builds, and
raw ADB. The repo README documents MCP configuration.

## CLI setup

Run commands from the emulator repo. In the examples, use `py -3` in place of
`python3` on Windows and substitute the app details and a unique chat-owned
session name for `qa-chat-id`. For a remote runner, pass `--context CONTEXT`
before the subcommand on every call. ADB is available inside the container
through `python3 android_runner.py --session qa-chat-id adb -- ...`.

## Start the session

1. Follow the repo README's host setup and run `python3 android_runner.py doctor`
   when using a new or unverified Docker host. The host needs Linux x86_64 and
   KVM. Run `python3 android_runner.py build` once on the selected host after
   the user has authorized SDK license acceptance.
2. Run `python3 android_runner.py --session qa-chat-id start` and wait for the
   readiness message. If startup fails, run `status` and `boot-log` with the same
   session and context. If the name already exists and ownership is unknown,
   choose a fresh name.
3. Build the target APK using the app's Gradle wrapper. Install and launch it.

   ```sh
   python3 android_runner.py --session qa-chat-id install path/to/app-debug.apk
   python3 android_runner.py --session qa-chat-id launch com.example.app
   ```

   If launcher resolution fails, pass `--activity package/activity`.

## Inspect, act, and verify

```sh
python3 android_runner.py --session qa-chat-id inspect
python3 android_runner.py --session qa-chat-id tap-target --resource-id com.example.app:id/continue --inspect
```

- Choose an exact resource ID, visible `--text`, or `--content-desc` from the
  inspection. `tap-target` resolves against a fresh hierarchy. When it reports
  `TARGET_AMBIGUOUS`, use a unique selector from the candidates or use the
  intended node's center from the current XML with `tap X Y`. If the target
  is offscreen and the hierarchy shows a scrollable container, swipe and inspect again.
- Open the returned screenshot to verify the visible result. For other input
  commands such as `swipe` and `key`, run `inspect` after navigation.
- If `UI_NOT_READY` persists after the built-in retries, let the screen settle
  and inspect again. Use `screenshot` and `logs` to diagnose a blocked screen.
  After `POST_TAP_INSPECT_FAILED` or `TAP_UNCONFIRMED`, inspect the current screen
  before taking further action.
- Saved artifact paths are printed and default to unique paths under
  `artifacts/<session>/`. Use them in the QA report.

## Instrumentation and cleanup

Install the matching test APK into the same session as the app, then run
`python3 android_runner.py --session qa-chat-id instrument TEST_PACKAGE/RUNNER`.
Read the saved instrumentation output on failure.

Collect screenshots and `logs` before cleanup. When finished with the session
you started, run `python3 android_runner.py --session qa-chat-id stop` on the
same context. This deletes its device data.
