import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from image_segments import SegmentError, edit_segments, segment_image

if os.name == "nt":
    import msvcrt
else:
    import fcntl

HERE = Path(__file__).resolve().parent
TOOL_PATHS = {
    "ego-browser": Path.home() / ".local/bin/ego-browser",
    "aside": Path.home() / ".local/bin/aside",
    "ffmpeg": Path("/opt/homebrew/bin/ffmpeg"),
    "ffprobe": Path("/opt/homebrew/bin/ffprobe"),
}
TOOL_ENV = {name: "FLOW_BRIDGE_" + name.upper().replace("-", "_") for name in TOOL_PATHS}
FLOW_URL = re.compile(r"https://flow\.google\.com/project/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/?")
JOB_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
KST = timezone(timedelta(hours=9), "KST")
IMAGE_ASPECTS = ("8:1", "4:1", "21:9", "16:9", "3:2", "4:3", "5:4", "1:8", "1:4", "9:16", "2:3", "3:4", "4:5", "1:1")
IMAGE_RESOLUTIONS = ("1K", "2K")
IMAGE_THINKING = ("낮음", "보통", "높음")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


class BridgeError(Exception):
    pass


def executable(name):
    override = os.environ.get(TOOL_ENV[name])
    path = shutil.which(override or name)
    if path:
        return path
    fallback = TOOL_PATHS[name]
    if not override and sys.platform == "darwin" and os.access(fallback, os.X_OK) and fallback.is_file():
        return str(fallback)
    if not override and os.name == "nt" and name == "aside":
        win_aside = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Aside/CLI/current/aside.exe"
        if win_aside.is_file():
            return str(win_aside)
    raise BridgeError(f"{name} 실행 파일을 찾을 수 없습니다. 설치 후 앱을 다시 시작하세요.")


def resolve_backend(backend=None):
    choice = (backend or os.environ.get("FLOW_BRIDGE_BACKEND") or "auto").strip().lower()
    if choice not in ("auto", "ego", "aside"):
        raise BridgeError("backend는 auto, ego, aside 중 하나여야 합니다.")
    if choice == "ego":
        return "ego", executable("ego-browser")
    if choice == "aside":
        return "aside", executable("aside")
    if os.environ.get(TOOL_ENV["ego-browser"]):
        return "ego", executable("ego-browser")
    if os.environ.get(TOOL_ENV["aside"]):
        return "aside", executable("aside")
    try:
        return "ego", executable("ego-browser")
    except BridgeError:
        pass
    try:
        return "aside", executable("aside")
    except BridgeError:
        raise BridgeError("ego-browser(Ego Lite) 또는 aside(Aside CLI) 실행 파일을 찾을 수 없습니다. 설치 후 앱을 다시 시작하세요.") from None


def now():
    return datetime.now(KST).isoformat(timespec="seconds")


def absolute(path):
    if not Path(path).is_absolute():
        raise BridgeError("절대 경로를 입력하세요.")
    return Path(path).resolve()


def project_url(value):
    if not FLOW_URL.fullmatch(value):
        raise BridgeError("Flow 프로젝트 URL을 입력하세요. https://flow.google.com/project/…")
    return value.rstrip("/")


@contextmanager
def browser_lock():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path.home() / "Library/Application Support"
    lock_dir = base / "google-flow-bridge"
    lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (lock_dir / "browser.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if not isinstance(error, BlockingIOError) and error.errno != errno.EACCES:
                raise
            raise BridgeError("다른 에이전트가 Flow를 사용 중입니다. 끝난 뒤 다시 실행하세요.") from None
        yield


def write_json(path, data):
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def job_file(workspace, job_id, *, new=False):
    root = absolute(workspace)
    if not root.is_dir():
        raise BridgeError("편집 작업 폴더가 존재해야 합니다.")
    if not JOB_ID.fullmatch(job_id):
        raise BridgeError("job_id는 영문, 숫자, 밑줄, 하이픈으로 구성된 1~64자입니다.")
    folder = root / "flow" / job_id
    if not folder.resolve().is_relative_to(root):
        raise BridgeError("작업 폴더가 편집 작업 폴더 밖을 가리킵니다.")
    if new:
        try:
            folder.mkdir(parents=True, mode=0o700)
        except FileExistsError:
            raise BridgeError(f"이미 있는 작업입니다. status 또는 collect를 사용하세요. job_id={job_id}") from None
    return folder / "flow-job.json"


def load_job(path):
    if not path.is_file():
        raise BridgeError(f"작업 기록을 찾을 수 없습니다. {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def browser(action, backend=None, **data):
    kind, exe_path = resolve_backend(backend)
    identity = data.get("manifest") or data.get("project_url") or action
    space_name = "Flow Bridge " + hashlib.sha256(identity.encode()).hexdigest()[:12]
    message = json.dumps({"action": action, "space_name": space_name, **data}, ensure_ascii=True)
    if kind == "ego":
        script = f"const job = {message};\n" + (HERE / "flow-browser.js").read_text(encoding="utf-8")
        cmd = [exe_path, "nodejs"]
        run_kw = {"input": script, "timeout": 100}
        label = "Ego Lite"
    else:
        raw_js = (HERE / "flow-aside.js").read_text(encoding="utf-8")
        compact_js = "\n".join(line.lstrip() for line in raw_js.splitlines() if line.strip())
        script = f"const job = {message};\n" + compact_js
        cmd = [exe_path, "repl", script]
        run_kw = {"timeout": 120}
        label = "Aside CLI"
    try:
        result = subprocess.run(cmd, encoding="utf-8", errors="replace",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                check=False, **run_kw)
    except subprocess.TimeoutExpired:
        raise BridgeError(f"{label} 실행 시간이 초과됐습니다. 작업 상태를 확인하세요.") from None
    for line in reversed(result.stdout.splitlines()):
        if line.startswith("FLOW_BRIDGE "):
            response = json.loads(line.removeprefix("FLOW_BRIDGE "))
            if "error" in response:
                raise BridgeError(response["error"])
            return response
    raise BridgeError(f"{label}가 유효한 응답을 반환하지 않았습니다. 앱과 Flow 로그인 상태를 확인하세요.")


def doctor(flow=False, image_only=False, backend=None):
    kind, browser_exe = resolve_backend(backend)
    browser_tool = "ego-browser" if kind == "ego" else "aside"
    paths = {browser_tool: browser_exe}
    if not image_only:
        paths["ffmpeg"] = executable("ffmpeg")
        paths["ffprobe"] = executable("ffprobe")
    for name, executable_path in paths.items():
        if name == "ego-browser":
            args = ["nodejs"]
            stdin_txt = f"console.log({json.dumps('Flow Bridge 준비')})\n"
        elif name == "aside":
            args = ["--version"]
            stdin_txt = None
        else:
            args = ["-version"]
            stdin_txt = None
        result = subprocess.run([executable_path, *args], capture_output=True, encoding="utf-8",
                                errors="replace", input=stdin_txt, timeout=25)
        if result.returncode or (name == "ego-browser" and "Flow Bridge 준비" not in result.stdout + result.stderr):
            raise BridgeError(f"{name} 실행 점검에 실패했습니다. 설치 상태를 확인하세요.")
    image_libs = {}
    for mod in ("PIL", "numpy", "cv2"):
        try:
            __import__(mod)
            image_libs[mod] = True
        except ImportError:
            image_libs[mod] = False
    if not all(image_libs.values()):
        missing = [k for k, v in image_libs.items() if not v]
        raise BridgeError(f"이미지 처리 라이브러리가 누락되었습니다: {', '.join(missing)}. uv sync를 다시 실행하세요.")
    result = {"status": "ready", "backend": kind, "executables": paths, "image_libs": image_libs}
    if flow:
        with browser_lock():
            result.update(browser("doctor", backend=backend))
    return result


def register_codex():
    config_dir = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    config = config_dir / "config.toml"
    command = str(Path(sys.executable).absolute())
    args = [str(HERE / "bridge.py"), "serve"]
    env = {}
    for name, key in TOOL_ENV.items():
        try:
            env[key] = executable(name)
        except BridgeError:
            continue
    if TOOL_ENV["ego-browser"] not in env and TOOL_ENV["aside"] not in env:
        raise BridgeError("ego-browser(Ego Lite) 또는 aside(Aside CLI) 실행 파일을 찾을 수 없습니다.")
    settings = {"command": command, "args": args, "startup_timeout_sec": 30,
                "tool_timeout_sec": 960, "env": env}
    had_config = config.exists()
    original = config.read_bytes() if had_config else b""
    try:
        content = original.decode("utf-8")
        existing = tomllib.loads(content).get("mcp_servers", {}).get("google-flow")
    except (ValueError, AttributeError) as error:
        raise BridgeError(f"Codex 설정을 읽을 수 없습니다. {config}") from error
    if existing is not None:
        if not isinstance(existing, dict) or any(existing.get(key) != value for key, value in settings.items()):
            raise BridgeError(f"다른 google-flow 설정이 이미 있습니다. {config}에서 기존 연결을 확인하세요.")
        return {"status": "already_registered", "config": str(config)}

    section = "\n\n[mcp_servers.google-flow]\n"
    for key, value in settings.items():
        if key != "env":
            section += f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
    section += "\n[mcp_servers.google-flow.env]\n"
    for key, value in env.items():
        section += f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
    try:
        tomllib.loads(content + section)
    except ValueError as error:
        raise BridgeError(f"기존 Codex 설정에 서버를 추가할 수 없습니다. {config}") from error
    config_dir.mkdir(parents=True, exist_ok=True)
    temp = config.with_name(f".config.{uuid4().hex}.tmp")
    try:
        with os.fdopen(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
            file.write(original + section.encode("utf-8"))
        if config.exists() != had_config or (had_config and config.read_bytes() != original):
            raise BridgeError("설치 중 Codex 설정이 변경됐습니다. 설치를 다시 실행하세요.")
        os.replace(temp, config)
    finally:
        temp.unlink(missing_ok=True)
    return {"status": "registered", "config": str(config)}


def _optional_tool_env():
    env = {}
    for name, key in TOOL_ENV.items():
        try:
            env[key] = executable(name)
        except BridgeError:
            continue
    return env


def register_json_mcp(config_path: Path, *, include_type: bool = False, include_disabled: bool = False):
    command = str(Path(sys.executable).absolute())
    args = [str(HERE / "bridge.py"), "serve"]
    env = _optional_tool_env()
    desired: dict[str, Any] = {"command": command, "args": args}
    if include_type:
        desired["type"] = "stdio"
    if include_disabled:
        desired["disabled"] = False
    if env:
        desired["env"] = env

    had_config = config_path.exists()
    original = config_path.read_bytes() if had_config else b""
    try:
        data = json.loads(original.decode("utf-8")) if had_config and original.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("root is not object")
    except (ValueError, UnicodeDecodeError) as error:
        raise BridgeError(f"MCP JSON 설정을 읽을 수 없습니다. {config_path}") from error

    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    if not isinstance(servers, dict):
        raise BridgeError(f"mcpServers 형식이 올바르지 않습니다. {config_path}")

    existing = servers.get("google-flow")
    if existing is not None:
        same = isinstance(existing, dict) and existing.get("command") == command and existing.get("args") == args
        if not same:
            raise BridgeError(f"다른 google-flow 설정이 이미 있습니다. {config_path}에서 기존 연결을 확인하세요.")
        return {"status": "already_registered", "config": str(config_path)}

    servers["google-flow"] = desired
    config_path.parent.mkdir(parents=True, exist_ok=True)
    temp = config_path.with_name(f".{config_path.name}.{uuid4().hex}.tmp")
    try:
        with os.fdopen(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
            file.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        if config_path.exists() != had_config or (had_config and config_path.read_bytes() != original):
            raise BridgeError("설치 중 MCP 설정이 변경됐습니다. 설치를 다시 실행하세요.")
        os.replace(temp, config_path)
    finally:
        temp.unlink(missing_ok=True)
    return {"status": "registered", "config": str(config_path)}


def register_claude(include_desktop: bool = False):
    claude_code_cfg = Path(os.environ.get("CLAUDE_CONFIG_PATH") or Path.home() / ".claude.json")
    results = {"claude_code": register_json_mcp(claude_code_cfg, include_type=True)}
    if include_desktop:
        if os.name == "nt":
            appdata = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
            desktop_cfg = appdata / "Claude" / "claude_desktop_config.json"
        else:
            desktop_cfg = Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
        results["claude_desktop"] = register_json_mcp(desktop_cfg)
    return results


def register_antigravity():
    antigravity_cfg = Path(os.environ.get("ANTIGRAVITY_MCP_CONFIG") or Path.home() / ".gemini/antigravity/mcp_config.json")
    return register_json_mcp(antigravity_cfg, include_disabled=True)


def register_all():
    report = {}
    try:
        report["codex"] = register_codex()
    except BridgeError as error:
        report["codex"] = {"status": "skipped", "reason": str(error)}
    try:
        report["claude"] = register_claude(include_desktop=True)
    except BridgeError as error:
        report["claude"] = {"status": "skipped", "reason": str(error)}
    try:
        report["antigravity"] = register_antigravity()
    except BridgeError as error:
        report["antigravity"] = {"status": "skipped", "reason": str(error)}
    return report


def probe(path):
    result = subprocess.run([executable("ffprobe"), "-v", "error", "-show_format", "-show_streams",
                             "-of", "json", str(path)], capture_output=True, encoding="utf-8",
                            errors="replace", timeout=20)
    if result.returncode:
        raise BridgeError("FFprobe가 영상 파일을 읽지 못했습니다.")
    info = json.loads(result.stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    duration = float(info["format"].get("duration", 0))
    if not video or duration <= 0:
        raise BridgeError("영상 스트림 또는 재생 길이를 확인하지 못했습니다.")
    return {"duration": duration, "width": video["width"], "height": video["height"],
            "video_codec": video["codec_name"], "has_audio": any(
                s["codec_type"] == "audio" for s in info["streams"])}


def finalize(path, state, asset):
    clip = path.parent / "source.mp4"
    info = probe(clip)
    with clip.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    state.update(status="complete", completed_at=now(), source=str(clip), sha256=digest,
                 media=info, asset_title=asset.get("title"), downloaded_as=asset.get("original_name"))
    write_json(path, state)
    return summarize(path, state)


def summarize(path, state):
    keys = ("job_id", "job_type", "status", "project_url", "space_id", "model", "aspect", "seconds",
            "resolution", "thinking", "count", "quoted_credits", "source", "extra_sources", "media",
            "sha256", "asset_title")
    return {**{key: state[key] for key in keys if key in state}, "manifest": str(path)}


def probe_image(path):
    from PIL import Image, UnidentifiedImageError
    p = Path(path)
    if not p.is_file():
        raise BridgeError("이미지 파일을 찾지 못했습니다.")
    try:
        with Image.open(p) as im:
            im.verify()
        with Image.open(p) as im:
            return {"width": im.width, "height": im.height, "format": im.format, "mode": im.mode}
    except (UnidentifiedImageError, OSError) as error:
        raise BridgeError("유효한 이미지 파일을 읽지 못했습니다.") from error


def _find_downloaded_image(folder: Path, stem: str = "source") -> Path | None:
    for ext in IMAGE_EXTS:
        cand = folder / f"{stem}{ext}"
        if cand.is_file():
            return cand
    return None


def finalize_image(path, state, asset, downloads=None):
    primary_raw = asset.get("path") if isinstance(asset, dict) else None
    primary = Path(primary_raw) if primary_raw else _find_downloaded_image(path.parent, "source")
    if not primary or not primary.is_file():
        raise BridgeError("다운로드된 이미지 원본을 찾을 수 없습니다.")
    info = probe_image(primary)
    with primary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    extra = []
    if isinstance(downloads, list) and len(downloads) > 1:
        for item in downloads[1:]:
            ep = Path(item.get("path", ""))
            if ep.is_file():
                extra.append({"path": str(ep), "media": probe_image(ep)})
    state.update(status="complete", completed_at=now(), source=str(primary), sha256=digest,
                 media=info, asset_title=asset.get("title") if isinstance(asset, dict) else None,
                 downloaded_as=asset.get("original_name") if isinstance(asset, dict) else None)
    if extra:
        state["extra_sources"] = extra
    write_json(path, state)
    return summarize(path, state)


def _detect_image_ext(path: Path) -> str:
    header = path.read_bytes()[:16]
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return ".webp"
    raise BridgeError("다운로드된 파일이 PNG/JPG/WebP 이미지가 아닙니다.")


def _pick_download_path(item: dict[str, Any]) -> Path | None:
    for key in ("temp_path", "alt_path"):
        raw = item.get(key)
        if raw:
            p = Path(raw)
            if p.is_file():
                return p
    return None


def _ingest_aside_downloads(path: Path, state: dict[str, Any], response: dict[str, Any], *, is_image: bool) -> dict[str, Any]:
    raw_list = response.get("downloads") or []
    if not raw_list:
        return state
    if is_image:
        saved_list = []
        for idx, item in enumerate(raw_list):
            temp_path = _pick_download_path(item)
            if not temp_path:
                raise BridgeError("Aside에서 내려받은 임시 이미지 파일을 찾을 수 없습니다.")
            try:
                ext = _detect_image_ext(temp_path)
                stem = "source" if idx == 0 else f"source_{idx + 1}"
                target = path.parent / f"{stem}{ext}"
                shutil.copyfile(temp_path, target)
                saved_list.append({
                    "title": item.get("title", ""),
                    "original_name": item.get("original_name", ""),
                    "path": str(target),
                })
            finally:
                for key in ("temp_path", "alt_path"):
                    if item.get(key):
                        Path(item[key]).unlink(missing_ok=True)
        state.update(status="downloaded", download=saved_list[0], downloads=saved_list)
        write_json(path, state)
        return state
    item = raw_list[0]
    temp_path = _pick_download_path(item)
    if not temp_path:
        raise BridgeError("Aside에서 내려받은 임시 영상 파일을 찾을 수 없습니다.")
    try:
        header = temp_path.read_bytes()[:12]
        if len(header) < 8 or header[4:8] != b"ftyp":
            raise BridgeError("다운로드가 MP4가 아닙니다.")
        target = path.parent / "source.mp4"
        shutil.copyfile(temp_path, target)
    finally:
        for key in ("temp_path", "alt_path"):
            if item.get(key):
                Path(item[key]).unlink(missing_ok=True)
    state.update(status="downloaded", download={
        "title": item.get("title", ""),
        "original_name": item.get("original_name", ""),
    })
    write_json(path, state)
    return state


def start(workspace, job_id, prompt, model="Omni 1.2 Flash", aspect="9:16",
          seconds=8, resolution="720p", first_frame=None, max_credits=0,
          confirm_credit_spend=False, preflight_project=None, backend=None):
    prompt = prompt.strip()
    if not prompt or len(prompt) > 6000:
        raise BridgeError("프롬프트 길이는 1~6000자입니다.")
    if not 1 <= len(model.strip()) <= 60 or not re.fullmatch(r"[a-zA-Z0-9 .-]+", model):
        raise BridgeError("Flow 모델 이름을 입력하세요.")
    if aspect not in ("9:16", "16:9") or seconds not in (4, 6, 8, 10) or resolution not in ("360p", "720p"):
        raise BridgeError("지원 설정은 9:16/16:9, 4/6/8/10초, 360p/720p입니다. 모델별 옵션은 Flow에서 검증합니다.")
    frame = absolute(first_frame) if first_frame else None
    if frame and (not frame.is_file() or frame.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp")):
        raise BridgeError("시작 프레임은 로컬 PNG, JPG 또는 WebP 파일이어야 합니다.")
    if preflight_project:
        if confirm_credit_spend or max_credits or frame:
            raise BridgeError("preflight는 빈 테스트 프로젝트에서 텍스트 입력과 가격만 확인합니다.")
        with browser_lock():
            return browser("preflight", backend=backend, project_url=project_url(preflight_project), prompt=prompt,
                           model=model, aspect=aspect, seconds=seconds, resolution=resolution)
    if confirm_credit_spend is not True or not 1 <= max_credits <= 500:
        raise BridgeError("명시적으로 생성이 요청된 경우 confirm_credit_spend=true와 1~500 크레딧 상한이 필요합니다.")
    state = dict(job_id=job_id, status="preparing", created_at=now(), prompt=prompt,
                 model=model, aspect=aspect, seconds=seconds, resolution=resolution,
                 first_frame=str(frame) if frame else None, max_credits=max_credits)
    with browser_lock():
        path = job_file(workspace, job_id, new=True)
        write_json(path, state)
        try:
            res = browser("start", backend=backend, manifest=str(path), **state)
            actual = load_job(path)
            for k in ("status", "project_url", "quoted_credits"):
                if k in res and res[k] is not None:
                    actual[k] = res[k]
            write_json(path, actual)
        except BridgeError as error:
            actual = load_job(path)
            raise BridgeError(f"{error} job_id={job_id}, 상태={actual['status']}, 기록={path}") from None
        return summarize(path, load_job(path))


def collect(workspace, job_id, backend=None):
    path = job_file(workspace, job_id)
    with browser_lock():
        state = load_job(path)
        if state["status"] == "complete":
            if not (path.parent / "source.mp4").is_file():
                raise BridgeError("작업 기록에 있는 원본이 없습니다.")
            return summarize(path, state)
        if state["status"] not in ("submitting", "submitted", "downloaded"):
            raise BridgeError(f"회수 가능한 제출 기록이 없습니다. 상태={state['status']}")
        if (path.parent / "source.mp4").is_file():
            return finalize(path, state, state.get("download", {}))
        result = browser("collect", backend=backend, manifest=str(path), download_dir=str(path.parent),
                         project_url=project_url(state["project_url"]),
                         space_id=state.get("space_id"), resolution=state["resolution"])
        if result["status"] != "downloaded":
            return {**summarize(path, state), **result}
        saved = load_job(path)
        if result.get("downloads"):
            saved = _ingest_aside_downloads(path, saved, result, is_image=False)
        return finalize(path, saved, saved["download"])


def pull(workspace, job_id, url, title=None, backend=None):
    url = project_url(url)
    with browser_lock():
        path = job_file(workspace, job_id, new=True)
        state = {"job_id": job_id, "status": "pulling", "created_at": now(), "project_url": url}
        write_json(path, state)
        result = browser("pull", backend=backend, manifest=str(path), download_dir=str(path.parent),
                         project_url=url, title=title)
        saved = load_job(path)
        if result.get("downloads"):
            saved = _ingest_aside_downloads(path, saved, result, is_image=False)
        return finalize(path, saved, saved["download"])


def edit(source, output, start_seconds=0.0, end_seconds=None, mute=False):
    source, output = absolute(source), absolute(output)
    if not source.is_file() or output.suffix.lower() != ".mp4" or not output.parent.is_dir():
        raise BridgeError("읽을 영상 파일과 기존 폴더 안의 출력 .mp4 경로를 입력하세요.")
    if output.exists():
        raise BridgeError("출력 경로가 이미 있습니다. 새 파일명을 사용하세요.")
    source_info = probe(source)
    end_seconds = source_info["duration"] if end_seconds is None else end_seconds
    if not 0 <= start_seconds < end_seconds <= source_info["duration"] + 0.02:
        raise BridgeError("트림 구간은 영상의 재생 길이 안에 있어야 합니다.")
    temp = output.with_name("." + uuid4().hex + ".mp4")
    args = [executable("ffmpeg"), "-nostdin", "-v", "error", "-n", "-ss", str(start_seconds), "-i", str(source),
            "-t", str(end_seconds - start_seconds), "-map", "0:v:0", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if not mute:
        args.extend(["-map", "0:a:0?", "-c:a", "aac"])
    try:
        result = subprocess.run(args + ["-movflags", "+faststart", str(temp)],
                                capture_output=True, encoding="utf-8", errors="replace", timeout=300)
        if result.returncode:
            raise BridgeError("FFmpeg 편집에 실패했습니다.")
        media = probe(temp)
        os.link(temp, output)
    except FileExistsError:
        raise BridgeError("다른 작업이 이미 같은 경로에 저장했습니다.") from None
    finally:
        temp.unlink(missing_ok=True)
    return {"output": str(output), "media": media}


def silence_plan(source, threshold_db=-35.0, minimum_seconds=0.65, padding_seconds=0.12):
    source = absolute(source)
    if not source.is_file():
        raise BridgeError("분석할 영상 파일을 찾지 못했습니다.")
    if not (-65 <= threshold_db <= -10 and 0.15 <= minimum_seconds <= 10
            and 0 <= padding_seconds <= 0.5):
        raise BridgeError("무음 감도, 최소 길이 또는 여백이 허용 범위를 벗어났습니다.")
    media = probe(source)
    if not media["has_audio"]:
        return {"source": str(source), "duration": media["duration"], "status": "no_audio", "cuts": []}
    audio_filter = f"silencedetect=noise={threshold_db}dB:duration={minimum_seconds}"
    result = subprocess.run([executable("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(source), "-map", "0:a:0",
                             "-af", audio_filter, "-f", "null", "-"], capture_output=True,
                            encoding="utf-8", errors="replace", timeout=900)
    if result.returncode:
        raise BridgeError("FFmpeg가 오디오의 무음 구간을 분석하지 못했습니다.")
    duration = media["duration"]
    cuts = []
    start_at = None
    for event, value in re.findall(r"silence_(start|end): (-?[0-9.eE+]+)", result.stderr):
        if event == "start":
            start_at = float(value)
        elif start_at is not None:
            end_at = min(duration, float(value))
            if start_at <= 0.02 and end_at >= duration - 0.02:
                return {"source": str(source), "duration": duration, "status": "review_full_silence",
                        "cuts": []}
            left = round(max(0, start_at) + padding_seconds, 3)
            right = round(end_at - padding_seconds, 3)
            if right - left >= 0.1:
                cuts.append({"start": left, "end": right})
            start_at = None
    return {"source": str(source), "duration": duration, "status": "ready", "cuts": cuts,
            "seconds_saved": round(sum(cut["end"] - cut["start"] for cut in cuts), 3)}


def status(workspace, job_id):
    path = job_file(workspace, job_id)
    return summarize(path, load_job(path))


def _clean_model_name(model: str) -> str:
    return re.sub(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\s]+", "", model).strip()


def image_start(workspace, job_id, prompt, model="Nano Banana 3", aspect="16:9",
                resolution="2K", thinking="보통", count=1, reference_image=None,
                max_credits=0, confirm_credit_spend=False, preflight_project=None, backend=None):
    prompt = prompt.strip()
    if not prompt or len(prompt) > 6000:
        raise BridgeError("프롬프트 길이는 1~6000자입니다.")
    clean_model = _clean_model_name(model)
    if not 1 <= len(clean_model) <= 60 or not re.fullmatch(r"[a-zA-Z0-9 .-]+", clean_model):
        raise BridgeError("Flow 이미지 모델 이름을 입력하세요. (예: Nano Banana 3)")
    if aspect not in IMAGE_ASPECTS:
        raise BridgeError(f"지원하는 이미지 비율은 {', '.join(IMAGE_ASPECTS)}입니다.")
    if resolution not in IMAGE_RESOLUTIONS:
        raise BridgeError("지원하는 이미지 해상도는 1K, 2K입니다.")
    if thinking is not None and thinking not in IMAGE_THINKING:
        raise BridgeError("사고 수준은 낮음, 보통, 높음 중 하나여야 합니다.")
    if count not in (1, 2, 3, 4):
        raise BridgeError("출력 수(count)는 1~4 사이 정수여야 합니다.")
    ref = absolute(reference_image) if reference_image else None
    if ref and (not ref.is_file() or ref.suffix.lower() not in IMAGE_EXTS):
        raise BridgeError("참조 이미지는 로컬 PNG, JPG 또는 WebP 파일이어야 합니다.")
    if preflight_project:
        if confirm_credit_spend or max_credits or ref:
            raise BridgeError("preflight는 빈 테스트 프로젝트에서 텍스트 입력과 가격만 확인합니다.")
        with browser_lock():
            return browser("image_preflight", backend=backend, project_url=project_url(preflight_project), prompt=prompt,
                           model=clean_model, aspect=aspect, resolution=resolution, thinking=thinking, count=count)
    if confirm_credit_spend is not True or not 0 <= max_credits <= 500:
        raise BridgeError("명시적으로 생성이 요청된 경우 confirm_credit_spend=true와 0~500 크레딧 상한이 필요합니다.")
    state = dict(job_id=job_id, job_type="image", status="preparing", created_at=now(), prompt=prompt,
                 model=clean_model, aspect=aspect, resolution=resolution, thinking=thinking, count=count,
                 reference_image=str(ref) if ref else None, max_credits=max_credits)
    with browser_lock():
        path = job_file(workspace, job_id, new=True)
        write_json(path, state)
        try:
            res = browser("image_start", backend=backend, manifest=str(path), **state)
            actual = load_job(path)
            for k in ("status", "project_url", "quoted_credits"):
                if k in res and res[k] is not None:
                    actual[k] = res[k]
            write_json(path, actual)
        except BridgeError as error:
            actual = load_job(path)
            raise BridgeError(f"{error} job_id={job_id}, 상태={actual['status']}, 기록={path}") from None
        return summarize(path, load_job(path))


def image_collect(workspace, job_id, backend=None):
    path = job_file(workspace, job_id)
    with browser_lock():
        state = load_job(path)
        if state["status"] == "complete":
            primary = Path(state.get("source", ""))
            if not primary.is_file():
                raise BridgeError("작업 기록에 있는 이미지 원본이 없습니다.")
            return summarize(path, state)
        if state["status"] not in ("submitting", "submitted", "downloaded"):
            raise BridgeError(f"회수 가능한 이미지 제출 기록이 없습니다. 상태={state['status']}")
        existing = _find_downloaded_image(path.parent, "source")
        if existing:
            return finalize_image(path, state, state.get("download", {"path": str(existing)}), state.get("downloads"))
        result = browser("image_collect", backend=backend, manifest=str(path), download_dir=str(path.parent),
                         project_url=project_url(state["project_url"]),
                         space_id=state.get("space_id"), resolution=state["resolution"], count=state.get("count", 1))
        if result["status"] != "downloaded":
            return {**summarize(path, state), **result}
        saved = load_job(path)
        if result.get("downloads"):
            saved = _ingest_aside_downloads(path, saved, result, is_image=True)
        return finalize_image(path, saved, saved.get("download", {}), saved.get("downloads"))


def image_pull(workspace, job_id, url, title=None, resolution="2K", backend=None):
    url = project_url(url)
    if resolution not in IMAGE_RESOLUTIONS:
        raise BridgeError("지원하는 이미지 해상도는 1K, 2K입니다.")
    with browser_lock():
        path = job_file(workspace, job_id, new=True)
        state = {"job_id": job_id, "job_type": "image", "status": "pulling",
                 "created_at": now(), "project_url": url, "resolution": resolution}
        write_json(path, state)
        result = browser("image_pull", backend=backend, manifest=str(path), download_dir=str(path.parent),
                         project_url=url, title=title, resolution=resolution)
        saved = load_job(path)
        if result.get("downloads"):
            saved = _ingest_aside_downloads(path, saved, result, is_image=True)
        return finalize_image(path, saved, saved.get("download", {}), saved.get("downloads"))


def image_segment(source, output_dir=None, mode="auto", min_area_ratio=0.004, max_segments=20, merge_distance=16):
    src = absolute(source)
    out = absolute(output_dir) if output_dir else (src.parent / f"{src.stem}_segments")
    try:
        return segment_image(src, out, mode=mode, min_area_ratio=min_area_ratio,
                             max_segments=max_segments, merge_distance=merge_distance)
    except SegmentError as error:
        raise BridgeError(str(error)) from None


def image_edit_segment(manifest_path, output_path, operations):
    mpath = absolute(manifest_path)
    opath = absolute(output_path)
    try:
        return edit_segments(mpath, opath, operations)
    except SegmentError as error:
        raise BridgeError(str(error)) from None


def serve():
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("google-flow", instructions=(
        "Google Flow 로컬 브리지. 크레딧 생성은 사용자가 영상 또는 이미지 생성을 명시한 경우에만 시작합니다. "
        "영상은 flow_start/flow_collect, Nano Banana 3 이미지는 flow_image_start/flow_image_collect를 사용합니다. "
        "생성된 이미지의 요소 분리는 flow_image_segment로 segments.json과 preview.png를 만들고, "
        "수정은 flow_image_edit_segment에 operations(delete/move/replace/recolor/add_text)를 전달합니다."
    ))

    @server.tool()
    def flow_start(workspace: str, job_id: str, prompt: str, max_credits: int,
                   confirm_credit_spend: bool = False, model: str = "Omni 1.2 Flash",
                   aspect: str = "9:16", seconds: int = 8, resolution: str = "720p",
                   first_frame: str | None = None) -> dict[str, Any]:
        """Google Flow에서 원본 클립 한 개를 생성하도록 제출합니다. 사용자 생성 요청과 크레딧 상한이 필요합니다."""
        return start(workspace, job_id, prompt, model, aspect, seconds, resolution,
                     first_frame, max_credits, confirm_credit_spend)

    @server.tool()
    def flow_collect(workspace: str, job_id: str) -> dict[str, Any]:
        """제출한 작업에 원본이 나오면 다운로드하고 FFprobe로 확인합니다. pending이면 같은 ID를 다시 조회하세요."""
        return collect(workspace, job_id)

    @server.tool()
    def flow_status(workspace: str, job_id: str) -> dict[str, Any]:
        """로컬 작업 상태와 Flow 프로젝트 URL, 원본 파일 경로를 읽습니다."""
        return status(workspace, job_id)

    @server.tool()
    def flow_pull(workspace: str, job_id: str, url: str, title: str | None = None) -> dict[str, Any]:
        """기존 Flow 프로젝트에서 지정 제목의 클립을 원본으로 가져옵니다. 제목 생략은 영상이 한 개일 때만 가능합니다."""
        return pull(workspace, job_id, url, title)

    @server.tool()
    def flow_edit(source: str, output: str, start_seconds: float = 0.0,
                  end_seconds: float | None = None, mute: bool = False) -> dict[str, Any]:
        """로컬 MP4를 지정 구간으로 자르고 필요하면 음소거합니다. 새 MP4를 저장합니다."""
        return edit(source, output, start_seconds, end_seconds, mute)

    @server.tool()
    def media_silence_plan(source: str, threshold_db: float = -35.0,
                           minimum_seconds: float = 0.65, padding_seconds: float = 0.12) -> dict[str, Any]:
        """로컬 영상에서 무음 컷 후보를 찾습니다. 원본 시간으로 구간을 반환합니다."""
        return silence_plan(source, threshold_db, minimum_seconds, padding_seconds)

    @server.tool()
    def flow_image_start(workspace: str, job_id: str, prompt: str, max_credits: int = 0,
                         confirm_credit_spend: bool = False, model: str = "Nano Banana 3",
                         aspect: str = "16:9", resolution: str = "2K",
                         thinking: str | None = "보통", count: int = 1,
                         reference_image: str | None = None) -> dict[str, Any]:
        """Google Flow에서 Nano Banana 3 등으로 이미지를 생성하도록 제출합니다. confirm_credit_spend=true가 필요합니다."""
        return image_start(workspace, job_id, prompt, model, aspect, resolution, thinking,
                           count, reference_image, max_credits, confirm_credit_spend)

    @server.tool()
    def flow_image_collect(workspace: str, job_id: str) -> dict[str, Any]:
        """제출한 Flow 이미지 작업이 완료되면 원본 이미지를 다운로드하고 크기·해시 정보를 반환합니다."""
        return image_collect(workspace, job_id)

    @server.tool()
    def flow_image_pull(workspace: str, job_id: str, url: str, title: str | None = None,
                        resolution: str = "2K") -> dict[str, Any]:
        """기존 Flow 프로젝트에서 이미지를 원본으로 가져옵니다."""
        return image_pull(workspace, job_id, url, title, resolution)

    @server.tool()
    def flow_image_segment(source: str, output_dir: str | None = None, mode: str = "auto",
                           min_area_ratio: float = 0.004, max_segments: int = 20,
                           merge_distance: int = 16) -> dict[str, Any]:
        """로컬 이미지를 요소별 segments(투명 PNG·배경·번호 미리보기·segments.json)로 분리합니다."""
        return image_segment(source, output_dir, mode, min_area_ratio, max_segments, merge_distance)

    @server.tool()
    def flow_image_edit_segment(manifest_path: str, output_path: str,
                                operations: list[dict[str, Any]]) -> dict[str, Any]:
        """분리된 segments.json을 기준으로 요소 삭제·이동·교체·색상변경·텍스트 추가 후 새 이미지를 합성합니다."""
        return image_edit_segment(manifest_path, output_path, operations)

    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description="Google Flow 원본 생성·회수·편집")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "generate", "preflight"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--prompt", required=True)
        cmd.add_argument("--model", default="Omni 1.2 Flash")
        cmd.add_argument("--aspect", default="9:16")
        cmd.add_argument("--seconds", type=int, default=8)
        cmd.add_argument("--resolution", default="720p")
        cmd.add_argument("--backend", choices=["auto", "ego", "aside"], default=None)
        if name == "preflight":
            cmd.add_argument("--project-url", required=True, dest="preflight_project")
            continue
        cmd.add_argument("--workspace", required=True)
        cmd.add_argument("--job-id", required=True)
        cmd.add_argument("--first-frame")
        cmd.add_argument("--max-credits", required=True, type=int)
        cmd.add_argument("--submit", action="store_true", dest="confirm_credit_spend")
        if name == "generate":
            cmd.add_argument("--wait-seconds", type=int, choices=range(15, 901), default=420,
                             metavar="15..900")
    for name in ("status", "collect", "pull"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--workspace", required=True)
        cmd.add_argument("--job-id", required=True)
        if name != "status":
            cmd.add_argument("--backend", choices=["auto", "ego", "aside"], default=None)
        if name == "pull":
            cmd.add_argument("--url", required=True)
            cmd.add_argument("--title")
    cmd = commands.add_parser("edit")
    cmd.add_argument("source")
    cmd.add_argument("output")
    cmd.add_argument("--start-seconds", type=float, default=0)
    cmd.add_argument("--end-seconds", type=float)
    cmd.add_argument("--mute", action="store_true")
    cmd = commands.add_parser("silence-plan")
    cmd.add_argument("source")
    cmd.add_argument("--threshold-db", type=float, default=-35)
    cmd.add_argument("--minimum-seconds", type=float, default=0.65)
    cmd.add_argument("--padding-seconds", type=float, default=0.12)

    for name in ("image-start", "image-generate", "image-preflight"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--prompt", required=True)
        cmd.add_argument("--model", default="Nano Banana 3")
        cmd.add_argument("--aspect", default="16:9")
        cmd.add_argument("--resolution", default="2K")
        cmd.add_argument("--thinking", default="보통")
        cmd.add_argument("--count", type=int, default=1)
        cmd.add_argument("--backend", choices=["auto", "ego", "aside"], default=None)
        if name == "image-preflight":
            cmd.add_argument("--project-url", required=True, dest="preflight_project")
            continue
        cmd.add_argument("--workspace", required=True)
        cmd.add_argument("--job-id", required=True)
        cmd.add_argument("--reference-image")
        cmd.add_argument("--max-credits", type=int, default=0)
        cmd.add_argument("--submit", action="store_true", dest="confirm_credit_spend")
        if name == "image-generate":
            cmd.add_argument("--wait-seconds", type=int, choices=range(10, 601), default=180, metavar="10..600")

    for name in ("image-collect", "image-pull"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--workspace", required=True)
        cmd.add_argument("--job-id", required=True)
        cmd.add_argument("--backend", choices=["auto", "ego", "aside"], default=None)
        if name == "image-pull":
            cmd.add_argument("--url", required=True)
            cmd.add_argument("--title")
            cmd.add_argument("--resolution", default="2K")

    cmd = commands.add_parser("image-segment")
    cmd.add_argument("source")
    cmd.add_argument("--output-dir")
    cmd.add_argument("--mode", default="auto", choices=["auto", "uniform", "photo", "grid"])
    cmd.add_argument("--min-area-ratio", type=float, default=0.004)
    cmd.add_argument("--max-segments", type=int, default=20)
    cmd.add_argument("--merge-distance", type=int, default=16)

    cmd = commands.add_parser("image-edit-segment")
    cmd.add_argument("manifest_path")
    cmd.add_argument("output_path")
    cmd.add_argument("--operations-json", required=True, help="JSON array string or path to .json file")

    cmd = commands.add_parser("doctor")
    cmd.add_argument("--flow", action="store_true", help="Ego Lite 또는 Aside CLI에서 Flow 시작 화면도 확인합니다.")
    cmd.add_argument("--image-only", action="store_true", help="FFmpeg 없이 브라우저 백엔드와 이미지 라이브러리만 점검합니다.")
    cmd.add_argument("--backend", choices=["auto", "ego", "aside"], default=None)
    commands.add_parser("register-codex")
    cmd = commands.add_parser("register-claude")
    cmd.add_argument("--include-desktop", action="store_true")
    commands.add_parser("register-antigravity")
    commands.add_parser("register-all")
    commands.add_parser("serve")
    options = vars(parser.parse_args())
    command = options.pop("command")
    try:
        if command == "serve":
            serve()
            return
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        if command == "generate":
            deadline = time.monotonic() + options.pop("wait_seconds")
            backend = options.get("backend")
            result = start(**options)
            while time.monotonic() < deadline:
                time.sleep(4)
                result = collect(options["workspace"], options["job_id"], backend=backend)
                if result["status"] != "pending":
                    break
        elif command == "preflight":
            result = start(workspace="", job_id="", **options)
        elif command == "image-generate":
            deadline = time.monotonic() + options.pop("wait_seconds")
            backend = options.get("backend")
            result = image_start(**options)
            while time.monotonic() < deadline:
                time.sleep(3)
                result = image_collect(options["workspace"], options["job_id"], backend=backend)
                if result["status"] != "pending":
                    break
        elif command == "image-preflight":
            result = image_start(workspace="", job_id="", **options)
        elif command == "image-edit-segment":
            raw_ops = options.pop("operations_json")
            ops_path = Path(raw_ops)
            if ops_path.is_file():
                ops = json.loads(ops_path.read_text(encoding="utf-8-sig"))
            else:
                ops = json.loads(raw_ops)
            result = image_edit_segment(options["manifest_path"], options["output_path"], ops)
        else:
            result = {
                "start": start, "collect": collect, "pull": pull,
                "edit": edit, "status": status, "silence-plan": silence_plan,
                "image-start": image_start, "image-collect": image_collect, "image-pull": image_pull,
                "image-segment": image_segment,
                "doctor": doctor, "register-codex": register_codex,
                "register-claude": register_claude, "register-antigravity": register_antigravity,
                "register-all": register_all,
            }[command](**options)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("status") in ("pending", "flow_error"):
            sys.exit(2)
    except (BridgeError, OSError, subprocess.TimeoutExpired) as error:
        print(f"Flow Bridge: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
