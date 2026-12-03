# Using the API 36 emulator from a chat

- Read [the Docker emulator skill](skills/android-emulator-docker/SKILL.md) for
  session setup, UI interaction, diagnosis, and cleanup.
- All software in this project should be compatible with the latest versions
  of Ubuntu LTS, Windows, and macOS. The client supports all three; the Docker
  emulator host requires Linux x86_64 with KVM as documented in README.md.
- Choose a unique `--session` per chat and retain the same Docker `--context`.
  Never reuse or stop another chat's session.
- Use `inspect` before interacting and prefer `tap-target` for unique targets.
  Open the downloaded screenshot after navigation to verify the visible outcome.
- Keep evidence under `artifacts/<session>/`. Capture logs and relevant screenshots
  before `stop`, which deletes device data.
