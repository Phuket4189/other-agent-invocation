"""Live smoke check: invokes both configured local agents with a tiny prompt."""
import asyncio
import json
from pathlib import Path

from oai_bridge.manager import Manager


async def main():
    project = Path(__file__).resolve().parent.parent
    config = json.loads((project / "experts.json").read_text())
    root = project / "data" / "live-smoke"
    root.mkdir(parents=True, exist_ok=True)
    manager = Manager(config, root / "runs")
    try:
        jobs = [manager.submit(name, "Reply with exactly OAI_BRIDGE_OK. Use no tools.",
                               str(root), timeout_seconds=60)
                for name in ("code-reviewer", "architect")]
        await asyncio.gather(*(manager.get(j["id"]).task for j in jobs))
        results = [manager.result(j["id"]) for j in jobs]
        for result in results:
            result["stderr"] = manager.result(result["id"], stream="stderr")["text"]
        (root / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
        for r in results:
            print(json.dumps({"expert": r["expert"], "status": r["status"],
                              "exit_code": r["exit_code"], "answer": r["text"][:400],
                              "error": r["error"]}, ensure_ascii=False))
    finally:
        await manager.close()


if __name__ == "__main__":
    asyncio.run(main())
