#!/usr/bin/env python3
"""Serve one Docker Android emulator session over MCP stdio."""

import argparse
from base64 import b64encode
from pathlib import Path
import re
import subprocess
import sys
from typing import Annotated, Literal
from uuid import uuid4

from anyio import Lock, to_thread
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import Field

from android_runner import ROOT


CAPTURE = ("ui.xml", "screen.png")
TEXT_TAIL_BYTES = 8192


def read_tail(path):
    with path.open("rb") as stream:
        start = max(0, stream.seek(0, 2) - TEXT_TAIL_BYTES)
        stream.seek(start)
        tail = stream.read(TEXT_TAIL_BYTES).decode("utf-8", errors="replace")
    return ("[Showing the last 8192 bytes]\n" if start else "") + tail


def run_cli(prefix, context, session, command, args, artifact_names):
    argv = [*prefix, command, *args]
    directory = ROOT / "artifacts" / session / f"{command}-{uuid4().hex}"
    files = [directory / name for name in artifact_names]
    if files:
        output = directory if len(files) > 1 else files[0]
        argv.insert(len(prefix) + 1, f"--output={output}")

    try:
        result = subprocess.run(argv, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace", check=False)
    except OSError as exc:
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=f"Could not run the emulator CLI: {exc}")],
            structuredContent={"context": context, "session": session, "error_code": "CLI_EXEC_FAILED"},
        )

    output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    content = [TextContent(type="text", text=output or f"{command} {'failed' if result.returncode else 'completed'}.")]
    details = {"context": context, "session": session, "exit_code": result.returncode,
               "artifacts": {path.name: str(path) for path in files if path.is_file()}}
    if result.returncode:
        match = re.search(r"^Error \[([A-Z_]+)\]:", result.stderr, re.MULTILINE)
        details["error_code"] = match[1] if match else "CLI_FAILED"

    for path in files:
        if result.returncode and path.name not in details["artifacts"]:
            continue
        try:
            if path.name not in details["artifacts"]:
                raise FileNotFoundError("The CLI did not save this file.")
            if path.suffix == ".png":
                content.append(ImageContent(type="image", mimeType="image/png",
                                            data=b64encode(path.read_bytes()).decode("ascii")))
            elif path.suffix == ".txt":
                content.append(TextContent(type="text", text=read_tail(path)))
        except OSError as exc:
            content.append(TextContent(type="text", text=f"Could not read saved artifact {path}: {exc}"))
            details.setdefault("error_code", "ARTIFACT_READ_FAILED")
    if command == "tap-target" and details.get("error_code") == "ARTIFACT_READ_FAILED":
        content.append(TextContent(type="text", text="The tap was sent. Run inspect to recover the evidence."))
    return CallToolResult(content=content, structuredContent=details, isError="error_code" in details)


def create_server(context, env_file=None):
    session = f"mcp-{uuid4().hex}"
    prefix = [sys.executable, "-X", "utf8", str(ROOT / "android_runner.py"),
              "--context", context, "--session", session]
    if env_file:
        prefix.extend(("--env-file", str(Path(env_file).resolve())))
    lock = Lock()
    server = FastMCP(
        "Android Emulator",
        instructions=f"Use the bound emulator session {session} on Docker context {context}. "
        "Start, install and launch an APK or inspect the launcher. Use inspect before interacting and verify "
        "navigation against the returned screenshot. Collect evidence and call stop before disconnecting.",
    )
    read_only = ToolAnnotations(readOnlyHint=True)

    async def invoke(command, *args, artifacts=()):
        async with lock:
            return await to_thread.run_sync(run_cli, prefix, context, session, command, args, artifacts)

    @server.tool()
    async def start() -> CallToolResult:
        """Boot this connection's emulator and wait for its UI. The image must already be built."""
        return await invoke("start")

    @server.tool(annotations=read_only)
    async def status() -> CallToolResult:
        """Report the bound Docker context, emulator session, and container status."""
        return await invoke("status")

    @server.tool(annotations=read_only)
    async def boot_log() -> CallToolResult:
        """Read emulator startup logs, including logs from a failed boot."""
        return await invoke("boot-log")

    @server.tool(annotations=ToolAnnotations(destructiveHint=True))
    async def stop() -> CallToolResult:
        """Remove this connection's emulator and its device data. Saved evidence is retained."""
        return await invoke("stop")

    @server.tool()
    async def install(apk_path: str) -> CallToolResult:
        """Install or update an APK using its absolute path on the MCP server machine."""
        return await invoke("install", "--", str(Path(apk_path).expanduser().resolve()))

    @server.tool()
    async def launch(package: str, activity: str | None = None) -> CallToolResult:
        """Launch an installed package. Optionally give the full package/activity component."""
        options = [f"--activity={activity}"] if activity is not None else []
        return await invoke("launch", *options, "--", package)

    @server.tool(annotations=read_only)
    async def inspect() -> CallToolResult:
        """Return a compact UI summary and screenshot and save the full UI hierarchy and PNG locally."""
        return await invoke("inspect", artifacts=CAPTURE)

    @server.tool(annotations=read_only)
    async def screenshot() -> CallToolResult:
        """Return and save a PNG screenshot, including when the UI hierarchy is unavailable."""
        return await invoke("screenshot", artifacts=("screen.png",))

    @server.tool()
    async def tap_target(
        selector: Literal["resource-id", "text", "content-desc"],
        value: Annotated[str, Field(min_length=1)],
        inspect_after: bool = True,
    ) -> CallToolResult:
        """Tap one exact match in a fresh UI hierarchy. By default return evidence of the resulting screen."""
        if inspect_after:
            return await invoke("tap-target", f"--{selector}={value}", "--inspect", artifacts=CAPTURE)
        return await invoke("tap-target", f"--{selector}={value}")

    @server.tool()
    async def tap(x: int, y: int) -> CallToolResult:
        """Tap coordinates derived from the latest inspect result."""
        return await invoke("tap", str(x), str(y))

    @server.tool()
    async def swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> CallToolResult:
        """Swipe between two screen coordinates. Inspect again after navigation."""
        return await invoke("swipe", f"--duration={duration_ms}", *(str(value) for value in (x1, y1, x2, y2)))

    @server.tool()
    async def key(code: str) -> CallToolResult:
        """Send an Android key code such as KEYCODE_BACK."""
        return await invoke("key", "--", code)

    @server.tool()
    async def input_text(value: str) -> CallToolResult:
        """Type printable ASCII text into the focused field. Percent characters are unsupported."""
        return await invoke("text", "--", value)

    @server.tool(annotations=read_only)
    async def logs() -> CallToolResult:
        """Save full Android logcat locally and return its last 8192 bytes."""
        return await invoke("logs", artifacts=("logcat.txt",))

    @server.tool()
    async def instrument(component: str) -> CallToolResult:
        """Run an installed AndroidX test package/runner and save its output."""
        return await invoke("instrument", "--", component, artifacts=("instrumentation.txt",))

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", default="default", help="Docker context for this connection (default: default)")
    parser.add_argument("--env-file", help="Compose environment file passed to the emulator CLI")
    args = parser.parse_args()
    create_server(args.context, args.env_file).run(transport="stdio")


if __name__ == "__main__":
    main()
