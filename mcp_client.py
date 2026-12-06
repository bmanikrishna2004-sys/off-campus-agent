"""How the app calls tools: through the MCP server (USE_MCP=true) or directly (false)."""
import asyncio
import json
import os
import sys

from langsmith import traceable
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import config
import tools


async def _call_via_mcp(name: str, args: dict) -> dict:
    params = StdioServerParameters(command=sys.executable, args=[str(config.ROOT / "mcp_server.py")],
                                   cwd=str(config.ROOT), env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.call_tool(name, args)
    text = "".join(getattr(c, "text", "") for c in (res.content or []))
    if getattr(res, "isError", False):
        raise RuntimeError(f"MCP tool {name} failed: {text[:300]}")
    data = getattr(res, "structuredContent", None)
    if isinstance(data, dict):
        return data.get("result", data) if set(data) == {"result"} else data
    if not text.strip():
        raise RuntimeError(f"MCP tool {name} returned nothing")
    return json.loads(text)


@traceable(run_type="tool", name="mcp_tool")
def call_tool(name: str, **args) -> dict:
    if config.USE_MCP:
        return asyncio.run(_call_via_mcp(name, args))
    return getattr(tools, name)(**args)


if __name__ == "__main__":  # smoke test: python mcp_client.py
    async def _list():
        params = StdioServerParameters(command=sys.executable, args=[str(config.ROOT / "mcp_server.py")],
                                       cwd=str(config.ROOT), env=dict(os.environ))
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return [t.name for t in (await s.list_tools()).tools]
    print("MCP tools:", asyncio.run(_list()))
