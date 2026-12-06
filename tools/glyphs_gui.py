#!/usr/bin/env python3
"""glyphs_gui.py —— GUI「手写体 / 字形素材」面板的后端。

用户在界面上选几张自己的手写 PNG，由本脚本按 src/glyphcut.py 的确定性算法拆字，
装进用户目录（%APPDATA%\\FreeHomework\\glyphs），并回写一份纯文本摘要给界面显示。

零 LLM：这里从头到尾只有像素运算。

用法（GUI 内部调用；也可以在命令行手动跑）：
  python tools/glyphs_gui.py --src A.png --letter A --src E.png --letter E
  python tools/glyphs_gui.py --restore                 # 恢复内置默认字形
  python tools/glyphs_gui.py --status                  # 打印当前用的是哪套字形

退出码：0 成功；2 素材不合格（原字形保持不变）；3 参数/文件问题。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

import sys as _sys
# 控制台编码兜底：Windows 上 python.exe 的控制台可能是 gbk/cp1252，打印中文会炸
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from src import glyphcut  # noqa: E402

VALID = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def user_glyph_root() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "FreeHomework", "glyphs")


def summary_path() -> str:
    """摘要放在 FreeHomework 根下，不放字形目录里 —— 恢复默认会整个删掉字形目录。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "FreeHomework", "glyphs_last_run.txt")


def builtin_glyph_root() -> str:
    return os.path.join(ROOT, "Answer")


def _letters_in(root: str) -> list[str]:
    if not os.path.isdir(root):
        return []
    return sorted(d for d in os.listdir(root)
                  if len(d) == 1 and d in VALID and os.path.isdir(os.path.join(root, d)))


def _builtin_count(letter: str) -> int:
    """包内该字母现成字形数量，用来判断"用户这批素材是不是明显不合格"。"""
    d = os.path.join(builtin_glyph_root(), letter)
    if not os.path.isdir(d):
        return 0
    return sum(1 for f in os.listdir(d) if f.startswith(letter + "_") and f.endswith(".png"))


def _letter_counts(root: str) -> dict[str, int]:
    out = {}
    for L in _letters_in(root):
        n = sum(1 for f in os.listdir(os.path.join(root, L))
                if f.startswith(L + "_") and f.endswith(".png"))
        out[L] = n
    return out


# ---------------------------------------------------------------- 摘要文件
def write_summary(path: str, verdict: str, message: str, results: list[dict],
                  active: dict[str, int], builtin: dict[str, int]) -> None:
    """写 last_run.txt：一行一条，'|' 分隔，方便 C++ 直接按行解析。"""
    lines = [f"VERDICT|{verdict}", f"MESSAGE|{message.replace(chr(10), ' / ')}"]
    for L, n in sorted(active.items()):
        lines.append(f"ACTIVE|{L}|{n}|{builtin.get(L, 0)}")
    for r in results:
        lines.append(
            f"SUM|{r['letter']}|{r['accepted']}|{r['rejected']}|{r['comps']}|"
            f"{r['groups']}|{r['splits']}|{r.get('verify_passed', -1)}|{r.get('verify_failed', -1)}"
        )
        for it in r["items"]:
            lines.append(f"ITEM|{r['letter']}|{it['file']}|{it['w']}|{it['h']}|{it['bars']}")
        for rj in r["rejects"]:
            bx = ",".join(str(v) for v in rj["bbox"])
            lines.append(f"REJ|{r['letter']}|{bx}|{rj['reason']}")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- 主流程
def do_restore(summary: str) -> int:
    root = user_glyph_root()
    if os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
    builtin = _letter_counts(builtin_glyph_root())
    write_summary(summary, "OK", "已恢复内置默认字形（用户字形目录已清空）", [], {}, builtin)
    print("[恢复] 已删除 %s，现在用包内 Answer/ 默认字形" % root)
    return 0


def do_status(summary: str) -> int:
    user = _letter_counts(user_glyph_root())
    builtin = _letter_counts(builtin_glyph_root())
    if user:
        msg = "当前使用：用户自定义字形（%s）" % "、".join(f"{k}×{v}" for k, v in sorted(user.items()))
        write_summary(summary, "OK", msg, [], user, builtin)
    else:
        msg = "当前使用：包内默认字形（%s）" % "、".join(f"{k}×{v}" for k, v in sorted(builtin.items()))
        write_summary(summary, "OK", msg, [], builtin, builtin)
    print(msg)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", action="append", default=[])
    ap.add_argument("--letter", action="append", default=[])
    ap.add_argument("--summary", default=None, help="last_run.txt 路径")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--keep-old", action="store_true", help="不删除用户目录里其它字母")
    args = ap.parse_args()

    summary = args.summary or summary_path()
    os.makedirs(os.path.dirname(summary) or ".", exist_ok=True)

    if args.restore:
        return do_restore(summary)
    if args.status:
        return do_status(summary)
    if not args.src:
        write_summary(summary, "ERR", "没有选择素材图片", [], {}, _letter_counts(builtin_glyph_root()))
        print("[错误] 没有选择素材图片", file=sys.stderr)
        return 3

    # 源图 ↔ 字母 配对：优先用 --letter，其次从文件名（A.png / E_scan.png）推断
    pairs: list[tuple[str, str]] = []
    for i, src in enumerate(args.src):
        letter = args.letter[i].upper() if i < len(args.letter) else ""
        if not letter:
            stem = os.path.splitext(os.path.basename(src))[0]
            cand = stem.split("_")[0].split("-")[0].strip().upper()
            if len(cand) == 1 and cand in VALID:
                letter = cand
        if not letter or letter not in VALID:
            msg = f"第 {i+1} 张图 {os.path.basename(src)} 看不出是哪个字母，请把文件命名成 A.png 这种，或在界面上指定字母"
            write_summary(summary, "ERR", msg, [], {}, _letter_counts(builtin_glyph_root()))
            print("[错误] " + msg, file=sys.stderr)
            return 3
        if not os.path.isfile(src):
            msg = f"素材图不存在：{src}"
            write_summary(summary, "ERR", msg, [], {}, _letter_counts(builtin_glyph_root()))
            print("[错误] " + msg, file=sys.stderr)
            return 3
        pairs.append((src, letter))

    root = user_glyph_root()
    staging = os.path.join(root, "_staging")
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    results: list[dict] = []
    failed_letters: list[str] = []
    for src, letter in pairs:
        print(f"[拆字] {os.path.basename(src)} → {letter}")
        try:
            r = glyphcut.cut_sheet(src, letter, os.path.join(staging, letter))
        except glyphcut.GlyphCutError as e:
            msg = str(e)
            write_summary(summary, "ERR", msg, [], {}, _letter_counts(builtin_glyph_root()))
            print(f"[错误] {msg}", file=sys.stderr)
            shutil.rmtree(staging, ignore_errors=True)
            return 3
        rep, meta = r["report"], r["meta"]
        # 装之前先自检已生成的字形（复核不看构建期结论，重新从 PNG 算）
        ver = glyphcut.verify_dir(letter, os.path.join(staging, letter))
        print(f"      连通域 {rep['components_kept']}(+{len(rep['tiny_dropped'])}) → 归组 {rep['groups']}"
              f" → 拆分 {len(rep['splits'])} → 候选 {rep['candidates']}"
              f" → 通过 {rep['accepted']} / 剔除 {len(rep['rejected'])}"
              + (f"；复核 {ver['passed']}/{ver['total']} 带横杠校验" if ver.get("expected_bars") else ""))
        results.append({
            "letter": letter,
            "accepted": rep["accepted"],
            "rejected": len(rep["rejected"]),
            "comps": rep["components_kept"],
            "groups": rep["groups"],
            "splits": len(rep["splits"]),
            "items": [{"file": it["file"], "w": it["w"], "h": it["h"], "bars": it["bars"]}
                      for it in meta["items"]],
            "rejects": [{"bbox": rj["bbox"], "reason": rj["reason"]} for rj in rep["rejected"]],
            "verify_passed": ver.get("passed", -1),
            "verify_failed": ver.get("failed", -1),
        })
        if rep["accepted"] == 0:
            failed_letters.append(f"{letter}（一个都没通过校验）")
        elif ver.get("expected_bars") and ver.get("failed", 0) > 0:
            failed_letters.append(f"{letter}（复核 {ver['failed']} 个不合格：{ver['failures'][0]['why']}）")
        else:
            # 数量合理性闸门：明显远少于内置数量 → 素材布局不对（字挤在一起被整块剔除）。
            # 宁可报错保留默认，也不静默产出一套只有一两个字的坏字库。
            base = _builtin_count(letter)
            need = max(3, (base + 1) // 2) if base else 3
            if rep["accepted"] < need:
                failed_letters.append(
                    f"{letter}（只拆出 {rep['accepted']} 个，少于下限 {need} 个 —— "
                    f"内置同名有 {base} 个；请让字与字之间留出空白、不要把整行字贴在一起）")

    if failed_letters:
        msg = "素材不合格，已保留原默认字形：" + "；".join(failed_letters)
        write_summary(summary, "FAIL", msg, results, {}, _letter_counts(builtin_glyph_root()))
        print("[失败] " + msg, file=sys.stderr)
        shutil.rmtree(staging, ignore_errors=True)
        return 2

    # 安装：只替换本次涉及到的字母，其它字母保留
    os.makedirs(root, exist_ok=True)
    for r in results:
        L = r["letter"]
        dst = os.path.join(root, L)
        shutil.rmtree(dst, ignore_errors=True)
        shutil.move(os.path.join(staging, L), dst)
    shutil.rmtree(staging, ignore_errors=True)

    active = _letter_counts(root)
    builtin = _letter_counts(builtin_glyph_root())
    msg = "已应用：" + "、".join(f"{r['letter']}×{r['accepted']}" for r in results)
    write_summary(summary, "OK", msg, results, active, builtin)
    print("[完成] " + msg + "；存放于 " + root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
