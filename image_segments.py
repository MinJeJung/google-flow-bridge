import json
import os
from collections import deque
from pathlib import Path
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SUPPORTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}

PALETTE = [
    (37, 99, 235),    # blue
    (217, 119, 6),    # amber
    (5, 150, 105),    # emerald
    (220, 38, 38),    # red
    (124, 58, 237),   # violet
    (8, 145, 178),    # cyan
    (219, 39, 119),   # pink
    (79, 70, 229),    # indigo
]


class SegmentError(Exception):
    pass


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temp.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _save_image_atomic(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_IMAGE_SUFFIXES:
        raise SegmentError("지원되는 이미지 확장자는 .png, .jpg, .jpeg, .webp 입니다.")
    temp = path.with_name(f".{path.stem}.{uuid4().hex}{suffix}")
    try:
        if suffix in {".jpg", ".jpeg"}:
            img.convert("RGB").save(temp, format="JPEG", quality=95)
        elif suffix == ".webp":
            img.save(temp, format="WEBP", quality=95)
        else:
            img.convert("RGBA").save(temp, format="PNG")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _find_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        str(Path.home() / "Library/Fonts/Pretendard-Bold.otf"),
        "/Library/Fonts/Pretendard-Bold.otf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/malgun.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _parse_hex_color(value: str) -> tuple[int, int, int]:
    cleaned = value.strip().lstrip("#")
    if len(cleaned) != 6:
        raise SegmentError(f"올바른 16진수 색상을 입력하세요: {value}")
    try:
        return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)
    except ValueError as err:
        raise SegmentError(f"올바른 16진수 색상을 입력하세요: {value}") from err


def _remove_outer_white_bg(img: Image.Image, threshold: int = 238) -> Image.Image:
    rgba = img.convert("RGBA")
    arr = np.array(rgba)
    h, w, _ = arr.shape
    if h == 0 or w == 0:
        return rgba
    rgb = arr[:, :, :3].astype(np.int32)
    is_light = np.min(rgb, axis=2) >= threshold

    visited = np.zeros((h, w), dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for sy, sx in ((0, 0), (0, w - 1), (h - 1, 0), (h - 1, w - 1)):
        if is_light[sy, sx]:
            visited[sy, sx] = True
            q.append((sy, sx))

    while q:
        y, x = q.popleft()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and is_light[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    arr[visited, 3] = 0
    return Image.fromarray(arr)


def _detect_foreground_mask(rgb: np.ndarray, mode: str) -> tuple[np.ndarray, bool]:
    """Return binary uint8 mask (0 or 255) and whether background is uniform."""
    h, w, _ = rgb.shape
    border = max(4, min(12, min(h, w) // 20))
    edges = np.concatenate([
        rgb[:border, :, :].reshape(-1, 3),
        rgb[-border:, :, :].reshape(-1, 3),
        rgb[:, :border, :].reshape(-1, 3),
        rgb[:, -border:, :].reshape(-1, 3),
    ], axis=0)
    bg_std = float(np.mean(np.std(edges.astype(np.float32), axis=0)))
    is_uniform = bg_std <= 24.0

    if mode == "uniform" or (mode == "auto" and is_uniform):
        lab_img = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
        bg_rgb = np.median(edges, axis=0).astype(np.uint8).reshape(1, 1, 3)
        bg_lab = cv2.cvtColor(bg_rgb, cv2.COLOR_RGB2LAB).astype(np.float32).reshape(1, 1, 3)
        delta_e = np.linalg.norm(lab_img - bg_lab, axis=2)
        mask = (delta_e > 14.0).astype(np.uint8) * 255
        kernel_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        kernel_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel_close)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel_open)
        return mask, True

    # Photo / complex background: combine edge-density clustering and GrabCut
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges_map = cv2.Canny(blurred, 50, 150)
    k_dilate = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    edge_regions = cv2.dilate(edges_map, k_dilate, iterations=2)
    edge_regions = cv2.morphologyEx(edge_regions, cv2.MORPH_CLOSE, k_dilate)

    gc_mask = np.zeros((h, w), np.uint8)
    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    margin_x = max(4, int(w * 0.04))
    margin_y = max(4, int(h * 0.04))
    rect = (margin_x, margin_y, max(8, w - 2 * margin_x), max(8, h - 2 * margin_y))
    try:
        cv2.grabCut(bgr, gc_mask, rect, bgd_model, fgd_model, 3, cv2.GC_INIT_WITH_RECT)
        grab_fg = np.where((gc_mask == 2) | (gc_mask == 0), 0, 255).astype("uint8")
    except cv2.error:
        grab_fg = np.zeros((h, w), dtype=np.uint8)

    fg_ratio = float(np.count_nonzero(grab_fg)) / float(h * w)
    if 0.02 <= fg_ratio <= 0.88:
        combined = cv2.bitwise_or(grab_fg, edge_regions)
        return combined, False
    return edge_regions, False


def _merge_boxes(boxes: list[list[int]], merge_distance: int) -> list[list[int]]:
    if not boxes:
        return []
    merged = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        next_boxes: list[list[int]] = []
        used = [False] * len(merged)
        for i in range(len(merged)):
            if used[i]:
                continue
            ax, ay, aw, ah = merged[i]
            ax2, ay2 = ax + aw, ay + ah
            for j in range(i + 1, len(merged)):
                if used[j]:
                    continue
                bx, by, bw, bh = merged[j]
                bx2, by2 = bx + bw, by + bh
                gap_x = max(0, max(ax, bx) - min(ax2, bx2))
                gap_y = max(0, max(ay, by) - min(ay2, by2))
                if gap_x <= merge_distance and gap_y <= merge_distance:
                    nx = min(ax, bx)
                    ny = min(ay, by)
                    nx2 = max(ax2, bx2)
                    ny2 = max(ay2, by2)
                    ax, ay, ax2, ay2 = nx, ny, nx2, ny2
                    used[j] = True
                    changed = True
            next_boxes.append([ax, ay, ax2 - ax, ay2 - ay])
        merged = next_boxes
    return merged


def _build_grid_boxes(w: int, h: int, rows: int = 2, cols: int = 2) -> list[list[int]]:
    boxes = []
    cw = w // cols
    ch = h // rows
    for r in range(rows):
        for c in range(cols):
            x = c * cw
            y = r * ch
            bw = (w - x) if c == cols - 1 else cw
            bh = (h - y) if r == rows - 1 else ch
            boxes.append([x, y, bw, bh])
    return boxes


def segment_image(
    source_path: str | Path,
    output_dir: str | Path,
    mode: str = "auto",
    min_area_ratio: float = 0.004,
    max_segments: int = 20,
    merge_distance: int = 16,
) -> dict[str, Any]:
    src = Path(source_path).resolve()
    if not src.is_file() or src.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
        raise SegmentError("분리할 로컬 이미지 파일(PNG, JPG, WebP)을 찾지 못했습니다.")
    if mode not in ("auto", "uniform", "photo", "grid"):
        raise SegmentError("mode는 auto, uniform, photo, grid 중 하나여야 합니다.")
    if not (0.0001 <= min_area_ratio <= 0.5):
        raise SegmentError("min_area_ratio는 0.0001 ~ 0.5 사이여야 합니다.")
    if not (1 <= max_segments <= 50):
        raise SegmentError("max_segments는 1 ~ 50 사이여야 합니다.")
    if not (0 <= merge_distance <= 200):
        raise SegmentError("merge_distance는 0 ~ 200 사이여야 합니다.")

    out_root = Path(output_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    pil_rgba = Image.open(src).convert("RGBA")
    w, h = pil_rgba.size
    rgba_arr = np.array(pil_rgba)
    rgb_arr = rgba_arr[:, :, :3]
    total_pixels = w * h

    if mode == "grid":
        boxes = _build_grid_boxes(w, h)
        fg_mask = np.zeros((h, w), dtype=np.uint8)
        is_uniform = False
    else:
        fg_mask, is_uniform = _detect_foreground_mask(rgb_arr, mode)
        num_labels, _, stats, _ = cv2.connectedComponentsWithStats(fg_mask, connectivity=8)
        raw_boxes: list[list[int]] = []
        min_pixels = max(16, int(total_pixels * min_area_ratio))
        for lbl in range(1, num_labels):
            x, y, bw, bh, area = [int(v) for v in stats[lbl]]
            if area < min_pixels:
                continue
            if bw >= w * 0.96 and bh >= h * 0.96:
                continue
            raw_boxes.append([x, y, bw, bh])

        boxes = _merge_boxes(raw_boxes, merge_distance)
        if not boxes:
            # Fallback to 2x2 grid if nothing clearly separates
            boxes = _build_grid_boxes(w, h)

    # Reading order: row-band top-to-bottom, then left-to-right
    band = max(40, h // 12)
    boxes.sort(key=lambda b: (b[1] // band, b[0]))
    if len(boxes) > max_segments:
        # Keep largest boxes up to max_segments, then re-sort by reading order
        boxes = sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)[:max_segments]
        boxes.sort(key=lambda b: (b[1] // band, b[0]))

    # Build background image by inpainting detected foreground regions
    if np.any(fg_mask):
        dilate_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        inpaint_mask = cv2.dilate(fg_mask, dilate_k, iterations=1)
        bgr = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2BGR)
        inpainted_bgr = cv2.inpaint(bgr, inpaint_mask, 5, cv2.INPAINT_TELEA)
        bg_rgb = cv2.cvtColor(inpainted_bgr, cv2.COLOR_BGR2RGB)
        bg_img = Image.fromarray(bg_rgb).convert("RGBA")
    else:
        bg_img = pil_rgba.copy()

    bg_path = out_root / "background.png"
    _save_image_atomic(bg_img, bg_path)

    # Preview image with numbered boxes
    preview_img = pil_rgba.copy()
    draw = ImageDraw.Draw(preview_img)
    badge_font = _find_font(max(18, min(32, min(w, h) // 36)))

    segments_meta: list[dict[str, Any]] = []
    for idx, (x, y, bw, bh) in enumerate(boxes, start=1):
        seg_id = f"seg_{idx:02d}"
        seg_file = out_root / f"{seg_id}.png"

        # Extract RGBA segment crop
        crop_arr = rgba_arr[y : y + bh, x : x + bw].copy()
        if mode != "grid" and np.any(fg_mask[y : y + bh, x : x + bw]):
            sub_mask = fg_mask[y : y + bh, x : x + bw]
            # Soften mask edge slightly by 3x3 dilation so anti-aliased edges stay clean
            k_soft = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            keep_mask = cv2.dilate(sub_mask, k_soft, iterations=1)
            crop_arr[:, :, 3] = np.where(keep_mask > 0, crop_arr[:, :, 3], 0)
        _save_image_atomic(Image.fromarray(crop_arr), seg_file)

        color = PALETTE[(idx - 1) % len(PALETTE)]
        line_w = max(2, min(5, min(w, h) // 300))
        draw.rectangle([x, y, x + bw, y + bh], outline=color + (255,), width=line_w)

        label = str(idx)
        tb = draw.textbbox((0, 0), label, font=badge_font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pad_x, pad_y = 8, 4
        bx0 = max(0, x)
        by0 = max(0, y - th - pad_y * 2 if y >= th + pad_y * 2 else y)
        bx1 = bx0 + tw + pad_x * 2
        by1 = by0 + th + pad_y * 2
        draw.rectangle([bx0, by0, bx1, by1], fill=color + (255,))
        draw.text((bx0 + pad_x - tb[0], by0 + pad_y - tb[1]), label, font=badge_font, fill=(255, 255, 255, 255))

        segments_meta.append({
            "id": seg_id,
            "index": idx,
            "bbox": [int(x), int(y), int(bw), int(bh)],
            "area_ratio": round((bw * bh) / total_pixels, 5),
            "file": str(seg_file),
            "visible": True,
            "dx": 0,
            "dy": 0,
            "scale": 1.0,
            "opacity": 1.0,
            "replacement": None,
        })

    preview_path = out_root / "preview.png"
    _save_image_atomic(preview_img, preview_path)

    manifest_path = out_root / "segments.json"
    manifest = {
        "source": str(src),
        "width": w,
        "height": h,
        "mode": mode,
        "uniform_background": is_uniform,
        "background": str(bg_path),
        "preview": str(preview_path),
        "manifest": str(manifest_path),
        "segments": segments_meta,
    }
    _write_json_atomic(manifest_path, manifest)
    return manifest


def _fit_replacement(img: Image.Image, target_w: int, target_h: int, fit: str) -> Image.Image:
    if fit == "cover":
        scale = max(target_w / img.width, target_h / img.height)
        rw, rh = max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale)))
        resized = img.resize((rw, rh), Image.Resampling.LANCZOS)
        cx = (rw - target_w) // 2
        cy = (rh - target_h) // 2
        return resized.crop((cx, cy, cx + target_w, cy + target_h))
    scale = min(target_w / img.width, target_h / img.height)
    rw, rh = max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale)))
    resized = img.resize((rw, rh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    canvas.paste(resized, ((target_w - rw) // 2, (target_h - rh) // 2), resized)
    return canvas


def edit_segments(
    manifest_path: str | Path,
    output_path: str | Path,
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    mpath = Path(manifest_path).resolve()
    if not mpath.is_file():
        raise SegmentError(f"segments 매니페스트를 찾을 수 없습니다: {mpath}")
    out_file = Path(output_path).resolve()
    if out_file.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
        raise SegmentError("출력 경로는 .png, .jpg, .jpeg, .webp 파일이어야 합니다.")

    manifest = json.loads(mpath.read_text(encoding="utf-8-sig"))
    bg_path = Path(manifest["background"])
    if not bg_path.is_file():
        raise SegmentError(f"배경 이미지를 찾을 수 없습니다: {bg_path}")

    canvas = Image.open(bg_path).convert("RGBA")
    segments = [dict(s) for s in manifest.get("segments", [])]
    by_id = {s["id"]: s for s in segments}

    text_overlays: list[dict[str, Any]] = []
    recolors: dict[str, tuple[tuple[int, int, int], float]] = {}

    if not isinstance(operations, list) or not operations:
        raise SegmentError("operations는 최소 1개 이상의 수정 작업 목록이어야 합니다.")

    for op in operations:
        if not isinstance(op, dict):
            raise SegmentError("각 operation은 객체(dict)여야 합니다.")
        action = op.get("action")
        if action not in ("delete", "move", "replace", "recolor", "add_text"):
            raise SegmentError(f"지원하지 않는 operation action입니다: {action}")

        if action == "add_text":
            text = str(op.get("text", "")).strip()
            if not text:
                raise SegmentError("add_text에는 text가 필요합니다.")
            text_overlays.append(op)
            continue

        seg_id = op.get("segment_id")
        if seg_id not in by_id:
            raise SegmentError(f"존재하지 않는 segment_id입니다: {seg_id}")
        seg = by_id[seg_id]

        if action == "delete":
            seg["visible"] = False
        elif action == "move":
            seg["visible"] = True
            seg["dx"] = int(op.get("dx", seg.get("dx", 0)))
            seg["dy"] = int(op.get("dy", seg.get("dy", 0)))
            if "scale" in op and op["scale"] is not None:
                scale = float(op["scale"])
                if not (0.1 <= scale <= 5.0):
                    raise SegmentError("scale은 0.1 ~ 5.0 사이여야 합니다.")
                seg["scale"] = scale
            if "opacity" in op and op["opacity"] is not None:
                opacity = float(op["opacity"])
                if not (0.0 <= opacity <= 1.0):
                    raise SegmentError("opacity는 0.0 ~ 1.0 사이여야 합니다.")
                seg["opacity"] = opacity
        elif action == "replace":
            rep = op.get("image_path")
            if not rep:
                raise SegmentError("replace에는 image_path가 필요합니다.")
            rep_path = Path(rep).resolve()
            if not rep_path.is_file() or rep_path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
                raise SegmentError(f"교체할 이미지를 찾을 수 없습니다: {rep}")
            seg["visible"] = True
            seg["replacement"] = str(rep_path)
            seg["fit"] = op.get("fit", "contain")
            seg["remove_white_bg"] = bool(op.get("remove_white_bg", True))
        elif action == "recolor":
            tint = _parse_hex_color(str(op.get("tint", "")))
            strength = float(op.get("strength", 0.5))
            if not (0.0 <= strength <= 1.0):
                raise SegmentError("recolor strength는 0.0 ~ 1.0 사이여야 합니다.")
            recolors[seg_id] = (tint, strength)

    for seg in segments:
        if not seg.get("visible", True):
            continue
        x, y, bw, bh = seg["bbox"]
        rep_path = seg.get("replacement")
        if rep_path:
            layer = Image.open(rep_path).convert("RGBA")
            if seg.get("remove_white_bg", True):
                layer = _remove_outer_white_bg(layer)
            layer = _fit_replacement(layer, bw, bh, seg.get("fit", "contain"))
        else:
            seg_file = Path(seg["file"])
            if not seg_file.is_file():
                raise SegmentError(f"세그먼트 파일을 찾을 수 없습니다: {seg_file}")
            layer = Image.open(seg_file).convert("RGBA")

        if seg["id"] in recolors:
            tint, strength = recolors[seg["id"]]
            arr = np.array(layer, dtype=np.float32)
            tint_arr = np.array(tint, dtype=np.float32).reshape(1, 1, 3)
            arr[:, :, :3] = arr[:, :, :3] * (1.0 - strength) + tint_arr * strength
            layer = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

        scale = float(seg.get("scale", 1.0))
        if abs(scale - 1.0) > 1e-4:
            nw = max(1, int(round(layer.width * scale)))
            nh = max(1, int(round(layer.height * scale)))
            layer = layer.resize((nw, nh), Image.Resampling.LANCZOS)

        opacity = float(seg.get("opacity", 1.0))
        if opacity < 0.999:
            arr = np.array(layer)
            arr[:, :, 3] = np.clip(arr[:, :, 3].astype(np.float32) * opacity, 0, 255).astype(np.uint8)
            layer = Image.fromarray(arr)

        px = x + int(seg.get("dx", 0)) + (bw - layer.width) // 2
        py = y + int(seg.get("dy", 0)) + (bh - layer.height) // 2
        canvas.paste(layer, (px, py), layer)

    if text_overlays:
        draw = ImageDraw.Draw(canvas)
        for ov in text_overlays:
            text = str(ov["text"])
            x = int(ov.get("x", 40))
            y = int(ov.get("y", 40))
            size = int(ov.get("size", 36))
            color = _parse_hex_color(str(ov.get("color", "#111827")))
            font = _find_font(size)
            tb = draw.textbbox((x, y), text, font=font)
            bg_hex = ov.get("bg_color")
            if bg_hex:
                bg_rgb = _parse_hex_color(str(bg_hex))
                pad = int(ov.get("padding", 10))
                draw.rounded_rectangle(
                    [tb[0] - pad, tb[1] - pad, tb[2] + pad, tb[3] + pad],
                    radius=max(6, pad),
                    fill=bg_rgb + (235,),
                )
            draw.text((x, y), text, font=font, fill=color + (255,))

    _save_image_atomic(canvas, out_file)

    manifest["segments"] = segments
    manifest["last_edited_output"] = str(out_file)
    _write_json_atomic(mpath, manifest)

    return {
        "output": str(out_file),
        "width": canvas.width,
        "height": canvas.height,
        "applied_operations": len(operations),
        "manifest": str(mpath),
        "segments": [
            {
                "id": s["id"],
                "index": s["index"],
                "visible": s["visible"],
                "bbox": s["bbox"],
                "dx": s["dx"],
                "dy": s["dy"],
                "scale": s["scale"],
            }
            for s in segments
        ],
    }
