import asyncio
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge


async def check_mcp():
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "bridge.py"), "serve"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            assert (await client.initialize()).serverInfo.name == "google-flow"
            tools = {item.name for item in (await client.list_tools()).tools}
            assert tools == {"flow_start", "flow_collect", "flow_status", "flow_pull", "flow_edit", "media_silence_plan"}
            denied = await client.call_tool("flow_start", {"workspace": str(ROOT), "job_id": "smoke",
                                                          "prompt": "Smoke test", "max_credits": 0})
            assert denied.isError
            missing = await client.call_tool("flow_status", {"workspace": str(ROOT), "job_id": "smoke"})
            assert missing.isError


def check_lock(root):
    # Give both processes the same isolated lock directory.
    env = {"LOCALAPPDATA": str(root), "HOME": str(root)}
    child = """
import sys
from bridge import browser_lock, BridgeError
try:
    with browser_lock():
        pass
except BridgeError:
    sys.exit(8)
"""
    cmd = [sys.executable, "-c", child]
    with patch.dict(os.environ, env):
        with bridge.browser_lock():
            assert subprocess.run(cmd, cwd=ROOT, timeout=10).returncode == 8
        assert subprocess.run(cmd, cwd=ROOT, timeout=10).returncode == 0


def check_registration(root):
    config = root / "config.toml"
    original = b'[mcp_servers.another]\ncommand = "other"\n'
    config.write_bytes(original)
    tool_env = {key: sys.executable for key in bridge.TOOL_ENV.values()}
    with patch.dict(os.environ, {"CODEX_HOME": str(root), **tool_env}):
        assert bridge.register_codex()["status"] == "registered"
        initial = config.read_bytes()
        assert initial.startswith(original)
        settings = tomllib.loads(initial.decode("utf-8"))["mcp_servers"]["google-flow"]
        assert Path(settings["command"]) == Path(sys.executable)
        assert settings["args"] == [str(ROOT / "bridge.py"), "serve"]
        assert set(settings["env"]) == set(tool_env)
        assert settings["tool_timeout_sec"] >= 900
        assert bridge.register_codex()["status"] == "already_registered"
        assert config.read_bytes() == initial
        config.write_bytes(initial.replace(b'tool_timeout_sec = 960', b'tool_timeout_sec = 300'))
        try:
            bridge.register_codex()
        except bridge.BridgeError:
            assert b'tool_timeout_sec = 300' in config.read_bytes()
        else:
            raise AssertionError("An existing server was not detected")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="flow smoke ") as folder:
        check_lock(Path(folder))
        check_registration(Path(folder))
    asyncio.run(check_mcp())
    print("Bridge smoke test passed")
