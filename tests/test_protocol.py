import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"experts": {"echo": {
                "backend": "command", "command": [sys.executable, "-c",
                "import sys; print('MCP_OK'); sys.stdin.read()"]}}}))
            params = StdioServerParameters(command=sys.executable,
                args=["-m", "oai_bridge.server", "--config", str(path)])
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    self.assertEqual({t.name for t in tools.tools}, {
                        "list_experts", "delegate_task", "get_task", "get_result",
                        "cancel_task", "list_tasks"})
                    bad = await session.call_tool("delegate_task", {
                        "expert": "missing", "task": "hello", "cwd": tmp})
                    self.assertTrue(bad.isError)
                    result = await session.call_tool("delegate_task", {
                        "expert": "echo", "task": "hello", "cwd": tmp})
                    self.assertFalse(result.isError)
                    jid = json.loads(result.content[0].text)["id"]
                    for _ in range(100):
                        state = await session.call_tool("get_task", {"job_id": jid})
                        data = json.loads(state.content[0].text)
                        if data["status"] == "completed":
                            break
                        await asyncio.sleep(.02)
                    self.assertEqual(data["status"], "completed")
                    output = await session.call_tool("get_result", {"job_id": jid})
                    self.assertIn("MCP_OK", json.loads(output.content[0].text)["text"])


if __name__ == "__main__":
    unittest.main()
