# Android emulator runner verification

## API 36 cold boot on November 30, 2026

- Built `codex-android-emulator:api36` on Linux x86_64 with Docker Engine
  29.10.0. The image used Android Emulator 37.3.10.0 and the API 36 Google APIs
  x86_64 system image.
- Started a fresh `api36-verify-01a22ceb` session in Docker context `default`.
  The emulator reported usable KVM and completed its cold boot in 76.4 seconds.
  Compose marked the session healthy. ADB reported `sys.boot_completed=1`,
  `ro.build.version.release=16`, and `ro.build.version.sdk=36`.
- After boot, the launcher showed a **System UI isn't responding** dialog.
  Logcat recorded an ANR in `com.android.systemui` while executing
  `KeyguardService` after a 20.7-second wait. The session continued to pass its
  Compose health check during the dialog.
- Selected **Wait** using the button bounds from the UI hierarchy. A fresh UI
  dump and screenshot confirmed that the dialog had cleared and the launcher
  was visible. The session was healthy and left running at the end of verification.

Local evidence is saved under the git-ignored `artifacts/api36-verify-01a22ceb/`.
`boot.log` and `boot-properties.txt` record boot and SDK checks.
`post-boot-logcat.txt`, `ui.xml`, and `screen.png` capture the timeout.
`ui-after-wait.xml` and `screen-after-wait.png` show the launcher after recovery.

## Second API 36 cold boot on November 30, 2026

- Started a fresh `api36-recheck-01a22ceb` session with
  `codex-android-emulator:api36` in Docker context `default`. The emulator
  completed its cold boot in 71.8 seconds and Compose marked it healthy.
  ADB reported `sys.boot_completed=1` and `ro.build.version.sdk=36`.
- The System UI timeout recurred. Logcat recorded an ANR in
  `com.android.systemui` while executing `SystemUIService` after a 20.2-second
  wait. The first run recorded the timeout in `KeyguardService`.
- Saved the evidence, stopped the session, and verified that Docker removed
  its container and network.

Local evidence is saved under the git-ignored `artifacts/api36-recheck-01a22ceb/`.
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

| Session prefix | Container limit | Android guest | Cold boot | System UI startup | System UI ANR |
| --- | --- | --- | ---: | ---: | --- |
| `api36-anr-base` | 2 CPUs, 4 GiB | 2 vCPUs, 2 GiB | 112.1 s | 60.0 s | `SystemUIService` |
| `api36-anr-cpu4` | 4 CPUs, 4 GiB | 2 vCPUs, 2 GiB | 85.4 s | 45.8 s | `KeyguardService` |
| `api36-anr-host6` | 6 CPUs, 6 GiB | 2 vCPUs, 2 GiB | 69.4 s | 24.3 s | `KeyguardService` |
| `api36-anr-guest4` | 6 CPUs, 6 GiB | 4 vCPUs, 3 GiB | 49.5 s | 3.3 s | None observed |
| `api36-anr-confirm` | 6 CPUs, 6 GiB | 4 vCPUs, 3 GiB | 48.2 s | 2.4 s | None observed |

Cold boot times come from the emulator log. System UI times come from its
`StartServices` log entries. Both runs with the larger guest reported
`sys.boot_completed=1` and `ro.build.version.sdk=36`. Their logcat and ANR event
buffers showed no System UI timeout through 90 seconds after readiness, and
their UI dumps and screenshots showed the launcher without a timeout dialog.
The confirmation used the normal `codex-android-emulator:api36` tag after
promoting the local image built from the existing SDK image and updated launch
script. The comparison implicates resource contention during startup. Guest CPU
and RAM changed together, so the run does not isolate their individual effects.

All investigation sessions were stopped after capture. Local evidence is under
`artifacts/` in the folders matching the session prefixes above with the suffix
`-01a22ceb`. Each contains the boot log, logcat, `anr-events.txt`, container
resource counters, and a screenshot. The confirmation also includes the guest
resource check and the ANR event buffer collected immediately before stopping.

## API 36 Dockerfile build verification at `7c8978a` on November 30, 2026

Built `codex-android-emulator:api36` from the repository Dockerfile at
`7c8978a`. Docker reused the cached SDK layers and copied in the committed
entrypoint. The fresh `api36-dockerfile-7c8978a-01a22ceb` session cold-booted in
51.0 seconds and reached the Android launcher. ADB reported
`sys.boot_completed=1` and `ro.build.version.sdk=36`. Logcat and the ANR event
buffer showed no System UI timeout during the 90-second check after readiness.
The screenshot and UI hierarchy confirmed the launcher. The session was
stopped after capture, and Docker removed its container and network.

Local evidence is saved under the git-ignored
`artifacts/api36-dockerfile-7c8978a-01a22ceb/`. `build.log` records the Dockerfile
build, `boot.log` records the cold boot, and `logcat.txt` and `anr-events.txt`
cover the post-boot check. `screen.png` and `ui.xml` capture the launcher, and
`stop.log` records cleanup.

## API 35 runner verification

Verified on November 3, 2026, with Linux x86_64 Docker Engine 29.9.2 and KVM.

- Built `codex-android-emulator:api35` successfully from the Dockerfile.
- Fixed a boot-blocking ownership issue: SDK Manager creates the Android home
  directory as root during image build. The Dockerfile now assigns it to the
  runtime `android` user before starting the emulator.
- The container reported `KVM (version 12) is installed and usable`.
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

Verified local image ID:
`sha256:d29083370d61bc381465b42b45edaab6be8a56cda6818007521a295cb99214dc`.

Local evidence is saved under the git-ignored
`artifacts/verify-api35-1103/`: `boot.png`, `ui.xml`, `boot.log`, and `logcat.txt`.
The git-ignored `.env` records this host's `KVM_GID=991`; build license acceptance
was supplied explicitly with `build --accept-licenses`.

This verifies Linux image building and emulator boot/control. App APK installation,
app instrumentation, concurrent sessions, and Windows/macOS remote clients were
not exercised in this verification run.
