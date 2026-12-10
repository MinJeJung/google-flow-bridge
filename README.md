# Google Flow Bridge

본인의 Google 계정 구독(Ego Lite 또는 Aside CLI 로그인 세션)으로 **Google Flow 웹 UI**를 직접 연동해 **Nano Banana 3 이미지 생성·회수**, **이미지 요소별 `segments` 분리 및 수정**, **영상 클립(Omni/Veo) 생성·회수·편집**을 수행하는 로컬 stdio MCP 서버입니다. Codex, Claude Code, Claude Desktop, Antigravity에서 바로 사용할 수 있습니다.

---

## 1. 사전 준비 (본인 Google 구독 연동)

1. **[Ego Lite](https://lite.ego.app/) 또는 Aside CLI 설치**: 본인 OS(Windows 또는 macOS)에 `ego-browser`(Ego Lite) 또는 `aside`(Aside CLI) 중 하나를 설치합니다. (`bridge.py`가 설치된 백엔드를 자동 감지하며 `FLOW_BRIDGE_BACKEND=ego|aside`로 지정할 수도 있습니다.)
2. **Google Flow 로그인**: 해당 브라우저에서 [https://flow.google.com/](https://flow.google.com/)에 본인 Google 계정(Google AI 구독 등)으로 로그인합니다.
3. **한국어 설정 확인**: Google 계정의 웹 표시 언어를 **한국어**로 설정한 뒤 Flow 홈 화면에 **새 프로젝트** 버튼이 보이는지 확인합니다. (Flow UI 자동화는 한국어 화면을 기준으로 동작합니다.)

---

## 2. 원클릭 설치 및 MCP 등록

### Windows 10 · 11 (PowerShell)
1. 이 폴더(또는 압축 해제한 폴더)에서 PowerShell을 엽니다.
2. 스크립트가 차단된 경우 먼저 차단을 해제합니다.
   ```powershell
   Unblock-File .\setup-windows.ps1
   ```
3. 설치 스크립트를 실행합니다. (설치된 Codex · Claude · Antigravity를 자동 감지해 등록합니다.)
   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\setup-windows.ps1
   ```
   - 특정 클라이언트만 등록하려면 `-Client Codex`, `-Client Claude`, `-Client Antigravity`, `-Client All`을 지정하세요.
   - 이미지 생성 및 `segments` 편집만 쓰고 FFmpeg 설치를 건너뛰려면 `-ImageOnly`를 추가하세요.
   - Ego Lite 로그인 전 먼저 패키지 설치·등록만 하려면 `-SkipFlowCheck`를 사용하세요.

### macOS (zsh / bash)
```bash
chmod +x ./setup-macos.sh
./setup-macos.sh              # 설치된 클라이언트 자동 감지 등록
./setup-macos.sh --client all # Codex, Claude, Antigravity 모두 등록
```

설치 후 사용 중인 AI 클라이언트(Codex / Claude / Antigravity)를 재시작하면 `google-flow` MCP 도구가 연결됩니다.

---

## 3. 제공 MCP 도구 (총 11개)

### 이미지 생성 · `segments` 분리 · 수정 (Nano Banana 3)
| 도구명 | 기능 |
|---|---|
| `flow_image_start` | Google Flow 웹 UI에서 **이미지 모드 + Nano Banana 3**(기본 `16:9`, `2K`)로 이미지 생성 요청. `confirm_credit_spend=true`와 `max_credits` 상한 필수 |
| `flow_image_collect` | 생성 완료된 원본 이미지(PNG/JPG/WebP)를 로컬 `flow/<job_id>/source.<ext>`로 다운로드하고 크기·해시 반환 |
| `flow_image_pull` | 기존 Flow 프로젝트 URL에서 이미지를 로컬로 회수 |
| `flow_image_segment` | 로컬 이미지의 요소들을 자동 분리해 `seg_01.png`, `seg_02.png`…, 인페인팅 배경(`background.png`), 번호 미리보기(`preview.png`), `segments.json` 생성 |
| `flow_image_edit_segment` | `segments.json`을 기준으로 특정 `segment_id`를 **삭제(`delete`)·이동/크기조절(`move`)·교체(`replace`)·색상보정(`recolor`)·텍스트 추가(`add_text`)** 후 새 이미지로 재합성 |

### 영상 클립 생성 · 편집
| 도구명 | 기능 |
|---|---|
| `flow_start` | Google Flow 영상 클립(기본 Omni 1.2 Flash, 9:16, 8초, 720p) 생성 요청 |
| `flow_collect` | 생성 완료된 원본 MP4를 회수하고 FFprobe로 메타데이터 검증 |
| `flow_status` | 로컬 `flow/<job_id>/flow-job.json` 상태 및 프로젝트 URL 조회 |
| `flow_pull` | 기존 Flow 프로젝트 URL에서 영상 클립 회수 |
| `flow_edit` | FFmpeg로 로컬 MP4 구간 자르기 및 음소거 |
| `media_silence_plan` | 로컬 영상의 무음 구간 분석 및 컷 후보 반환 |

---

## 4. `segments` 분리 및 수정 사용 예시

1. **Flow에서 Nano Banana 3 이미지 생성**
   - `flow_image_start(workspace="/작업폴더", job_id="slide-01", prompt="...", model="Nano Banana 3", aspect="16:9", resolution="2K", max_credits=0, confirm_credit_spend=true)`
   - `flow_image_collect(workspace="/작업폴더", job_id="slide-01")` → `source.png` 저장
2. **요소별 `segments` 분리**
   - `flow_image_segment(source="/작업폴더/flow/slide-01/source.png")`
   - `source_segments/preview.png`에서 각 요소의 번호(`seg_01`, `seg_02`, …) 확인
3. **특정 요소만 골라서 수정 및 재합성**
   - `flow_image_edit_segment(manifest_path="/작업폴더/flow/slide-01/source_segments/segments.json", output_path="/작업폴더/flow/slide-01/edited.png", operations=[{"action": "delete", "segment_id": "seg_01"}, {"action": "move", "segment_id": "seg_02", "dx": 40, "dy": -20, "scale": 1.15}, {"action": "add_text", "text": "수정된 제목", "x": 80, "y": 60, "size": 48, "color": "#111827"}])`

---

## 5. 환경 점검 및 테스트

```bash
# 로컬 환경 점검 (Ego Lite + 한국어 Flow 로그인 + 이미지 라이브러리 + FFmpeg)
.venv/bin/python bridge.py doctor --flow        # macOS
.\.venv\Scripts\python.exe bridge.py doctor --flow  # Windows

# 단위/MCP 스모크 테스트
uv run --locked python tests/smoke.py
```
