"""贴图核心：把 answer.json 里的答案，用手写字母图贴到题号左边。

对应用户 7 步规格：
  3. 读取 A/B/C/D 图片数量（运行时扫描，不写死）→ 答案 A 就在 1~A 取随机 n → A_n.png
  4. 随机旋转 -4~6 度
  5. 随机缩放 0.8~1.2（必须是浮点数；0.8/1.2 赋给 int 会被截断成 0/1，MD 原示例的 bug）
  6. 贴到题号前面（左侧）
  7. 按题序循环到全部做完 —— 而且**每题都必须贴**，不许留空

答案来源：只读 answer.json 里已算好的 `answer` 字段。
 - 普通题 → answer = 正确答案
 - 易错题 → answer = 易错项（学生容易写错的那个）
多选（如 "A B C"）→ 逐字母各取一张图、各自旋转缩放，从右往左贴，
保证从左到右读出来是 A B C。

【本模块不做任何图像分析/视觉判定】
没有"读像素判断有没有压字"，也没有"题号是否被覆盖"的图像比对。
全程只有四步图像操作：读图 → 缩放 → 旋转 → alpha 粘贴。
位置完全由 PDF 文本层的题号坐标（确定性几何）算出，不靠识别、不靠试。
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass

from PIL import Image

from . import answers as answers_mod
from . import glyphs as glyphs_mod

# 版面常量（改这些就够，不用动逻辑）
HEIGHT_FACTOR = 1.35     # 手写字高 = 题号字高 × 该系数
PITCH_CAP = 0.92         # 旋转后高度上限 = 行距 × 该系数（防止插进上下行的手写字）
RIGHT_GAP_PX = 5.0       # 贴纸右边缘离题号墨迹的距离
INPUT_GAP_RATIO = 0.12   # 多选时相邻字母的间距 = 字高 × 该比例
LEFT_CLAMP_PT = 3.0      # 贴纸不许超出这个左边距


class ComposeError(Exception):
    pass


@dataclass
class Sticker:
    key: str
    page: int
    number: str
    letter: str
    image: str
    angle: float
    scale: float
    x: int
    y: int
    w: int
    h: int
    easy_wrong: bool
    dx: int = 0          # 该字符的手动偏移量（左右：右 - 左，像素 @ 当前 DPI）
    dy: int = 0          # 该字符的手动偏移量（上下：下 - 上，像素 @ 当前 DPI）
    anchor: str = "number_before"   # 实际用的答题位置类型

    def as_dict(self) -> dict:
        return {
            "key": self.key, "page": self.page, "number": self.number,
            "letter": self.letter, "image": os.path.basename(self.image),
            "angle": round(self.angle, 3), "scale": round(self.scale, 4),
            "x": self.x, "y": self.y, "w": self.w, "h": self.h,
            "easy_wrong": self.easy_wrong,
            "dx": self.dx, "dy": self.dy,
            "anchor": self.anchor,
        }


DEFAULT_ANCHOR_PRIORITY = ["answer_area", "brackets", "underline", "number_before"]
ANCHOR_KIND_LABELS = {
    "answer_area": "答题区",
    "brackets": "括号",
    "underline": "横线",
    "number_before": "题号前",
}
_LEGACY_KIND_ALIASES = {"after_number": "number_before"}


def normalize_anchors(box: dict) -> list[dict]:
    """layout 里本题的答题位置列表 [{loc, kind, rect}]（兼容旧版 {kind: rect} 字典）。"""
    a = box.get("anchors")
    out = []
    if isinstance(a, list):
        for e in a:
            if isinstance(e, dict) and isinstance(e.get("rect"), (list, tuple)) and len(e["rect"]) == 4:
                out.append(e)
    elif isinstance(a, dict):
        for k, rect in a.items():
            if isinstance(rect, (list, tuple)) and len(rect) == 4:
                out.append({"kind": _LEGACY_KIND_ALIASES.get(k, k), "rect": list(rect), "loc": None})
    return out


def anchor_at(box: dict, loc) -> dict | None:
    """模型的 [行,列] 坐标 → 本题对应的位置；不在候选里返回 None。"""
    if not isinstance(loc, (list, tuple)) or len(loc) != 2:
        return None
    try:
        r, c = int(loc[0]), int(loc[1])
    except (TypeError, ValueError):
        return None
    for e in normalize_anchors(box):
        l = e.get("loc")
        if isinstance(l, (list, tuple)) and len(l) == 2 and int(l[0]) == r and int(l[1]) == c:
            return e
    return None


def choose_anchor(box: dict, priority: list[str] | None) -> dict | None:
    """按用户的兜底优先级挑本题第一个存在的答题位置。"""
    entries = normalize_anchors(box)
    for kind in (priority or DEFAULT_ANCHOR_PRIORITY):
        k = _LEGACY_KIND_ALIASES.get(str(kind).strip(), str(kind).strip())
        if not k:
            continue
        for e in entries:
            if e.get("kind") == k:
                return e
    return None


def glyph_offset_for(glyph_offsets: dict | None, letter: str) -> tuple[int, int]:
    """按字符取偏移量：(dx, dy)。

    新格式 {x, y}：x 正数向右、负数向左；y 正数向下、负数向上。
    旧格式 {up, down, left, right} 也认：dx = 右 - 左，dy = 下 - 上。
    没有配置就是 (0, 0)，原有贴图位置完全不变。
    """
    if not glyph_offsets:
        return 0, 0
    o = glyph_offsets.get(letter) or {}
    if not isinstance(o, dict):
        return 0, 0
    try:
        if "x" in o or "y" in o:
            dx = int(round(float(o.get("x", 0) or 0)))
            dy = int(round(float(o.get("y", 0) or 0)))
            return dx, dy
        dx = int(round(float(o.get("right", 0) or 0))) - int(round(float(o.get("left", 0) or 0)))
        dy = int(round(float(o.get("down", 0) or 0))) - int(round(float(o.get("up", 0) or 0)))
    except (TypeError, ValueError):
        return 0, 0
    return dx, dy


def _line_pitch_pt(boxes: list[dict]) -> float:
    """用相邻题号的 y 间距中位数估计行距（pt）。纯坐标计算，不涉及图像。"""
    ys = sorted(b["bbox"][1] for b in boxes)
    diffs = [b - a for a, b in zip(ys, ys[1:]) if 1.0 < (b - a) < 200.0]
    if not diffs:
        return 0.0
    diffs.sort()
    return diffs[len(diffs) // 2]


def _rect_overlap(a: Sticker, x: int, y: int, w: int, h: int) -> int:
    """两个矩形的重叠面积 —— 纯几何，不读像素。

    多选时同一题要贴多个字母，用它把相邻字母错开一档，避免两张字叠在一起。
    这是排版避让（几何），不是图像判定。
    """
    x0, y0 = max(a.x, x), max(a.y, y)
    x1, y1 = min(a.x + a.w, x + w), min(a.y + a.h, y + h)
    return 0 if (x1 <= x0 or y1 <= y0) else (x1 - x0) * (y1 - y0)


def _prep_glyph(path: str, target_h: int, angle: float) -> Image.Image:
    """读图 → 缩放到目标高（浮点比例）→ 旋转（expand，透明背景）。"""
    glyph = Image.open(path).convert("RGBA")
    ratio = target_h / glyph.height
    new_w = max(1, round(glyph.width * ratio))
    glyph = glyph.resize((new_w, max(1, target_h)), Image.LANCZOS)
    if abs(angle) > 1e-9:
        glyph = glyph.rotate(angle, expand=True, resample=Image.BICUBIC, fillcolor=(0, 0, 0, 0))
    return glyph


def run(layout: dict, answer_data: dict, pages_dir: str, out_dir: str, glyph_root: str,
        dpi: int, seed: int | None = None, log=print,
        glyph_offsets: dict | None = None,
        anchor_priority: list[str] | None = None) -> dict:
    rng = random.Random(seed)

    questions = {q["key"]: q for q in layout["questions"]}
    records = answer_data["questions"]

    # 每题都必须有答案 —— 少一条就停，不静默跳过
    missing = [k for k in questions if k not in records]
    if missing:
        raise ComposeError(
            "answer.json 缺 %d 道题的答案，而每题都必须贴：\n  %s" % (len(missing), ", ".join(missing))
        )

    # 本次答案真正引用到的字母（决定"哪些素材是必需"）。
    # 兜底字母（E/F…）只有被答案用到时才参与校验，没用到的卷子不受影响。
    used_letters = sorted({L for rec in records.values() for L in answers_mod.effective_letters(rec)})

    # ---- 步骤 3：每次初始化都重新扫盘，数量不写死；字母集合也不写死 ----
    pool = glyphs_mod.scan(glyph_root, required=set(used_letters))
    counts = pool.counts()
    on_disk = pool.letters()
    log("[字形库] 运行时扫描 %s" % os.path.abspath(glyph_root))
    for L in on_disk:
        mark = "必需" if L in used_letters else "未用到（不取图）"
        log("   %s = %d 张   [%s]" % (L, counts[L], mark))
    for L in pool.empty_dirs:
        log("   %s = 0 张（目录存在但没有可用图片，未用到则忽略）" % L)
    log("   本次用到: %s" % (" ".join(used_letters) or "无"))
    if sum(counts.values()) == 0:
        raise ComposeError("字形库里一张图都没有")


    PT2PX = dpi / 72.0
    os.makedirs(out_dir, exist_ok=True)

    pages: dict[int, list[dict]] = {}
    for q in layout["questions"]:
        pages.setdefault(q["page"], []).append(q)

    all_stickers: list[Sticker] = []
    per_page_summary: dict[int, dict] = {}
    warnings: list[str] = []
    rendered: list[Image.Image] = []   # 供成品 PDF / 预览用

    for page in sorted(pages):
        src_path = os.path.join(pages_dir, f"page-{page}.png")
        if not os.path.isfile(src_path):
            raise ComposeError(
                f"缺页面图 {src_path}\n  先用 tools/render_pages.sh 把 PDF 渲染成 400dpi PNG"
            )
        sheet = Image.open(src_path).convert("RGB")

        boxes = sorted(pages[page], key=lambda b: b["bbox"][1])   # 步骤 7：按题序
        pitch_pt = _line_pitch_pt(boxes)
        pitch_px = pitch_pt * PT2PX
        log("[第 %d 页] %d 道题，行距 ≈ %.2fpt" % (page, len(boxes), pitch_pt))

        placed_here: list[Sticker] = []
        for box in boxes:
            key = box["key"]
            rec = records[key]
            letters = answers_mod.effective_letters(rec)   # 已含"普通题=正确、易错题=易错项"
            expect_field = "wrong_answer" if rec.get("easy_wrong") else "correct"
            if rec.get("answer") != rec.get(expect_field):
                raise ComposeError(
                    f"{key}: answer={rec.get('answer')} 与 {expect_field}={rec.get(expect_field)} 不一致，"
                    "answer.json 被手工改坏了吗？"
                )

            h_pt = box["bbox"][3] - box["bbox"][1]
            h_base = h_pt * PT2PX * HEIGHT_FACTOR
            if pitch_px > 0:
                h_base = min(h_base, pitch_px * 0.82)

            right_px = box["num_left"] * PT2PX - RIGHT_GAP_PX
            bottom_px = box["bbox"][3] * PT2PX - 0.05 * h_base
            left_clamp = LEFT_CLAMP_PT * PT2PX

            # ---- 答题位置：模型按 [行,列] 坐标选的位置优先；没选/坐标不匹配再退回用户兜底优先级 ----
            ra = rec.get("anchor")
            anchor_entry = anchor_at(box, ra) if isinstance(ra, (list, tuple)) else None
            if anchor_entry is None:
                anchor_entry = choose_anchor(box, anchor_priority)
            if anchor_entry is None:
                anchor_entry = {"kind": "number_before", "rect": list(box["bbox"]), "loc": None}
            anchor_kind = anchor_entry.get("kind") or "number_before"
            ax0 = ay0 = ax1 = ay1 = 0.0
            if anchor_kind == "number_before":
                right_px = box["num_left"] * PT2PX - RIGHT_GAP_PX
                left_clamp = LEFT_CLAMP_PT * PT2PX
                bottom_px = box["bbox"][3] * PT2PX - 0.05 * h_base
                avail_w = max(8.0, right_px - left_clamp)
                h_lim = h_base
            else:
                ax0, ay0, ax1, ay1 = [v * PT2PX for v in anchor_entry["rect"]]
                avail_w = max(8.0, ax1 - ax0)
                avail_h = max(8.0, ay1 - ay0)
                h_lim = min(h_base, avail_h * 0.95)

            prepared = []
            for letter in letters:
                if pool.count(letter) == 0:
                    raise ComposeError(f"{key}: 答案是 {letter}，但字形库 {glyph_root}/{letter} 是空的")
                glyph_path = pool.pick(letter, rng)
                scale = rng.uniform(0.8, 1.2)
                target_h = max(4, round(h_lim * scale))
                angle = float(rng.randint(-4, 6))
                glyph = _prep_glyph(glyph_path, target_h, angle)
                prepared.append([letter, glyph_path, scale, angle, glyph])

            gap = INPUT_GAP_RATIO * h_lim

            def _total_w(items):
                return sum(g.width for *_, g in items) + gap * (len(items) - 1)

            tw = _total_w(prepared)
            if tw > avail_w > 0:
                f = avail_w / tw
                shrunk = []
                for letter, gp, scale, angle, g in prepared:
                    th = max(4, int(round(g.height * f)))
                    shrunk.append([letter, gp, scale, angle, _prep_glyph(gp, th, angle)])
                prepared = shrunk
                gap = gap * f
                tw = _total_w(prepared)

            if anchor_kind == "number_before":
                x = max(left_clamp, right_px - tw)
            else:
                x = (ax0 + ax1) / 2.0 - tw / 2.0
                cy = (ay0 + ay1) / 2.0
            for letter, glyph_path, scale, angle, glyph in prepared:
                nx = x
                if anchor_kind == "number_before":
                    y = round(bottom_px - glyph.height)
                else:
                    y = round(cy - glyph.height / 2.0)
                off_x, off_y = glyph_offset_for(glyph_offsets, letter)
                base_x = max(0, round(nx) + off_x)
                y = max(0, y + off_y)
                sheet.paste(glyph, (base_x, y), glyph)
                st = Sticker(
                    key=key, page=page, number=box["num"], letter=letter,
                    image=glyph_path, angle=angle, scale=scale,
                    x=base_x, y=y, w=glyph.width, h=glyph.height,
                    easy_wrong=bool(rec.get("easy_wrong")),
                    dx=off_x, dy=off_y, anchor=anchor_kind,
                )
                placed_here.append(st)
                all_stickers.append(st)
                log("  [贴] %s 第%s题 %s <- %s  %s题 angle=%.0f° scale=%.3f anchor=%s box=%d,%d %dx%d" % (
                    key, box["num"], letter, os.path.basename(glyph_path),
                    "易错" if st.easy_wrong else "正确", angle, scale, anchor_kind,
                    base_x, y, glyph.width, glyph.height))
                x = nx + glyph.width + gap
            continue

            # 多选：从右往左贴，最后一个字母紧挨题号，视觉上从左到右才是 A B C
            for letter in reversed(letters):
                if pool.count(letter) == 0:
                    raise ComposeError(f"{key}: 答案是 {letter}，但字形库 {glyph_root}/{letter} 是空的")

                # 步骤 3 后半段：在该字母的 1~N 里取随机整数 n，用 <字母>_<n>.png
                glyph_path = pool.pick(letter, rng)
                # 步骤 5：随机缩放 0.8~1.2（浮点！）
                scale = rng.uniform(0.8, 1.2)
                target_h = max(4, round(h_base * scale))
                # 步骤 4：随机旋转 -4~6 度（整数度，与 MD 示例一致）
                angle = float(rng.randint(-4, 6))

                glyph = _prep_glyph(glyph_path, target_h, angle)
                # 旋转会撑大外接框，再按行距硬封顶一次，避免插进上下行的手写字
                if pitch_px > 0:
                    max_h = round(pitch_px * PITCH_CAP)
                    if glyph.height > max_h > 4:
                        ratio = max_h / glyph.height
                        glyph = glyph.resize((max(1, round(glyph.width * ratio)), max_h), Image.LANCZOS)

                base_x = max(int(round(left_clamp)), round(right_px) - glyph.width)
                y = max(0, round(bottom_px) - glyph.height)

                # 纯几何避让：多选时若和本题已贴字母的矩形相交，沿 y 轴挪一档
                if placed_here:
                    step = (pitch_px * 0.08) if pitch_px > 0 else 4
                    for dy in (0, -step, step, -2 * step, 2 * step):
                        ty = max(0, round(bottom_px + dy) - glyph.height)
                        if not any(_rect_overlap(s, base_x, ty, glyph.width, glyph.height) for s in placed_here):
                            y = ty
                            break

                # 该字符的手动偏移量（上/下/左/右 → dx, dy），默认 0 时位置完全不变
                off_x, off_y = glyph_offset_for(glyph_offsets, letter)
                if off_x or off_y:
                    base_x = max(0, base_x + off_x)
                    y = max(0, y + off_y)

                sheet.paste(glyph, (base_x, y), glyph)   # 步骤 6：贴到题号左侧

                st = Sticker(
                    key=key, page=page, number=box["num"], letter=letter,
                    image=glyph_path, angle=angle, scale=scale,
                    x=base_x, y=y, w=glyph.width, h=glyph.height,
                    easy_wrong=bool(rec.get("easy_wrong")),
                    dx=off_x, dy=off_y,
                )
                placed_here.append(st)
                all_stickers.append(st)

                log("  [贴] %s 第%s题 %s <- %s  %s题 angle=%.0f° scale=%.3f box=%d,%d %dx%d" % (
                    key, box["num"], letter, os.path.basename(glyph_path),
                    "易错" if st.easy_wrong else "正确", angle, scale,
                    base_x, y, glyph.width, glyph.height))

                right_px = base_x - INPUT_GAP_RATIO * h_base   # 下一个字母继续往左

        out_path = os.path.join(out_dir, f"page-{page}.png")
        sheet.save(out_path, dpi=(dpi, dpi))
        rendered.append(sheet)
        per_page_summary[page] = {
            "questions": len(boxes),
            "stickers": len(placed_here),
            "image": os.path.abspath(out_path),
        }
        log("  [出图] %s" % os.path.abspath(out_path))

    # ---- 完整性：每一道题都必须至少贴上一个字母 ----
    covered = {s.key for s in all_stickers}
    uncovered = sorted(set(questions) - covered)
    if uncovered:
        raise ComposeError("这些题没贴上（禁止留空）：" + ", ".join(uncovered))

    # ---- 成品 PDF：和 PNG 放在同一个输出目录 ----
    pdf_path = os.path.join(out_dir, "homework-filled.pdf")
    try:
        rendered[0].save(pdf_path, "PDF", save_all=True, append_images=rendered[1:], resolution=dpi)
    except Exception as e:   # PDF 只是附加产物，失败不该让整轮白跑
        warnings.append(f"成品 PDF 生成失败：{e}")
        pdf_path = None
    if pdf_path:
        log("[PDF] %s" % os.path.abspath(pdf_path))

    # ---- 预览图：缩小方便快速翻看，不参与任何判定 ----
    preview_dir = os.path.join(out_dir, "preview")
    os.makedirs(preview_dir, exist_ok=True)
    for i, img in enumerate(rendered, start=1):
        thumb = img.copy()
        thumb.thumbnail((1000, 1400), Image.LANCZOS)
        thumb.save(os.path.join(preview_dir, f"page-{i}.jpg"), quality=88)
    log("[预览] %s（%d 张）" % (os.path.abspath(preview_dir), len(rendered)))

    placement = {
        "seed": seed,
        "dpi": dpi,
        "glyph_root": os.path.abspath(glyph_root),
        "glyph_counts": counts,
        "glyph_letters_on_disk": on_disk,
        "glyph_letters_used": used_letters,
        "layout_source": layout.get("source"),
        "answer_source_model": answer_data.get("model"),
        "answers_source": os.path.abspath("answer.json"),
        "totals": {
            "questions": len(questions),
            "questions_covered": len(covered),
            "stickers": len(all_stickers),
            "easy_wrong_questions": sum(1 for v in records.values() if v.get("easy_wrong")),
            "multi_questions": sum(1 for v in records.values() if v.get("multi")),
        },
        "outputs": {
            "pages": {str(k): v for k, v in per_page_summary.items()},
            "pdf": os.path.abspath(pdf_path) if pdf_path else None,
            "preview_dir": os.path.abspath(preview_dir),
        },
        "stickers": [s.as_dict() for s in all_stickers],
        "anchor_priority": list(anchor_priority or DEFAULT_ANCHOR_PRIORITY),
        "warnings": warnings,
    }
    placement_path = os.path.join(out_dir, "placement.json")
    with open(placement_path, "w", encoding="utf-8") as f:
        json.dump(placement, f, ensure_ascii=False, indent=2)
        f.write("\n")
    log("[记录] %s" % os.path.abspath(placement_path))
    return placement
