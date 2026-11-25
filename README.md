# Google Flow Bridge

Mac의 Ego Lite 로그인 세션으로 Flow 영상 클립을 생성하고 원본 MP4를 로컬 편집 폴더에 저장합니다. Codex, Claude Code, Antigravity에 같은 stdio MCP 서버가 등록되어 있습니다. 새 대화나 MCP 새로고침에서 `google-flow`가 표시됩니다.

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

Ego Lite 로그인 세션과 한국어 Flow UI, Homebrew의 FFmpeg와 FFprobe를 사용합니다. 같은 Mac에서 실행되는 여러 클라이언트의 브라우저 작업을 직렬화합니다. 기존 MP4 회수, FFmpeg 편집, 무음 컷 후보, 생성 설정·가격, MCP 도구 등록을 확인했습니다. 유료 생성과 HyperFrames 렌더는 실제 실행이 필요합니다.
