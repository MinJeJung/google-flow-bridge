const HOME = "https://flow.google.com/";
const SETTINGS = 'button[aria-label="설정 트리거"]';
const MODEL = 'button[aria-label="모델 제품군 선택"]';
const EDITOR = '[role="textbox"][contenteditable="true"]';
const GENERATE = 'button[aria-label="생성 시작"]';
const TILE = "flow-video-tile";
const IMAGE_TILE = "flow-image-tile";
const ASPECT_BTN = 'button[aria-label^="가로세로 비율"]';
const ADD_ASSET = 'button[aria-label="프롬프트 상자에 소재 추가"]';
const CREDIT = 'a[href*="g1_ai_credit_menu"]';
const LENGTH = 'input[type="range"][aria-label="길이"]';

let stage = "Aside 브라우저 연결";
let p = null;

const result = (value) => console.log("FLOW_BRIDGE " + JSON.stringify(value));
const cleanModel = (s) => String(s || "").replace(/^[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\s]+/u, "").trim();
const clickCss = (selector) => p.locator(selector).first().click({ timeout: 9000 });
const waitCss = (selector, timeout = 9000) => p.waitForSelector(selector, { state: "visible", timeout });

function settings() {
  return p.evaluate(({ model, credit, length }) => {
    const groups = {};
    for (const list of document.querySelectorAll('[role="radiogroup"]')) {
      const label = list.parentElement?.getAttribute("aria-label") || list.getAttribute("aria-label");
      if (label) {
        groups[label] = [...list.querySelectorAll('[role="radio"]')].map(b => ({
          text: b.innerText.split("\n").map(s => s.trim()),
          selected: b.getAttribute("aria-checked") === "true",
          disabled: b.disabled || b.getAttribute("aria-disabled") === "true",
        }));
      }
    }
    const slider = document.querySelector(length);
    const aspectBtn = document.querySelector('button[aria-label^="가로세로 비율"]');
    return {
      model: document.querySelector(model)?.innerText.split("\n")[0].trim(),
      aspectLabel: aspectBtn?.getAttribute("aria-label") || aspectBtn?.innerText.split("\n")[0].trim() || "",
      credit: document.querySelector(credit)?.innerText.trim(),
      groups,
      length: slider?.parentElement?.parentElement?.innerText.match(/(\d+)초/)?.[1],
    };
  }, { model: MODEL, credit: CREDIT, length: LENGTH });
}

async function radio(group, value) {
  const scope = '[aria-label="' + group + '"] [role="radio"]';
  const options = (await settings()).groups[group] ?? [];
  const matches = options.flatMap((opt, idx) => opt.text.includes(value) ? [idx] : []);
  if (matches.length !== 1 || options[matches[0]].disabled) {
    throw new Error("현재 모델에서 사용할 수 없는 설정입니다. " + group + " " + value);
  }
  const index = matches[0];
  if (!options[index].selected) {
    await p.locator(scope).nth(index).click({ timeout: 5000 });
    await p.waitForFunction(({ scope, index, value }) => {
      const btn = document.querySelectorAll(scope)[index];
      return btn?.getAttribute("aria-checked") === "true" && btn.innerText.split("\n").includes(value);
    }, { scope, index, value }, { timeout: 3500 });
  }
}

async function selectModel(wanted) {
  const targetNorm = cleanModel(wanted);
  if (cleanModel((await settings()).model) === targetNorm) return;
  await clickCss(MODEL);
  await p.waitForFunction(() => document.querySelectorAll('[role="menuitem"]').length > 0, undefined, { timeout: 5000 });
  const idx = await p.evaluate((norm) => {
    const clean = (s) => String(s || "").replace(/^[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\s]+/u, "").trim();
    return [...document.querySelectorAll('[role="menuitem"]')].findIndex(m => {
      const first = clean(m.innerText.split("\n")[0]);
      return first === norm || clean(m.innerText).includes(norm);
    });
  }, targetNorm);
  if (idx < 0) throw new Error("요청한 Flow 모델을 찾을 수 없습니다: " + wanted);
  await p.locator('[role="menuitem"]').nth(idx).click({ timeout: 5000 });
  await p.waitForFunction(({ selector, norm }) => {
    const clean = (s) => String(s || "").replace(/^[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\s]+/u, "").trim();
    return clean(document.querySelector(selector)?.innerText.split("\n")[0].trim()) === norm;
  }, { selector: MODEL, norm: targetNorm }, { timeout: 6500 });
}

async function selectAspect(aspect) {
  const snap = await settings();
  if (snap.groups["가로세로 비율"]) {
    await radio("가로세로 비율", aspect);
    return;
  }
  if (snap.aspectLabel.includes(aspect)) return;
  await clickCss(ASPECT_BTN);
  await p.waitForFunction(() => document.querySelectorAll('[role="menuitemradio"]').length > 0, undefined, { timeout: 5000 });
  const idx = await p.evaluate((target) => {
    return [...document.querySelectorAll('[role="menuitemradio"]')].findIndex(m => {
      const firstLine = m.innerText.split("\n")[0].trim();
      return firstLine === target || m.innerText.includes(target);
    });
  }, aspect);
  if (idx < 0) throw new Error("요청한 가로세로 비율을 찾을 수 없습니다: " + aspect);
  await p.locator('[role="menuitemradio"]').nth(idx).click({ timeout: 5000 });
  await p.waitForFunction(({ sel, target }) => {
    const btn = document.querySelector(sel);
    return (btn?.getAttribute("aria-label") || btn?.innerText || "").includes(target);
  }, { sel: ASPECT_BTN, target: aspect }, { timeout: 4500 });
}

async function duration(value) {
  let current = (await settings()).length;
  if (current === undefined) {
    await radio("동영상 길이", value + "초");
    return;
  }
  for (let step = 0; step < 15 && Number(current) !== value; step++) {
    await p.locator(LENGTH).press(Number(current) > value ? "ArrowLeft" : "ArrowRight");
    const next = (await settings()).length;
    if (next === current) break;
    current = next;
  }
  if (Number(current) !== value) throw new Error("요청한 동영상 길이를 선택할 수 없습니다.");
}

async function closeSettings() {
  await clickCss(SETTINGS);
  await p.waitForFunction(
    model => !document.querySelector(model) && !document.querySelector('.cdk-overlay-backdrop'),
    MODEL,
    { timeout: 4500 }
  );
}

function parseCredit(snap) {
  const quote = snap.credit?.match(/^([\d,]+)\s*크레딧$/);
  if (!quote) throw new Error("Flow 화면에서 예상 크레딧을 확인하지 못했습니다.");
  return Number(quote[1].replaceAll(",", ""));
}

function checkSettings(snap, wanted, isImage = false) {
  for (const [group, value] of Object.entries(wanted)) {
    if (!isImage && group === "동영상 길이" && snap.length + "초" === value) continue;
    if (isImage && !snap.groups[group]) continue;
    const current = snap.groups[group]?.filter(opt => opt.selected) ?? [];
    if (current.length !== 1 || !current[0].text.includes(value)) {
      throw new Error("설정을 확인할 수 없습니다. " + group + " " + value);
    }
  }
  if (isImage && !snap.groups["가로세로 비율"] && !snap.aspectLabel.includes(job.aspect)) {
    throw new Error("가로세로 비율을 확인할 수 없습니다. " + job.aspect);
  }
  if (cleanModel(snap.model) !== cleanModel(job.model)) {
    throw new Error("선택된 모델이 요청과 다릅니다.");
  }
  return parseCredit(snap);
}

async function configureVideo() {
  await clickCss(SETTINGS);
  await waitCss(MODEL);
  await radio("모드", "동영상");
  await radio("동영상 유형", "프레임");
  await selectModel(job.model);
  const wanted = {
    "모드": "동영상", "동영상 유형": "프레임",
    "가로세로 비율": job.aspect, "동영상 해상도": job.resolution,
    "동영상 길이": job.seconds + "초", "출력 수": "x1",
  };
  for (const [group, value] of Object.entries(wanted).slice(2)) {
    if (group === "동영상 길이") await duration(job.seconds);
    else await radio(group, value);
  }
  const quote = checkSettings(await settings(), wanted, false);
  await closeSettings();
  return quote;
}

async function configureImage() {
  await clickCss(SETTINGS);
  await waitCss(MODEL);
  await radio("모드", "이미지");
  await selectModel(job.model);
  await selectAspect(job.aspect);
  const snap = await settings();
  if (snap.groups["이미지 해상도"]) await radio("이미지 해상도", job.resolution);
  if (job.thinking && snap.groups["사고 수준"]) await radio("사고 수준", job.thinking);
  const countVal = "x" + (job.count || 1);
  if (snap.groups["출력 수"]) await radio("출력 수", countVal);
  const wanted = { "모드": "이미지", "이미지 해상도": job.resolution, "출력 수": countVal };
  if (job.thinking) wanted["사고 수준"] = job.thinking;
  const quote = checkSettings(await settings(), wanted, true);
  await closeSettings();
  return quote;
}

async function assertComposer() {
  await waitCss(EDITOR);
  const empty = await p.evaluate(({ editor, tile, imageTile }) => {
    const agent = document.querySelector('button.agent-mode-chip, button[aria-label="Flow 에이전트"]');
    return !document.querySelector(editor)?.innerText.trim() &&
      agent?.getAttribute("aria-pressed") === "false" &&
      !document.querySelector(tile) && !document.querySelector(imageTile);
  }, { editor: EDITOR, tile: TILE, imageTile: IMAGE_TILE });
  if (!empty) throw new Error("빈 프로젝트와 비활성 에이전트 모드를 확인할 수 없습니다.");
}

async function uploadMedia(triggerSelector, filePath, isFirstFrame) {
  await clickCss(triggerSelector);
  const upload = 'button[mattooltip="미디어 업로드"]';
  await waitCss(upload);
  const chooserPromise = p.waitForEvent("filechooser", { timeout: 8000 });
  chooserPromise.catch(() => {});
  await clickCss(upload);
  const chooser = await chooserPromise;
  await chooser.setFiles([filePath]);
  const parts = String(filePath).split(/[\\/]/);
  const filename = parts[parts.length - 1];
  await p.waitForFunction(name => [...document.querySelectorAll('[role="option"]')].some(
    option => option.innerText.split("\n").includes(name)), filename, { timeout: 16000 });
  const addBtn = p.getByRole("button", { name: "프롬프트에 추가" });
  if (await addBtn.count()) {
    await addBtn.first().click({ timeout: 5000 });
  }
  if (isFirstFrame) {
    await p.waitForFunction(() => {
      const button = document.querySelector('button.empty-chip');
      return ![...document.querySelectorAll('button.empty-chip')].some(b => b.innerText.trim() === "시작") &&
        button?.innerText.trim() === "종료" && Boolean(document.querySelector('button[aria-label="이미지 소재"]'));
    }, undefined, { timeout: 16000 });
  } else {
    await p.waitForFunction(() => Boolean(document.querySelector('button[aria-label="이미지 소재"], img[alt*="소재"]')),
      undefined, { timeout: 12000 }).catch(() => {});
  }
}

async function fillPrompt() {
  const ed = p.locator(EDITOR).first();
  await ed.click({ timeout: 5000 });
  const lines = String(job.prompt).split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    if (lines[i]) await ed.pressSequentially(lines[i], { delay: 1 });
    if (i < lines.length - 1) await p.keyboard.press("Shift+Enter");
  }
  await p.waitForFunction(({ selector, prompt, submit }) => {
    const text = document.querySelector(selector)?.innerText;
    return text?.replace(/\r\n/g, "\n").trim() === prompt &&
      document.querySelector(submit)?.disabled === false;
  }, { selector: EDITOR, prompt: job.prompt, submit: GENERATE }, { timeout: 5000 });
}

async function hoverTile(tileSel, index) {
  const box = await p.evaluate(({ sel, idx }) => {
    const node = document.querySelectorAll(sel)[idx];
    const target = node?.querySelector(".container") || node;
    if (!target) return null;
    const r = target.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  }, { sel: tileSel, idx: index });
  if (box && box.x > 0 && box.y > 0) {
    await p.mouse.move(box.x, box.y);
    await p.waitForTimeout(250);
  }
}

async function saveDownload(file, stem) {
  const altPath = typeof file.path === "function" ? await file.path().catch(() => null) : null;
  if (job.download_dir) {
    const base = String(job.download_dir).replace(/[\\/]+$/, "");
    const sep = base.includes("\\") ? "\\" : "/";
    const direct = base + sep + stem + ".bin";
    try {
      await file.saveAs(direct);
      return { temp_path: direct, alt_path: altPath };
    } catch {}
  }
  try {
    const target = await fs.resolvePath(stem + ".bin");
    await file.saveAs(target);
    return { temp_path: target, alt_path: altPath };
  } catch (err) {
    if (altPath) return { temp_path: altPath, alt_path: null };
    throw err;
  }
}

async function openTileMenu(tileSel, index) {
  for (let attempt = 0; attempt < 2; attempt++) {
    await hoverTile(tileSel, index);
    const btn = p.locator(tileSel).nth(index).locator('button[aria-label="옵션 더보기"]').first();
    await btn.click({ timeout: 5000, force: attempt > 0 }).catch(() => {});
    const opened = await p.waitForFunction(
      () => [...document.querySelectorAll('[role="menuitem"]')].some(m => m.innerText.includes("다운로드")),
      undefined,
      { timeout: 3500 }
    ).then(() => true, () => false);
    if (opened) return;
  }
  throw new Error("타일의 옵션 더보기 메뉴를 열지 못했습니다.");
}

async function createProject() {
  await p.getByRole("button", { name: "새 프로젝트" }).first().click({ timeout: 10000 });
  await p.waitForFunction(() => location.origin === "https://flow.google.com" &&
    /^\/project\/[a-f0-9-]{36}\/?$/.test(location.pathname), undefined, { timeout: 12000 });
  return p.url().split("?")[0].replace(/\/$/, "");
}

try {
  const entryUrl = job.project_url || HOME;
  p = await openTab(entryUrl);

  if (job.action === "doctor") {
    stage = "Flow 시작 화면 확인";
    await p.getByRole("button", { name: "새 프로젝트" }).first().waitFor({ state: "visible", timeout: 12000 });
    if (new URL(p.url()).origin !== new URL(HOME).origin) throw new Error("Flow 주소를 확인하세요.");
    result({ flow_ui: "ready", backend: "aside" });
  } else if (job.action === "start" || job.action === "preflight" || job.action === "image_start" || job.action === "image_preflight") {
    const isImage = job.action.startsWith("image_");
    stage = isImage ? "이미지 작업 열기" : "클립 작업 열기";
    let projectUrl = job.project_url;
    if (job.action === "start" || job.action === "image_start") {
      await p.getByRole("button", { name: "새 프로젝트" }).first().waitFor({ state: "visible", timeout: 12000 });
      projectUrl = await createProject();
    } else {
      await waitCss(SETTINGS);
    }

    stage = isImage ? "이미지 생성 설정 확인" : "생성 설정 확인";
    await assertComposer();
    const quote = isImage ? await configureImage() : await configureVideo();
    if (!job.action.endsWith("preflight") && quote > job.max_credits) {
      result({ status: "budget_exceeded", project_url: projectUrl, quoted_credits: quote,
               error_detail: "예상 크레딧 " + quote + "이 상한 " + job.max_credits + "을 초과했습니다." });
      throw new Error("예상 크레딧 " + quote + "이 상한 " + job.max_credits + "을 초과했습니다.");
    }

    if (!isImage && job.first_frame) {
      stage = "시작 프레임 입력";
      await uploadMedia('button.empty-chip:text-is("시작")', job.first_frame, true);
    } else if (isImage && job.reference_image) {
      stage = "참조 이미지 입력";
      await uploadMedia(ADD_ASSET, job.reference_image, false);
    }

    stage = "프롬프트 입력 검증";
    await fillPrompt();
    await clickCss(SETTINGS);
    await waitCss(MODEL);
    const wanted = isImage
      ? Object.assign({ "모드": "이미지", "이미지 해상도": job.resolution, "출력 수": "x" + (job.count || 1) },
                      job.thinking ? { "사고 수준": job.thinking } : {})
      : { "모드": "동영상", "동영상 유형": "프레임", "가로세로 비율": job.aspect,
          "동영상 해상도": job.resolution, "동영상 길이": job.seconds + "초", "출력 수": "x1" };
    const finalQuote = checkSettings(await settings(), wanted, isImage);
    await closeSettings();

    if (job.action.endsWith("preflight")) {
      await p.reload();
      result({ status: "ready", quoted_credits: finalQuote, model: job.model, aspect: job.aspect,
               resolution: job.resolution, seconds: job.seconds, thinking: job.thinking || null, count: job.count || 1 });
    } else if (finalQuote > job.max_credits) {
      throw new Error("제출 직전 예상 크레딧이 상한을 넘었습니다.");
    } else {
      stage = "생성 요청 전송";
      const ed = p.locator(EDITOR).first();
      await ed.click({ timeout: 5000 });
      await ed.press("Enter");
      const targetTile = isImage ? IMAGE_TILE : TILE;
      let visible = await p.waitForFunction(
        ({ tile, pending }) => Boolean(document.querySelector(tile) || document.querySelector(pending)),
        { tile: targetTile, pending: "flow-pending-tile" },
        { timeout: 2500 }
      ).then(() => true, () => false);
      if (!visible) {
        const stillHasText = await p.evaluate(sel => Boolean(document.querySelector(sel)?.innerText.trim()), EDITOR);
        if (stillHasText) {
          await clickCss(GENERATE).catch(() => {});
        }
        visible = await p.waitForFunction(
          ({ tile, pending }) => Boolean(document.querySelector(tile) || document.querySelector(pending)),
          { tile: targetTile, pending: "flow-pending-tile" },
          { timeout: 10000 }
        ).then(() => true, () => false);
      }
      if (visible) await p.waitForTimeout(1500);
      result({ status: visible ? "submitted" : "submitting", project_url: projectUrl, quoted_credits: finalQuote });
    }
  } else if (job.action === "image_collect" || job.action === "image_pull") {
    stage = "기존 이미지 찾기";
    await waitCss(SETTINGS);
    if (job.action === "image_collect") {
      await p.waitForFunction(tile => [...document.querySelectorAll(tile)].some(node => {
        const img = node.querySelector('img[alt*="사용자 이미지"], img[src*="/asb/"], img');
        return Boolean(node.querySelector('button[aria-label="옵션 더보기"]') && img && img.complete && img.naturalWidth > 0);
      }), IMAGE_TILE, { timeout: 9000 }).catch(() => {});
    }
    const tiles = await p.evaluate(tile => [...document.querySelectorAll(tile)].map((node, index) => {
      const img = node.querySelector('img[alt*="사용자 이미지"], img[src*="/asb/"], img');
      return {
        index,
        title: node.closest('[role="group"]')?.getAttribute("aria-label") ||
          node.querySelector("button.footer-left")?.getAttribute("aria-label") || "",
        ready: Boolean(node.querySelector('button[aria-label="옵션 더보기"]') && img && img.complete && img.naturalWidth > 0),
      };
    }), IMAGE_TILE);
    const selected = job.title ? tiles.filter(t => t.title === job.title) : tiles;
    const expectedCount = job.count || 1;
    if (job.action === "image_pull" && selected.length > 1 && !job.title) {
      throw new Error("일치하는 이미지가 여러 개입니다. 정확한 이미지 제목이 필요합니다.");
    }
    if (selected.length === 0 || selected.some(t => !t.ready) || (job.action === "image_collect" && selected.length < expectedCount)) {
      if (job.action === "image_pull") throw new Error("해당 프로젝트에서 다운로드할 이미지를 찾지 못했습니다.");
      result({ status: "pending", note: "아직 다운로드 가능한 이미지가 준비되지 않았습니다. 같은 작업을 다시 회수하세요." });
    } else {
      stage = "이미지 원본 다운로드";
      const downloads = [];
      for (let i = 0; i < selected.length; i++) {
        const asset = selected[i];
        await openTileMenu(IMAGE_TILE, asset.index);
        await p.locator('[role="menuitem"]').filter({ hasText: "다운로드" }).first().click({ timeout: 5000 });
        await p.waitForFunction(
          () => [...document.querySelectorAll('[role="menuitem"]')].some(m => /^(1K|2K|4K)\b/.test(m.innerText.trim())),
          undefined, { timeout: 6000 }
        );
        const resTag = job.resolution || "2K";
        const menuIdx = await p.evaluate((preferred) => {
          const items = [...document.querySelectorAll('[role="menuitem"]')];
          const cand = items.map((el, idx) => ({ idx, txt: el.innerText.replace(/\s+/g, " ").trim() }))
            .filter(x => /^(1K|2K|4K)\b/.test(x.txt));
          return (cand.find(x => x.txt.startsWith(preferred) && x.txt.includes("원본 크기"))
            || cand.find(x => x.txt.startsWith(preferred))
            || cand.find(x => x.txt.includes("원본 크기"))
            || cand[0] || { idx: -1 }).idx;
        }, resTag);
        if (menuIdx < 0) throw new Error("이미지의 다운로드 해상도 옵션을 확인하지 못했습니다.");
        const pending = p.waitForEvent("download", { timeout: 35000 });
        pending.catch(() => {});
        await p.locator('[role="menuitem"]').nth(menuIdx).click({ timeout: 5000 });
        const file = await pending;
        const saved = await saveDownload(file, "flow_img_" + i + "_" + Date.now());
        downloads.push({ title: asset.title, original_name: file.suggestedFilename(), ...saved });
      }
      result({ status: "downloaded", downloads });
    }
  } else if (job.action === "collect" || job.action === "pull") {
    stage = "기존 영상 찾기";
    await waitCss(SETTINGS);
    if (job.action === "collect") {
      await p.waitForFunction(tile => [...document.querySelectorAll(tile)].some(node =>
        Boolean(node.querySelector('button[aria-label="옵션 더보기"]') &&
          node.querySelector('img[alt*="동영상 썸네일"], video[src]'))
      ), TILE, { timeout: 9000 }).catch(() => {});
    }
    const tiles = await p.evaluate(tile => [...document.querySelectorAll(tile)].map((node, index) => ({
      index,
      title: node.closest('[role="group"]')?.getAttribute("aria-label") ||
        node.querySelector("button.footer-left")?.getAttribute("aria-label") || "",
      ready: Boolean(node.querySelector('button[aria-label="옵션 더보기"]') &&
        node.querySelector('img[alt*="동영상 썸네일"], video[src]')),
    })), TILE);
    const selected = job.title ? tiles.filter(t => t.title === job.title) : tiles;
    if (selected.length > 1) throw new Error("일치하는 영상이 여러 개입니다. 정확한 영상 제목이 필요합니다.");
    if (selected.length === 0 || !selected[0].ready) {
      if (job.action === "pull") throw new Error("해당 프로젝트에서 다운로드할 영상을 찾지 못했습니다.");
      result({ status: "pending", note: "아직 다운로드 가능한 영상이 표시되지 않습니다. 같은 작업을 다시 회수하세요." });
    } else {
      stage = "기존 영상 원본 다운로드";
      const asset = selected[0];
      await openTileMenu(TILE, asset.index);
      await p.locator('[role="menuitem"]').filter({ hasText: "다운로드" }).first().click({ timeout: 5000 });
      await p.waitForFunction(
        () => [...document.querySelectorAll('[role="menuitem"]')].some(m => m.innerText.includes("원본 크기")),
        undefined, { timeout: 6000 }
      );
      const menuIdx = await p.evaluate((preferred) => {
        const items = [...document.querySelectorAll('[role="menuitem"]')];
        const cand = items.map((el, idx) => ({ idx, txt: el.innerText.replace(/\s+/g, " ").trim() }))
          .filter(x => /^(360p|720p|1080p|4K)\b/.test(x.txt) && x.txt.includes("원본 크기"));
        if (preferred) return (cand.find(x => x.txt.startsWith(preferred)) || { idx: -1 }).idx;
        return cand.length === 1 ? cand[0].idx : -1;
      }, job.resolution || "");
      if (menuIdx < 0) throw new Error("영상의 원본 다운로드 옵션을 하나로 확인하지 못했습니다.");
      const pending = p.waitForEvent("download", { timeout: 35000 });
      pending.catch(() => {});
      await p.locator('[role="menuitem"]').nth(menuIdx).click({ timeout: 5000 });
      const file = await pending;
      const saved = await saveDownload(file, "flow_vid_" + Date.now());
      result({ status: "downloaded", downloads: [{ title: asset.title, original_name: file.suggestedFilename(), ...saved }] });
    }
  } else {
    throw new Error("지원하지 않는 Flow 요청입니다.");
  }
} catch (error) {
  const detail = String(error?.message || "").split("\n")[0].slice(0, 240);
  result({ error: stage + " 실패. " + detail });
} finally {
  if (p) await p.close().catch(() => {});
}
