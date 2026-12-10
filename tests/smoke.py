import asyncio
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge


EXPECTED_TOOLS = {
    "flow_start",
    "flow_collect",
    "flow_status",
    "flow_pull",
    "flow_edit",
    "media_silence_plan",
    "flow_image_start",
    "flow_image_collect",
    "flow_image_pull",
    "flow_image_segment",
    "flow_image_edit_segment",
}


def make_sample_image(path: Path) -> None:
    img = Image.new("RGBA", (640, 400), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([50, 80, 190, 260], fill=(37, 99, 235, 255))
    draw.ellipse([250, 90, 390, 230], fill=(234, 179, 8, 255))
    draw.rounded_rectangle([440, 100, 590, 270], radius=20, fill=(16, 185, 129, 255))
    img.save(path, format="PNG")


def make_replacement_icon(path: Path) -> None:
    img = Image.new("RGBA", (140, 140), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.polygon([(70, 15), (125, 120), (15, 120)], fill=(220, 38, 38, 255))
    img.save(path, format="PNG")


async def check_mcp(temp_dir: Path):
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "bridge.py"), "serve"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            assert (await client.initialize()).serverInfo.name == "google-flow"
            tools = {item.name for item in (await client.list_tools()).tools}
            assert tools == EXPECTED_TOOLS, f"Unexpected tools: {tools}"

            denied_video = await client.call_tool("flow_start", {
                "workspace": str(ROOT), "job_id": "smoke",
                "prompt": "Smoke test", "max_credits": 0,
            })
            assert denied_video.isError

            denied_image = await client.call_tool("flow_image_start", {
                "workspace": str(ROOT), "job_id": "smoke-img",
                "prompt": "Smoke image test", "max_credits": 0,
            })
            assert denied_image.isError

            missing = await client.call_tool("flow_status", {"workspace": str(ROOT), "job_id": "smoke"})
            assert missing.isError

            # Test image segmentation + editing over MCP stdio
            sample_path = temp_dir / "sample.png"
            replace_path = temp_dir / "triangle.png"
            seg_dir = temp_dir / "sample_segments"
            edited_path = temp_dir / "edited.png"
            make_sample_image(sample_path)
            make_replacement_icon(replace_path)

            seg_res = await client.call_tool("flow_image_segment", {
                "source": str(sample_path),
                "output_dir": str(seg_dir),
                "mode": "uniform",
                "min_area_ratio": 0.01,
            })
            assert not seg_res.isError, seg_res
            seg_data = json.loads(seg_res.content[0].text)
            assert len(seg_data["segments"]) == 3, f"Expected 3 segments, got {len(seg_data['segments'])}"
            assert Path(seg_data["preview"]).is_file()
            assert Path(seg_data["background"]).is_file()
            for seg in seg_data["segments"]:
                assert Path(seg["file"]).is_file()

            edit_res = await client.call_tool("flow_image_edit_segment", {
                "manifest_path": seg_data["manifest"],
                "output_path": str(edited_path),
                "operations": [
                    {"action": "delete", "segment_id": "seg_01"},
                    {"action": "move", "segment_id": "seg_02", "dx": 20, "dy": -15, "scale": 1.1},
                    {"action": "replace", "segment_id": "seg_03", "image_path": str(replace_path)},
                    {"action": "add_text", "text": "Edited OK", "x": 40, "y": 20, "size": 24, "color": "#111827"},
                ],
            })
            assert not edit_res.isError, edit_res
            edit_data = json.loads(edit_res.content[0].text)
            assert edit_data["applied_operations"] == 4
            assert edited_path.is_file()
            with Image.open(edited_path) as out_im:
                assert out_im.size == (640, 400)
                # Verify seg_01 center area became white background after deletion
                px = out_im.convert("RGB").getpixel((120, 170))
                assert px[0] > 235 and px[1] > 235 and px[2] > 235, f"seg_01 was not deleted cleanly: {px}"


def check_lock(root: Path):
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


def check_registration(root: Path):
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
        config.write_bytes(initial.replace(b"tool_timeout_sec = 960", b"tool_timeout_sec = 300"))
        try:
            bridge.register_codex()
        except bridge.BridgeError:
            assert b"tool_timeout_sec = 300" in config.read_bytes()
        else:
            raise AssertionError("An existing server was not detected")

    # Test JSON client registrations (Claude & Antigravity)
    claude_cfg = root / ".claude.json"
    ag_cfg = root / "mcp_config.json"
    with patch.dict(os.environ, {
        "CLAUDE_CONFIG_PATH": str(claude_cfg),
        "ANTIGRAVITY_MCP_CONFIG": str(ag_cfg),
        **tool_env,
    }):
        assert bridge.register_claude(include_desktop=False)["claude_code"]["status"] == "registered"
        assert bridge.register_claude(include_desktop=False)["claude_code"]["status"] == "already_registered"
        assert bridge.register_antigravity()["status"] == "registered"
        assert bridge.register_antigravity()["status"] == "already_registered"
        c_data = json.loads(claude_cfg.read_text(encoding="utf-8"))
        assert c_data["mcpServers"]["google-flow"]["type"] == "stdio"
        a_data = json.loads(ag_cfg.read_text(encoding="utf-8"))
        assert a_data["mcpServers"]["google-flow"]["disabled"] is False


def check_backend_resolution():
    with patch.dict(os.environ, {"FLOW_BRIDGE_EGO_BROWSER": sys.executable}, clear=False):
        os.environ.pop("FLOW_BRIDGE_BACKEND", None)
        kind, path = bridge.resolve_backend("auto")
        assert kind == "ego" and path == sys.executable

    with patch.dict(os.environ, {"FLOW_BRIDGE_ASIDE": sys.executable, "FLOW_BRIDGE_BACKEND": "aside"}, clear=False):
        kind, path = bridge.resolve_backend("auto")
        assert kind == "aside" and path == sys.executable

    with patch.object(bridge, "executable", side_effect=lambda name: sys.executable if name == "aside" else (_ for _ in ()).throw(bridge.BridgeError("missing"))):
        with patch.dict(os.environ, {}, clear=False):
            for k in ("FLOW_BRIDGE_BACKEND", "FLOW_BRIDGE_EGO_BROWSER", "FLOW_BRIDGE_ASIDE"):
                os.environ.pop(k, None)
            kind, path = bridge.resolve_backend("auto")
            assert kind == "aside" and path == sys.executable


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="flow smoke ") as folder:
        tmp = Path(folder)
        check_backend_resolution()
        check_lock(tmp)
        check_registration(tmp)
        asyncio.run(check_mcp(tmp))
    print("Bridge smoke test passed")
