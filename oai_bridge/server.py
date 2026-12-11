from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from .manager import Manager


def build_server(config_path: Path):
    config = json.loads(config_path.read_text(encoding="utf-8"))
    root = Path(config.get("data_dir", "data/runs")).expanduser()
    if not root.is_absolute():
        root = config_path.parent / root
    manager = Manager(config, root)

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield {"manager": manager}
        finally:
            await manager.close()

    server = FastMCP("Other Agent Invocation", lifespan=lifespan)

    @server.tool()
    async def list_experts() -> list[dict]:
        """List configured local agent experts and executable availability (not login health)."""
        return manager.list_experts()

    @server.tool()
    async def delegate_task(expert: str, task: str, cwd: str, context: str = "",
                            timeout_seconds: int = 600) -> dict:
        """Start a local expert task; immediately return a job ID. cwd must be absolute.
        Supply a self-contained task and relevant context; parent conversation is not inherited.
        Timeout starts when the process launches, excluding queue time.
        """
        return manager.submit(expert, task, cwd, context, timeout_seconds)

    @server.tool()
    async def get_task(job_id: str) -> dict:
        """Get task state: queued, running, completed, failed, timed_out, cancelled."""
        return manager.get(job_id).public()

    @server.tool()
    async def get_result(job_id: str, offset: int = 0, limit: int = 16000,
                         stream: str = "answer") -> dict:
        """Read answer/stdout/stderr in byte pages; follow next_offset while has_more.
        Output can be partial while running. Inspect status and errors before using the answer.
        UTF-8 characters split at a page boundary are replaced in this byte-oriented view.
        """
        return manager.result(job_id, offset, limit, stream)

    @server.tool()
    async def cancel_task(job_id: str) -> dict:
        """Cancel queued/running task and kill its local process group on POSIX."""
        return await manager.cancel(job_id)

    @server.tool()
    async def list_tasks() -> list[dict]:
        """List tasks created during this MCP server session."""
        return [job.public() for job in manager.jobs.values()]

    return server


def main():
    parser = argparse.ArgumentParser(description="Local expert agent delegation over MCP stdio")
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    build_server(args.config.expanduser().resolve()).run(transport="stdio")


if __name__ == "__main__":
    main()
