from base64 import b64decode
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.util import find_spec
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

if find_spec("mcp") is None:
    raise unittest.SkipTest("Install requirements-mcp.txt to run the MCP stdio tests.")

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\nfixture"
FAKE_CLI = '''
import json
from pathlib import Path
import sys

context_flag, context, session_flag, session, command, *args = sys.argv[1:]
assert (context_flag, session_flag) == ("--context", "--session")
if command == "tap-target" and "--text=Duplicate" in args:
    print("Error [TARGET_AMBIGUOUS]: 2 UI nodes match.", file=sys.stderr)
    sys.exit(1)
for arg in args:
    if arg.startswith("--output="):
        path = Path(arg.removeprefix("--output="))
        if command in {"inspect", "tap-target"}:
            path.mkdir(parents=True)
            (path / "ui.xml").write_text("<hierarchy/>", encoding="utf-8")
            (path / "screen.png").write_bytes(bytes.fromhex(PNG_HEX))
        elif command == "instrument":
            path.parent.mkdir(parents=True)
            path.write_text("Test runner failed.", encoding="utf-8")
            print("Error [INSTRUMENTATION_FAILED]: Inspect saved output.", file=sys.stderr)
            sys.exit(1)
print(json.dumps({"context": context, "session": session, "command": command, "args": args}))
'''.replace("PNG_HEX", repr(PNG.hex()))


class McpRunnerTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def connect(self, fake_root, context="remote-kvm"):
        server = StdioServerParameters(
            command=sys.executable,
            cwd=ROOT,
            args=["-B", "-c", "import sys; from pathlib import Path; import mcp_runner; "
                  "mcp_runner.ROOT = Path(sys.argv.pop(1)); mcp_runner.main()",
                  str(fake_root), "--context", context],
        )
        async with stdio_client(server) as (reader, writer), ClientSession(
            reader, writer, read_timeout_seconds=timedelta(seconds=10)
        ) as client:
            await client.initialize()
            yield client

    async def test_each_connection_uses_one_context_and_unique_session(self):
        with TemporaryDirectory() as directory:
            fake_root = Path(directory)
            (fake_root / "android_runner.py").write_text(FAKE_CLI, encoding="utf-8")
            async with self.connect(fake_root) as first, self.connect(fake_root) as second:
                tools = {tool.name: tool for tool in (await first.list_tools()).tools}
                self.assertNotIn("adb", tools)
                self.assertNotIn("build", tools)
                self.assertEqual(set(tools["tap_target"].inputSchema["properties"]),
                                 {"selector", "value", "inspect_after"})
                first_start = await first.call_tool("start")
                second_start = await second.call_tool("start")
                first_stop = await first.call_tool("stop")
                calls = []
                for result in (first_start, second_start, first_stop):
                    self.assertFalse(result.isError, result)
                    command = json.loads(result.content[0].text)
                    self.assertEqual(command["context"], "remote-kvm")
                    self.assertEqual(command["session"], result.structuredContent["session"])
                    self.assertEqual(command["args"], [])
                    calls.append(command)
                self.assertEqual(calls[0]["session"], calls[2]["session"])
                self.assertNotEqual(calls[0]["session"], calls[1]["session"])

    async def test_inspect_and_tap_return_inline_images_and_session_artifacts(self):
        with TemporaryDirectory() as directory:
            fake_root = Path(directory)
            (fake_root / "android_runner.py").write_text(FAKE_CLI, encoding="utf-8")
            async with self.connect(fake_root) as client:
                before = await client.call_tool("inspect")
                target = {"selector": "text", "value": "--literal target"}
                after = await client.call_tool("tap_target", target)
                capture_dirs = []
                for result in (before, after):
                    self.assertFalse(result.isError, result)
                    files = result.structuredContent["artifacts"]
                    self.assertEqual(Path(files["ui.xml"]).read_text(encoding="utf-8"), "<hierarchy/>")
                    self.assertEqual(Path(files["screen.png"]).read_bytes(), PNG)
                    self.assertEqual(b64decode(result.content[1].data), PNG)
                    path = Path(files["screen.png"])
                    self.assertEqual(path.parent.parent, fake_root / "artifacts" / result.structuredContent["session"])
                    capture_dirs.append(path.parent)
                self.assertNotEqual(*capture_dirs)
                self.assertIn("--text=--literal target", json.loads(after.content[0].text)["args"])
                self.assertIn("--inspect", json.loads(after.content[0].text)["args"])

    async def test_cli_errors_and_evidence_are_preserved(self):
        with TemporaryDirectory() as directory:
            fake_root = Path(directory)
            (fake_root / "android_runner.py").write_text(FAKE_CLI, encoding="utf-8")
            async with self.connect(fake_root) as client:
                ambiguous = await client.call_tool("tap_target", {"selector": "text", "value": "Duplicate"})
                self.assertTrue(ambiguous.isError)
                self.assertEqual(ambiguous.structuredContent["error_code"], "TARGET_AMBIGUOUS")
                self.assertIn("2 UI nodes", ambiguous.content[0].text)
                self.assertEqual(ambiguous.structuredContent["artifacts"], {})
                failed = await client.call_tool("instrument", {"component": "app.test/Runner"})
                self.assertTrue(failed.isError)
                self.assertEqual(failed.structuredContent["error_code"], "INSTRUMENTATION_FAILED")
                self.assertIn("instrumentation.txt", failed.structuredContent["artifacts"])
                self.assertEqual(failed.content[1].text, "Test runner failed.")


if __name__ == "__main__":
    unittest.main()
