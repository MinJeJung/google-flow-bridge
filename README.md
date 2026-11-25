# Google Flow Bridge

Ego Lite 로그인 세션으로 Google Flow 영상 클립을 생성하고 원본 MP4를 로컬 편집 폴더에 저장합니다. `google-flow`는 Codex, Claude Code, Antigravity에서 사용할 수 있는 로컬 stdio MCP 서버입니다.

## Windows 10·11에서 Codex에 연결

1. [Ego Lite](https://lite.ego.app/)를 설치하고 첫 설정을 마칩니다. Ego Lite에서 [Google Flow](https://flow.google.com/)에 직접 로그인합니다. Google 계정의 웹 표시 언어를 한국어로 설정한 뒤 Flow를 다시 열어 **새 프로젝트** 버튼이 보이는지 확인합니다. Flow UI 자동화는 한국어 화면을 기준으로 합니다.
2. GitHub에서 **Code → Download ZIP**으로 프로젝트를 받고, `%LOCALAPPDATA%\GoogleFlowBridge` 같은 로컬 폴더에 압축을 풉니다. 기존 영상 작업 폴더도 NTFS 로컬 디스크에 두세요.
3. 새 PowerShell 창에서 `setup-windows.ps1`이 있는 폴더로 이동하고 실행합니다. ZIP에서 받은 스크립트가 차단된 경우 파일을 확인한 후 `Unblock-File .\setup-windows.ps1`을 먼저 실행합니다.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\setup-windows.ps1
   ```

   설치 스크립트는 필요한 경우 WinGet으로 `uv`와 FFmpeg를 설치합니다. `uv`가 Python 3.12 가상환경과 잠금 파일의 의존성을 준비합니다. 이어서 Ego Lite와 한국어 Flow 시작 화면을 확인하고 Codex 설정에 서버를 추가합니다. 이미 다른 `google-flow` 서버가 등록되어 있으면 기존 설정을 확인할 수 있도록 중단합니다.

4. Codex를 다시 시작해서 새 대화를 엽니다. 터미널에서 `codex mcp get google-flow`로 등록을 확인할 수 있습니다. Flow 시작 화면을 다시 점검하려면 다음 명령을 실행합니다. 화면만 확인하며 크레딧을 사용하지 않습니다.

   ```powershell
   .\.venv\Scripts\python.exe .\bridge.py doctor --flow
   ```

터미널에서 브리지를 직접 실행할 때는 아래 예시의 `flow-bridge`를 `.\.venv\Scripts\python.exe .\bridge.py`로 바꿉니다. 예시에서 여러 줄을 잇는 `\`는 PowerShell에서 빼고 한 줄로 입력합니다.

## macOS에서 연결

Ego Lite와 FFmpeg를 설치하고 Ego Lite의 한국어 Flow 화면에 로그인합니다. 저장소 폴더에서 `uv sync --locked --python 3.12`를 실행합니다. `.venv/bin/python bridge.py doctor --flow`로 확인합니다. 새로 연결할 때는 `codex mcp add google-flow -- /절대/프로젝트/경로/.venv/bin/python /절대/프로젝트/경로/bridge.py serve`를 사용합니다.

## GTAI-1/flow-mcp와 비교

| 항목 | Google Flow Bridge | [GTAI-1/flow-mcp](https://github.com/GTAI-1/flow-mcp) |
|---|---|---|
| 브라우저 | Ego Lite 로그인 세션과 한국어 Flow UI | 전용 Chrome 프로필에서 CDP로 Flow 조작 |
| Windows 준비 | PowerShell로 의존성 설치, 환경 점검, Codex 등록 | Node.js 22 이상, `npm install`, 빌드, 전용 Chrome 로그인, MCP 등록 |
| 영상 작업 | 단일 영상 제출, 원본 회수, FFprobe 검증, 트림·음소거·무음 분석 | 여러 장면 생성 및 연결, 로컬 Flow Studio 패널, 편집·내레이션 도구 |
| 크레딧 확인 | 생성 승인과 상한 필수. 제출 직전에 가격·영상 옵션 재확인 | Flow 화면의 예상 가격을 확인하고 상한을 넘는 장면을 건너뜀 |

## 생성과 회수

편집할 폴더의 **절대 경로**와 사용 중인 프로젝트 안에서 고유한 장면 ID를 지정합니다. 생성은 사용자가 요청한 경우에만 실행합니다.

```sh
flow-bridge generate --workspace "/절대/편집폴더" --job-id scene-01 \
  --prompt "A static wide shot of a coastal lighthouse at dawn." \
  --aspect 9:16 --seconds 8 --resolution 720p --max-credits 30 --submit
```

기본값은 Omni 1.2 Flash, 9:16, 8초, 720p, 클립 한 개입니다. 16:9도 지정할 수 있습니다. 모델과 화면에 표시되는 예상 크레딧이 요청과 맞을 때만 생성 버튼을 누릅니다. 필요하면 `--first-frame "/절대/첫프레임.png"`로 시작 이미지를 첨부합니다. 작업별 Flow 프로젝트가 생성됩니다.

시간 초과나 연결 중단 시 같은 ID의 상태를 조회합니다. `submitting`은 클릭 전 기록이며 Flow 응답이 불확실할 수 있습니다. `collect`는 기존 작업만 읽습니다. `start`는 제출 단계에서 반환하고, `generate`는 회수까지 기다립니다.

```sh
flow-bridge status  --workspace "/절대/편집폴더" --job-id scene-01
flow-bridge collect --workspace "/절대/편집폴더" --job-id scene-01
```

이미 만든 Flow 영상은 `pull --workspace … --job-id … --url "프로젝트 URL"`로 가져옵니다. 프로젝트에 영상이 여러 개면 `--title`로 정확한 제목을 지정합니다.

## 편집 폴더

```text
flow/scene-01/source.mp4
flow/scene-01/flow-job.json
```

작업 기록에는 Flow 링크, 모델, 프롬프트와 영상 길이·크기·SHA-256이 포함됩니다. 기존 영상은 Flow에서 프롬프트를 재사용할 수 있을 때 기록합니다. HyperFrames에서는 편집 폴더 기준 상대 경로 `flow/scene-01/source.mp4`를 타임라인 영상의 `src`에 사용합니다.

```sh
flow-bridge silence-plan "/절대/편집폴더/촬영.mp4"
flow-bridge edit "/절대/편집폴더/flow/scene-01/source.mp4" "/절대/편집폴더/scene-01-cut.mp4" \
  --start-seconds 0.5 --end-seconds 5 --mute
```

무음 분석은 컷 후보를 원본의 초 단위로 반환합니다. 기본값은 -35 dB, 최소 0.65초, 컷 양쪽 여백 0.12초입니다. 무음 기준은 영상에 맞춰 조절합니다. `edit`는 선택한 구간을 새 MP4로 내보냅니다.

MCP에는 `flow_start`, `flow_collect`, `flow_status`, `flow_pull`, `flow_edit`, `media_silence_plan`이 있습니다. `flow_start`는 명시적 생성 요청과 `confirm_credit_spend=true`, `max_credits`를 요구합니다.

## 환경과 검증 범위

같은 기기에서 여러 클라이언트가 동시에 Flow를 조작하지 않도록 파일 잠금을 사용합니다. GitHub Actions에서 Windows와 macOS의 MCP 초기화, 크레딧 승인 확인, 파일 잠금, Codex 등록과 스크립트 문법을 검사합니다. Windows 데스크톱에서 Ego Lite 로그인 이후의 영상 생성과 다운로드는 실제 계정에서 확인해야 합니다.
