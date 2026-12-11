import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from oai_bridge.manager import Manager


class ManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = Path(self.tmp.name)
        self.managers = []

    async def asyncTearDown(self):
        for manager in self.managers:
            await manager.close()
        self.tmp.cleanup()

    def manager(self, script, concurrency=2):
        manager = Manager({"max_concurrency": concurrency, "experts": {
            "test": {"backend": "command", "command": [sys.executable, "-c", script],
                     "instructions": "TEST ROLE"}}}, self.cwd / str(len(self.managers)))
        self.managers.append(manager)
        return manager

    async def test_prompt_and_paging(self):
        m = self.manager("import sys; print(sys.stdin.read())")
        j = m.submit("test", "TASK TOKEN", str(self.cwd), "CONTEXT TOKEN")
        await m.get(j["id"]).task
        result = m.result(j["id"])
        self.assertEqual(result["status"], "completed")
        for text in ["TEST ROLE", "TASK TOKEN", "CONTEXT TOKEN"]:
            self.assertIn(text, result["text"])
        page = m.result(j["id"], limit=5)
        self.assertTrue(page["has_more"])
        self.assertEqual(page["next_offset"], 5)
        self.assertEqual(m.result(j["id"], offset=5)["text"], result["text"][5:])
        metadata = json.loads((m.get(j["id"]).directory / "metadata.json").read_text())
        self.assertEqual(metadata["status"], "completed")

    async def test_failure_and_stderr(self):
        m = self.manager("import sys; print('failure detail', file=sys.stderr); sys.exit(7)")
        j = m.submit("test", "task", str(self.cwd))
        await m.get(j["id"]).task
        self.assertEqual(m.result(j["id"])["status"], "failed")
        self.assertEqual(m.result(j["id"])["exit_code"], 7)
        self.assertIn("failure detail", m.result(j["id"], stream="stderr")["text"])

    async def test_timeout(self):
        m = self.manager("import time; time.sleep(30)")
        j = m.submit("test", "task", str(self.cwd), timeout_seconds=1)
        await m.get(j["id"]).task
        self.assertEqual(m.result(j["id"])["status"], "timed_out")
        self.assertIsNotNone(m.get(j["id"]).process.returncode)

    async def test_queue_and_cancel(self):
        m = self.manager("import time; time.sleep(30)", concurrency=1)
        a = m.submit("test", "a", str(self.cwd))
        b = m.submit("test", "b", str(self.cwd))
        # Let the subprocess launch before cancellation.
        for _ in range(100):
            if m.get(a["id"]).process:
                break
            await asyncio.sleep(.01)
        self.assertEqual(m.get(a["id"]).status, "running")
        self.assertEqual(m.get(b["id"]).status, "queued")
        self.assertEqual((await m.cancel(b["id"]))["status"], "cancelled")
        self.assertEqual((await m.cancel(a["id"]))["status"], "cancelled")
        self.assertIsNotNone(m.get(a["id"]).process.returncode)

    async def test_immediate_cancel(self):
        m = self.manager("print('unused')")
        j = m.submit("test", "task", str(self.cwd))
        self.assertEqual((await m.cancel(j["id"]))["status"], "cancelled")

    async def test_invalid_inputs_and_recursion(self):
        m = self.manager("print('unused')")
        for kwargs in [{"expert": "missing"}, {"task": ""}, {"cwd": "relative"},
                       {"timeout_seconds": 0}, {"task": "x" * 200001}]:
            args = dict(expert="test", task="task", cwd=str(self.cwd)) | kwargs
            with self.assertRaises(ValueError):
                m.submit(**args)
        with patch.dict(os.environ, {"OAI_DEPTH": "1"}):
            with self.assertRaises(ValueError):
                m.submit("test", "task", str(self.cwd))

    async def test_missing_executable(self):
        m = self.manager("pass")
        m.experts["test"]["command"] = [str(self.cwd / "missing")]
        j = m.submit("test", "task", str(self.cwd))
        await m.get(j["id"]).task
        self.assertEqual(m.result(j["id"])["status"], "failed")
        self.assertIn("FileNotFoundError", m.result(j["id"])["error"])

    async def test_shutdown(self):
        m = self.manager("import time; time.sleep(30)")
        j = m.submit("test", "task", str(self.cwd))
        await m.close()
        self.assertEqual(m.get(j["id"]).status, "cancelled")
        with self.assertRaises(ValueError):
            m.submit("test", "task", str(self.cwd))

    async def test_concurrent_cancel_during_spawn(self):
        m = self.manager("import time; time.sleep(30)")
        original = asyncio.create_subprocess_exec
        spawned = asyncio.Event()
        release = asyncio.Event()
        children = []

        async def delayed_spawn(*args, **kwargs):
            process = await original(*args, **kwargs)
            children.append(process)
            spawned.set()
            await release.wait()
            return process

        with patch("oai_bridge.manager.asyncio.create_subprocess_exec", delayed_spawn):
            j = m.submit("test", "task", str(self.cwd))
            await spawned.wait()
            first = asyncio.create_task(m.cancel(j["id"]))
            await asyncio.sleep(0)
            second = asyncio.create_task(m.cancel(j["id"]))
            await asyncio.sleep(0)
            # A cancelled caller must not interrupt child cleanup.
            first.cancel()
            release.set()
            await asyncio.gather(first, second, return_exceptions=True)
        self.assertEqual(m.get(j["id"]).status, "cancelled")
        self.assertIs(m.get(j["id"]).process, children[0])
        self.assertIsNotNone(children[0].returncode)

    async def test_answer_stream_keeps_offsets(self):
        m = self.manager("print('long progress log' * 20)")
        j = m.submit("test", "task", str(self.cwd))
        await m.get(j["id"]).task
        # Exercise native-agent answer selection independently of subprocess launch.
        m.experts["test"]["backend"] = "codex"
        before = m.result(j["id"])
        self.assertEqual(before["stream"], "answer")
        self.assertEqual(before["text"], "")
        self.assertEqual(before["next_offset"], 0)
        self.assertIn("progress", m.result(j["id"], stream="stdout")["text"])
        (m.get(j["id"]).directory / "answer.txt").write_text("Final answer")
        after = m.result(j["id"], offset=before["next_offset"])
        self.assertEqual(after["text"], "Final answer")

    async def test_command_contracts(self):
        m = self.manager("pass")
        j = m.submit("test", "task", str(self.cwd))
        codex = m._command({"backend": "codex", "model": "test-model"}, m.get(j["id"]))
        claude = m._command({"backend": "claude"}, m.get(j["id"]))
        self.assertEqual(codex[-1], "-")
        self.assertIn('approval_policy="never"', codex)
        self.assertIn("--strict-mcp-config", claude)
        self.assertIn("dontAsk", claude)
        await m.cancel(j["id"])


if __name__ == "__main__":
    unittest.main()
