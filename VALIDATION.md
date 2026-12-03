# Android emulator runner verification

## Live MCP smoke test on December 3, 2026

Connected two MCP SDK clients over stdio to separate wrapper processes using
the same Docker context. Each connection reported a distinct emulator session.
Started the first session with the API 36 image on the Linux x86_64 Docker
host. The emulator boot log reported usable KVM.

| Check | Observed result |
| --- | --- |
| `inspect` | Returned the Android Settings target summary and an inline PNG. The inline image matched the saved PNG byte for byte, and the full UI hierarchy was saved alongside it. |
| `tap_target` with the exact text `Network & internet` | Opened the expected page and returned a new capture. Visual inspection and the saved hierarchy confirmed the navigation. |
| Connection isolation | The second connection returned `SESSION_NOT_FOUND` from `inspect` while the first emulator was running. Its assigned session had not been started. |

Collected logcat and stopped the running emulator through MCP. The captures
and logcat are in the git-ignored
`artifacts/mcp-1a89c23e4704400eb5dea6ba384a6062/` directory.

All 25 tests passed with the MCP dependencies installed, including three
stdio integration tests for session binding, image delivery, and CLI errors.

## Live CLI smoke test on December 3, 2026

Ran two fresh sessions in sequence on the same Linux x86_64 Docker host using
the existing `codex-android-emulator:api36` image. Both boot logs reported
usable KVM, and ADB reported SDK 36 in both sessions.

| Check | Observed result |
| --- | --- |
| `inspect` | With Android Settings open, printed the target summary and saved the full UI hierarchy and screenshot in one capture directory. The screenshot showed the Settings home screen. |
| `tap-target --text 'Network & internet' --inspect` | Resolved the row from a fresh hierarchy, tapped it, and saved a second capture. The XML and screenshot both showed the Network & internet page. |
| Default artifact paths | The second session saved its launcher capture and logcat under its own session directory. All four XML and PNG files from the first session retained their SHA-256 checksums. |

Collected boot logs and logcat before stopping each session. Verified Docker
removed both test containers and networks. Local evidence is in the git-ignored
`artifacts/live-cli-a-01a23cf8-f82a/` and
`artifacts/live-cli-b-01a23cf8-f82a/` directories.

## Post-merge UI readiness on `main` on December 2, 2026

Verified `main` at `aff210d` after merging the UI readiness fix. All 18 unit
tests passed with `python3 -B -m unittest discover -s tests -v`, including the
regression tests for delayed UI readiness and startup timeout exhaustion.
Python compilation, shell syntax, Docker Compose configuration, and
`git diff --check` also passed.

Ran two fresh API 36 emulator sessions. In both runs, `ui` was the very next
command after `start` returned. ADB reported SDK 36, and `ui` exited with
status 0 and saved valid launcher XML. The screenshots confirmed the Android
launcher was visible in both sessions.

| Run | `start` elapsed | `ui` elapsed | Result |
| --- | ---: | ---: | --- |
| First fresh session | 86 s | 5 s | Passed |
| Second fresh session | 86 s | 4 s | Passed |

Both sessions were stopped after evidence collection. No temporary UI dumps
remained, and Docker removed both containers and networks. Each session's
git-ignored `artifacts/` subdirectory contains `start.log`, `timing.txt`,
`ui.xml`, `screen.png`, and the cleanup logs.

## API 36 cold boot on November 30, 2026

- Built `codex-android-emulator:api36` on Linux x86_64 with KVM. The image used
  Android Emulator 37.3.10.0 and the API 36 Google APIs x86_64 system image.
- Started a fresh session. The emulator reported usable KVM and completed its
  cold boot in 76.4 seconds.
  Compose marked the session healthy. ADB reported `sys.boot_completed=1`,
  `ro.build.version.release=16`, and `ro.build.version.sdk=36`.
- After boot, the launcher showed a **System UI isn't responding** dialog.
  Logcat recorded an ANR in `com.android.systemui` while executing
  `KeyguardService` after a 20.7-second wait. The session continued to pass its
  Compose health check during the dialog.
- Selected **Wait** using the button bounds from the UI hierarchy. A fresh UI
  dump and screenshot confirmed that the dialog had cleared and the launcher
  was visible. The session was healthy and left running at the end of verification.

Local evidence is saved in the session's git-ignored `artifacts/` subdirectory.
`boot.log` and `boot-properties.txt` record boot and SDK checks.
`post-boot-logcat.txt`, `ui.xml`, and `screen.png` capture the timeout.
`ui-after-wait.xml` and `screen-after-wait.png` show the launcher after recovery.

## Second API 36 cold boot on November 30, 2026

- Started a fresh session with `codex-android-emulator:api36`. The emulator
  completed its cold boot in 71.8 seconds and Compose marked it healthy.
  ADB reported `sys.boot_completed=1` and `ro.build.version.sdk=36`.
- The System UI timeout recurred. Logcat recorded an ANR in
  `com.android.systemui` while executing `SystemUIService` after a 20.2-second
  wait. The first run recorded the timeout in `KeyguardService`.
- Saved the evidence, stopped the session, and verified that Docker removed
  its container and network.

Local evidence is saved in the session's git-ignored `artifacts/` subdirectory.
`boot.log` and `boot-properties.txt` record the boot and SDK checks.
`logcat.txt` and `anr-events.txt` contain the System UI timeout details.

## API 36 System UI timeout investigation on November 30, 2026

Repeated cold boots on the same Linux KVM host with the same Android SDK
packages, software renderer, and display settings. System UI and several other
Android processes timed out during first-boot startup. In the baseline run,
Docker throttled CPU in 865 of 1,536 measured periods and the guest reported high
CPU and I/O pressure. Increasing the container limits reduced boot time, but
System UI still timed out with the original guest resources. Android counts cold
startup against the service timeout. [Android ANR documentation](https://developer.android.com/topic/performance/anrs/diagnose-and-fix-anrs#execute-service-timeout)

| Run | Container limit | Android guest | Cold boot | System UI startup | System UI ANR |
| --- | --- | --- | ---: | ---: | --- |
| Baseline | 2 CPUs, 4 GiB | 2 vCPUs, 2 GiB | 112.1 s | 60.0 s | `SystemUIService` |
| Increased container CPU | 4 CPUs, 4 GiB | 2 vCPUs, 2 GiB | 85.4 s | 45.8 s | `KeyguardService` |
| Increased container CPU and RAM | 6 CPUs, 6 GiB | 2 vCPUs, 2 GiB | 69.4 s | 24.3 s | `KeyguardService` |
| Increased guest CPU and RAM | 6 CPUs, 6 GiB | 4 vCPUs, 3 GiB | 49.5 s | 3.3 s | None observed |
| Confirmation | 6 CPUs, 6 GiB | 4 vCPUs, 3 GiB | 48.2 s | 2.4 s | None observed |

Cold boot times come from the emulator log. System UI times come from its
`StartServices` log entries. Both runs with the larger guest reported
`sys.boot_completed=1` and `ro.build.version.sdk=36`. Their logcat and ANR event
buffers showed no System UI timeout through 90 seconds after readiness, and
their UI dumps and screenshots showed the launcher without a timeout dialog.
The confirmation used the normal `codex-android-emulator:api36` tag after
promoting the local image built from the existing SDK image and updated launch
script. The comparison implicates resource contention during startup. Guest CPU
and RAM changed together, so the run does not isolate their individual effects.

All investigation sessions were stopped after capture. Each session's directory
under `artifacts/` contains the boot log, logcat, `anr-events.txt`, container
resource counters, and a screenshot. The confirmation also includes the guest
resource check and the ANR event buffer collected immediately before stopping.

## API 36 Dockerfile build verification at `7c8978a` on November 30, 2026

Built `codex-android-emulator:api36` from the repository Dockerfile at
`7c8978a`. Docker reused the cached SDK layers and copied in the committed
entrypoint. A fresh session cold-booted in 51.0 seconds and reached the Android
launcher. ADB reported
`sys.boot_completed=1` and `ro.build.version.sdk=36`. Logcat and the ANR event
buffer showed no System UI timeout during the 90-second check after readiness.
The screenshot and UI hierarchy confirmed the launcher. The session was
stopped after capture, and Docker removed its container and network.

Local evidence is saved in the session's git-ignored `artifacts/` subdirectory.
`build.log` records the Dockerfile build, `boot.log` records the cold boot,
and `logcat.txt` and `anr-events.txt`
cover the post-boot check. `screen.png` and `ui.xml` capture the launcher, and
`stop.log` records cleanup.

## API 35 runner verification

Verified on November 3, 2026, on Linux x86_64 with KVM.

- Built `codex-android-emulator:api35` successfully from the Dockerfile.
- Fixed a boot-blocking ownership issue: SDK Manager creates the Android home
  directory as root during image build. The Dockerfile now assigns it to the
  runtime `android` user before starting the emulator.
- The container reported that KVM was usable.
- Android completed its cold boot in 55.4 seconds according to the emulator log.
- Compose health checks passed, including boot completion and package-manager
  readiness. ADB returned `1` for `sys.boot_completed` and `35` for
  `ro.build.version.sdk`.
- The CLI downloaded a valid 1080 × 1920 PNG; visual inspection confirmed the
  Android launcher. UI XML export and logcat download also succeeded.
- All eight CLI unit tests passed. `git diff --check` passed.
- Removed the disposable verification container and network afterward. The
  built image remains available locally.

Installed packages: Android Emulator 37.2.13, platform-tools 37.0.1, and
`system-images;android-35;google_apis;x86_64` revision 9.

Local evidence is saved in the session's git-ignored `artifacts/` subdirectory
as `boot.png`, `ui.xml`, `boot.log`, and `logcat.txt`. The build used
`build --accept-licenses`.

This verifies Linux image building and emulator boot/control. App APK installation,
app instrumentation, concurrent sessions, and Windows/macOS remote clients were
not exercised in this verification run.
