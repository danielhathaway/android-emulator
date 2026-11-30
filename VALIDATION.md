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
