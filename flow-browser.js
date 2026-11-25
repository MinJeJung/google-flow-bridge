const HOME = "https://flow.google.com/";
const SETTINGS = 'button[aria-label="설정 트리거"]';
const MODEL = 'button[aria-label="모델 제품군 선택"]';
const EDITOR = '[role="textbox"][contenteditable="true"]';
const GENERATE = 'button[aria-label="생성 시작"]';
const TILE = "flow-video-tile";
const CREDIT = 'a[href*="g1_ai_credit_menu"]';
const LENGTH = 'input[type="range"][aria-label="길이"]';
const fs = await import("node:fs/promises");
const path = await import("node:path");
let task;
let stage = "작업 공간 연결";

const result = (value) => console.log("FLOW_BRIDGE " + JSON.stringify(value));
const click = (p, selector, label) => p.click("loc=css:" + selector, { label });
const wait = (p, selector) => p.waitForSelector("loc=css:" + selector, { state: "visible", timeout: 9000 });

async function updateState(fields) {
  const state = JSON.parse(await fs.readFile(job.manifest, "utf8"));
  Object.assign(state, fields);
  const tmp = job.manifest + ".browser.tmp";
  const file = await fs.open(tmp, "w", 0o600);
  try {
    await file.writeFile(JSON.stringify(state, null, 2) + "\n");
    await file.sync();
  } finally {
    await file.close();
  }
  await fs.rename(tmp, job.manifest);
}

function settings(p) {
  return p.evaluate(({ model, credit, length }) => {
    const groups = {};
    for (const list of document.querySelectorAll('[role="radiogroup"]')) {
      const label = list.parentElement?.getAttribute("aria-label");
      if (label) groups[label] = [...list.querySelectorAll('[role="radio"]')].map(button => ({
        text: button.innerText.split("\n").map(s => s.trim()),
        selected: button.getAttribute("aria-checked") === "true",
        disabled: button.disabled || button.getAttribute("aria-disabled") === "true",
      }));
    }
    const slider = document.querySelector(length);
    return {
      model: document.querySelector(model)?.innerText.split("\n")[0].trim(),
      credit: document.querySelector(credit)?.innerText.trim(),
      groups,
      length: slider?.parentElement?.parentElement?.innerText.match(/(\d+)초/)?.[1],
    };
  }, { model: MODEL, credit: CREDIT, length: LENGTH });
}

function checkSettings(snapshot, wanted) {
  for (const [group, value] of Object.entries(wanted)) {
    if (group === "동영상 길이" && snapshot.length + "초" === value) continue;
    const current = snapshot.groups[group]?.filter(option => option.selected) ?? [];
    if (current.length !== 1 || !current[0].text.includes(value)) {
      throw new Error("설정을 확인할 수 없습니다. " + group + " " + value);
    }
  }
  if (snapshot.model !== job.model) throw new Error("선택된 모델이 요청과 다릅니다.");
  const quote = snapshot.credit?.match(/^([\d,]+)\s*크레딧$/);
  if (!quote) throw new Error("Flow 화면에서 예상 크레딧을 확인하지 못했습니다.");
  return Number(quote[1].replaceAll(",", ""));
}

async function duration(p, value) {
  let current = (await settings(p)).length;
  if (current === undefined) {
    await radio(p, "동영상 길이", value + "초");
    return;
  }
  for (let step = 0; step < 15 && Number(current) !== value; step++) {
    await p.press("loc=css:" + LENGTH, Number(current) > value ? "ArrowLeft" : "ArrowRight");
    const next = (await settings(p)).length;
    if (next === current) break;
    current = next;
  }
  if (Number(current) !== value) throw new Error("요청한 동영상 길이를 선택할 수 없습니다.");
}

async function radio(p, group, value) {
  const scope = '[aria-label="' + group + '"] [role="radio"]';
  const options = (await settings(p)).groups[group] ?? [];
  const matches = options.flatMap((option, index) => option.text.includes(value) ? [index] : []);
  if (matches.length !== 1 || options[matches[0]].disabled) {
    throw new Error("현재 모델에서 사용할 수 없는 설정입니다. " + group + " " + value);
  }
  const index = matches[0];
  if (!options[index].selected) {
    await p.click("css=" + scope + " >> nth=" + index, { label: "Flow " + group + " 선택" });
    await p.waitForFunction(({ scope, index, value }) => {
      const button = document.querySelectorAll(scope)[index];
      return button?.getAttribute("aria-checked") === "true" && button.innerText.split("\n").includes(value);
    }, { scope, index, value }, { timeout: 3500 });
  }
}

async function closeSettings(p) {
  await click(p, SETTINGS, "생성 설정 닫기");
  await p.waitForFunction(model => !document.querySelector(model), MODEL, { timeout: 3500 });
}

async function configure(p) {
  await click(p, SETTINGS, "Flow 생성 설정 열기");
  await radio(p, "모드", "동영상");
  await radio(p, "동영상 유형", "프레임");
  if ((await settings(p)).model !== job.model) {
    await click(p, MODEL, "영상 모델 목록 열기");
    await click(p, '[role="menuitem"]:has-text(' + JSON.stringify(job.model) + ')', "지정한 영상 모델 선택");
    await p.waitForFunction(({ selector, model }) => document.querySelector(selector)?.innerText.split("\n")[0].trim() === model,
                            { selector: MODEL, model: job.model }, { timeout: 6500 });
  }
  const wanted = {
    "모드": "동영상",
    "동영상 유형": "프레임",
    "가로세로 비율": job.aspect,
    "동영상 해상도": job.resolution,
    "동영상 길이": job.seconds + "초",
    "출력 수": "x1",
  };
  for (const [group, value] of Object.entries(wanted).slice(2)) {
    if (group === "동영상 길이") await duration(p, job.seconds);
    else await radio(p, group, value);
  }
  const quote = checkSettings(await settings(p), wanted);
  await closeSettings(p);
  return quote;
}

async function assertComposer(p) {
  await wait(p, EDITOR);
  const empty = await p.evaluate(({ editor, tile }) => {
    const agent = document.querySelector("button.agent-mode-chip");
    return !document.querySelector(editor)?.innerText.trim() &&
      agent?.getAttribute("aria-pressed") === "false" && !document.querySelector(tile);
  }, { editor: EDITOR, tile: TILE });
  if (!empty) throw new Error("빈 프로젝트와 비활성 에이전트 모드를 확인할 수 없습니다.");
}

async function fillPrompt(p) {
  await p.focus("loc=css:" + EDITOR);
  await p.keyboard.insertText(job.prompt);
  await p.waitForFunction(({ selector, prompt, submit }) => {
    const text = document.querySelector(selector)?.innerText;
    return text?.replace(/\r\n/g, "\n").trim() === prompt &&
      document.querySelector(submit)?.disabled === false;
  }, { selector: EDITOR, prompt: job.prompt, submit: GENERATE }, { timeout: 5000 });
}

async function uploadFrame(p) {
  await click(p, 'button.empty-chip:text-is("시작")', "시작 프레임 선택 열기");
  const upload = 'button[mattooltip="미디어 업로드"]';
  await wait(p, upload);
  const chooserPromise = p.waitForFileChooser({ timeout: 8000 });
  chooserPromise.catch(() => {});
  await click(p, upload, "시작 이미지 파일 선택");
  const chooser = await chooserPromise;
  const receipt = await chooser.setFiles([job.first_frame]);
  if (receipt.dialog) throw new Error("Flow 이미지 입력에서 사용자 확인이 필요합니다.");
  const filename = path.basename(job.first_frame);
  await p.waitForFunction(name => [...document.querySelectorAll('[role="option"]')].some(
    option => option.innerText.split("\n").includes(name)), filename, { timeout: 16000 });
  await p.click('loc=role:button[name="프롬프트에 추가"]', { label: "시작 프레임으로 업로드 이미지 적용" });
  await p.waitForFunction(() => {
    const button = document.querySelector('button.empty-chip');
    return ![...document.querySelectorAll('button.empty-chip')].some(b => b.innerText.trim() === "시작") &&
      button?.innerText.trim() === "종료" && Boolean(document.querySelector('button[aria-label="이미지 소재"]'));
  }, undefined, { timeout: 16000 });
}

async function createProject(p) {
  await p.goto(HOME, { timeout: 12000 });
  await p.click('loc=role:button[name="새 프로젝트"]', { label: "클립 전용 Flow 프로젝트 생성", timeout: 9000 });
  await p.waitForFunction(() => location.origin === "https://flow.google.com" &&
                          /^\/project\/[a-f0-9-]{36}\/?$/.test(location.pathname),
                          undefined, { timeout: 11000 });
  return (await p.url()).split("?")[0].replace(/\/$/, "");
}

async function getTiles(p) {
  return p.evaluate(tile => [...document.querySelectorAll(tile)].map((node, index) => ({
    index,
    title: node.closest('[role="group"]')?.getAttribute("aria-label") ||
      node.querySelector("button.footer-left")?.getAttribute("aria-label") || "",
    ready: Boolean(node.querySelector('button[aria-label="옵션 더보기"]') &&
      node.querySelector('img[alt*="동영상 썸네일"], video[src]')),
  })), TILE);
}

async function clickItem(p, label) {
  const item = '[role="menuitem"]:has-text(' + JSON.stringify(label) + ')';
  await click(p, item, "Flow " + label + " 선택");
}

function tileButton(asset, label) {
  return "xpath=(//" + TILE + ")[" + (asset.index + 1) + "]//button[@aria-label=" +
    JSON.stringify(label) + "]";
}

async function readPrompt(p, asset) {
  if (await p.evaluate(editor => document.querySelector(editor)?.innerText.trim(), EDITOR)) return;
  try {
    await p.hover("css=" + TILE + " >> nth=" + asset.index, { label: "클립 프롬프트 조작 표시" });
    await p.click(tileButton(asset, "프롬프트 재사용"), { label: "기존 생성 프롬프트 읽기" });
    await p.waitForFunction(editor => Boolean(document.querySelector(editor)?.innerText.trim()),
                            EDITOR, { timeout: 5000 });
    const prompt = await p.evaluate(editor => document.querySelector(editor)?.innerText.trim(), EDITOR);
    if (prompt) await updateState({ prompt });
  } finally {
    await p.reload();
  }
}

async function download(p, asset) {
  const selector = "css=" + TILE + " >> nth=" + asset.index;
  await p.hover(selector, { label: "영상 카드 메뉴 표시" });
  await p.click(tileButton(asset, "옵션 더보기"), { label: "영상 원본 메뉴 열기" });
  await clickItem(p, "다운로드");
  const snapshot = await p.snapshot();
  const options = [...snapshot.matchAll(/menuitem \[ref=(\d+)\][^\n]*\n\s+text "(360p|720p|1080p|4K)"\n\s+text "원본 크기"/g)];
  if (options.length !== 1 || (job.resolution && job.resolution !== options[0][2])) {
    throw new Error("영상의 원본 다운로드 옵션을 하나로 확인하지 못했습니다.");
  }
  const pending = p.waitForEvent("download", { timeout: 20000 });
  pending.catch(() => {});
  await p.click("@" + options[0][1], { label: "영상 원본 크기로 다운로드" });
  const file = await pending;
  const target = job.manifest.replace(/flow-job\.json$/, "source.mp4");
  const temporary = target + ".download.mp4";
  try {
    await file.saveAs(temporary);
    const handle = await fs.open(temporary, "r");
    try {
      const header = Buffer.alloc(12);
      await handle.read(header, 0, 12, 0);
      if (header.toString("ascii", 4, 8) !== "ftyp") throw new Error("다운로드가 MP4가 아닙니다.");
    } finally {
      await handle.close();
    }
    await fs.link(temporary, target);
    const info = { title: asset.title, original_name: file.suggestedFilename() };
    await updateState({ status: "downloaded", download: info });
  } finally {
    await fs.unlink(temporary).catch(() => {});
  }
}

try {
  task = await taskSpace(job.space_id ?? job.space_name);
  const p = task.page("p1");

  if (job.action === "doctor") {
    stage = "Flow 시작 화면 확인";
    try {
      await p.goto(HOME, { timeout: 15000 });
      await p.waitForSelector('loc=role:button[name="새 프로젝트"]', { state: "visible", timeout: 10000 });
      if (new URL(await p.url()).origin !== new URL(HOME).origin) throw new Error("Flow 주소를 확인하세요.");
    } catch {
      throw new Error("Ego Lite에서 Flow에 직접 로그인하고 한국어 화면에 ‘새 프로젝트’가 표시되는지 확인하세요.");
    } finally {
      await task.finish({ keep: [] });
    }
    result({ flow_ui: "ready" });
  } else if (job.action === "start" || job.action === "preflight") {
    stage = "클립 작업 열기";
    if (job.action === "start") {
      const url = await createProject(p);
      await updateState({ project_url: url, space_id: task.spaceId });
    } else {
      await p.goto(job.project_url, { timeout: 12000 });
    }

    stage = "생성 설정 확인";
    await assertComposer(p);
    const quote = await configure(p);
    if (job.action === "start" && quote > job.max_credits) {
      await updateState({ status: "budget_exceeded", quoted_credits: quote });
      throw new Error("예상 크레딧 " + quote + "이 상한 " + job.max_credits + "을 초과했습니다.");
    }

    if (job.first_frame) {
      stage = "시작 프레임 입력";
      await uploadFrame(p);
    }

    stage = "프롬프트 입력 검증";
    await fillPrompt(p);
    await click(p, SETTINGS, "제출 전 크레딧 재확인");
    const finalQuote = checkSettings(await settings(p), {
      "모드": "동영상", "동영상 유형": "프레임", "가로세로 비율": job.aspect,
      "동영상 해상도": job.resolution, "동영상 길이": job.seconds + "초", "출력 수": "x1",
    });
    await closeSettings(p);

    if (job.action === "preflight") {
      await p.reload();
      await task.finish({ keep: [] });
      result({ status: "ready", quoted_credits: finalQuote, model: job.model, aspect: job.aspect,
               seconds: job.seconds, resolution: job.resolution });
    } else if (finalQuote > job.max_credits) {
      await updateState({ status: "budget_exceeded", quoted_credits: finalQuote });
      throw new Error("제출 직전 예상 크레딧이 상한을 넘었습니다.");
    } else {
      stage = "생성 요청 전송";
      await updateState({ status: "submitting", quoted_credits: finalQuote });
      await click(p, GENERATE, "요청한 영상 한 개 생성");
      const visible = await p.waitForFunction(tile => Boolean(document.querySelector(tile)), TILE,
                                             { timeout: 4500 }).then(() => true, () => false);
      if (visible) await updateState({ status: "submitted" });
      result({ status: visible ? "submitted" : "submitting" });
    }
  } else if (job.action === "collect" || job.action === "pull") {
    stage = "기존 영상 찾기";
    if (!(await p.url()).startsWith(job.project_url)) {
      await p.goto(job.project_url, { timeout: 12000 });
    }
    await wait(p, SETTINGS);
    if (job.action === "collect") {
      await p.waitForFunction(tile => Boolean(document.querySelector(tile)), TILE,
                              { timeout: 4500 }).catch(() => {});
    }
    const tiles = await getTiles(p);
    const selected = job.title ? tiles.filter(t => t.title === job.title) : tiles;
    if (selected.length > 1) throw new Error("일치하는 영상이 여러 개입니다. 정확한 영상 제목이 필요합니다.");
    if (selected.length === 0 || !selected[0].ready) {
      if (job.action === "pull") throw new Error("해당 프로젝트에서 다운로드할 영상을 찾지 못했습니다.");
      result({ status: "pending", note: "아직 다운로드 가능한 영상이 표시되지 않습니다. 같은 작업을 다시 회수하세요." });
    } else {
      stage = "기존 영상 원본 다운로드";
      await download(p, selected[0]);
      if (job.action === "pull") {
        await readPrompt(p, selected[0]).catch(() => {});
      }
      await task.finish({ keep: [] });
      result({ status: "downloaded" });
    }
  } else {
    throw new Error("지원하지 않는 Flow 요청입니다.");
  }
} catch (error) {
  const detail = String(error.message || "").split("\n")[0].slice(0, 240);
  result({ error: stage + " 실패. " + detail });
}
