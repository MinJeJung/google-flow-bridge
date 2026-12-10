#!/usr/bin/env bash
set -euo pipefail

CLIENT="auto"
SKIP_FLOW_CHECK=0
SKIP_REGISTER=0
IMAGE_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --client)
      CLIENT="${2:-auto}"
      shift 2
      ;;
    --skip-flow-check)
      SKIP_FLOW_CHECK=1
      shift
      ;;
    --skip-register)
      SKIP_REGISTER=1
      shift
      ;;
    --image-only)
      IMAGE_ONLY=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv가 설치되어 있지 않습니다. brew install uv 또는 공식 설치 스크립트로 uv를 먼저 설치하세요." >&2
  exit 1
fi

if [[ "$SKIP_FLOW_CHECK" -eq 0 ]] && ! command -v ego-browser >/dev/null 2>&1 && ! command -v aside >/dev/null 2>&1; then
  echo "[안내] Ego Lite(ego-browser) 또는 Aside CLI(aside)를 찾을 수 없습니다." >&2
  echo "  1) https://lite.ego.app/ (Ego Lite) 또는 Aside를 설치하세요." >&2
  echo "  2) 해당 브라우저에서 https://flow.google.com/ 에 본인 Google 계정으로 로그인하세요." >&2
  echo "  3) Google 계정 웹 언어를 한국어로 설정한 뒤 Flow 화면에 '새 프로젝트'가 보이는지 확인하세요." >&2
  exit 1
fi

uv sync --locked --python 3.12
PY="$SCRIPT_DIR/.venv/bin/python"

if [[ "$SKIP_FLOW_CHECK" -eq 0 ]]; then
  if [[ "$IMAGE_ONLY" -eq 1 ]]; then
    "$PY" bridge.py doctor --flow --image-only
  else
    "$PY" bridge.py doctor --flow
  fi
fi

if [[ "$SKIP_REGISTER" -eq 0 ]]; then
  case "$CLIENT" in
    codex) "$PY" bridge.py register-codex ;;
    claude) "$PY" bridge.py register-claude --include-desktop ;;
    antigravity) "$PY" bridge.py register-antigravity ;;
    all) "$PY" bridge.py register-all ;;
    auto)
      REGISTERED=0
      if command -v codex >/dev/null 2>&1 || [[ -d "$HOME/.codex" ]]; then
        "$PY" bridge.py register-codex
        REGISTERED=1
      fi
      if command -v claude >/dev/null 2>&1 || [[ -f "$HOME/.claude.json" ]] || [[ -d "$HOME/Library/Application Support/Claude" ]]; then
        "$PY" bridge.py register-claude --include-desktop
        REGISTERED=1
      fi
      if [[ -d "$HOME/.gemini/antigravity" ]]; then
        "$PY" bridge.py register-antigravity
        REGISTERED=1
      fi
      if [[ "$REGISTERED" -eq 0 ]]; then
        "$PY" bridge.py register-codex
      fi
      ;;
    *)
      echo "Unsupported --client value: $CLIENT (use auto|all|codex|claude|antigravity)" >&2
      exit 1
      ;;
  esac
fi

echo "Google Flow Bridge MCP 설정이 완료되었습니다. 사용 중인 AI 앱을 재시작하세요."
