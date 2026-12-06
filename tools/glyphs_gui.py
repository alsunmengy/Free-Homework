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
from src.glyphs import char_from_dir, dir_name_for  # noqa: E402

# 不再有字符白名单：任意单字符都可以（G/H/K/M/a/b/1/7/2/中…），
# 只排除文件系统不能用的字符（由 glyphcut.normalize_char 统一把关）。
VALID = None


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
    """目录里有哪些字符的字形夹。任意单字符目录都算 —— 不看字符集。"""
    if not os.path.isdir(root):
        return []
    out = []
    for d in sorted(os.listdir(root)):
        if not os.path.isdir(os.path.join(root, d)):
            continue
        ch = char_from_dir(d)
        if ch is None:
            continue
        out.append(ch)
    return out


def _builtin_count(letter: str) -> int:
    """包内该字母现成字形数量，用来判断"用户这批素材是不是明显不合格"。"""
    d = os.path.join(builtin_glyph_root(), dir_name_for(letter))
    if not os.path.isdir(d):
        return 0
    return sum(1 for f in os.listdir(d) if f.startswith(letter + "_") and f.endswith(".png"))


def _letter_counts(root: str) -> dict[str, int]:
    out = {}
    for L in _letters_in(root):
        d = os.path.join(root, dir_name_for(L))
        if not os.path.isdir(d):
            continue
        n = sum(1 for f in os.listdir(d)
                if f.startswith(L + "_") and f.endswith(".png")
                and f[len(L) + 1:-4].isdigit())
        out[L] = n
    return out


# ---------------------------------------------------------------- 摘要文件
def write_summary(path: str, verdict: str, message: str, results: list[dict],
                  active: dict[str, int], builtin: dict[str, int],
                  nonconform: list[tuple[str, str]] | None = None,
                  warns: list[str] | None = None) -> None:
    """写 last_run.txt：一行一条，'|' 分隔，方便 C++ 直接按行解析。"""
    lines = [f"VERDICT|{verdict}", f"MESSAGE|{message.replace(chr(10), ' / ')}"]
    for w in (warns or []):
        lines.append(f"WARN|{w.replace(chr(10), ' / ')}")
    for name, why in (nonconform or []):
        lines.append(f"NONCONFORM|{name}|{why}")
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

    # 源图 ↔ 字符 配对：**只有两个来源**
    #   1) 界面上显式指定的字符名（--letter）
    #   2) 文件名本身（E.png → E；括号写法 (E).png 只为兼容）
    # 除此之外不做任何推断（不识别图片内容、不查字库）。
    pairs: list[tuple[str, str]] = []
    nonconform: list[tuple[str, str]] = []
    for i, src in enumerate(args.src):
        explicit = args.letter[i].strip() if i < len(args.letter) else ""
        if explicit:
            try:
                letter = glyphcut.normalize_char(explicit)
            except glyphcut.GlyphCutError as e:
                nonconform.append((os.path.basename(src), f"界面指定的字符名不合法：{e}"))
                continue
        else:
            letter = glyphcut.char_from_filename(src)
            if not letter:
                nonconform.append((os.path.basename(src), "文件名看不出是哪个字"))
                continue
        if not os.path.isfile(src):
            nonconform.append((os.path.basename(src), "文件不存在"))
            continue
        pairs.append((src, letter))

    if nonconform:
        print(f"[跳过] {len(nonconform)} 个文件名看不出是哪个字（同名规则：{glyphcut.filename_rule_hint()}）：",
              file=sys.stderr)
        for name, why in nonconform:
            print(f"    {name}  —— {why}", file=sys.stderr)

    if not pairs:
        # 提示必须"可执行"：给出两条真实出路，而不是甩一句命名规则。
        msg = ("这些图的文件名看不出是哪个字（清单在下方）。"
               "把文件名改成那个字（E.png / 拆.png / 7.png），或在「字符」框里填上它再点「拆分并应用」。")
        write_summary(summary, "ERR", msg, [], {}, _letter_counts(builtin_glyph_root()),
                      nonconform=nonconform)
        print("[错误] " + msg, file=sys.stderr)
        return 3

    root = user_glyph_root()
    staging = os.path.join(root, "_staging")
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    results: list[dict] = []
    failed_letters: list[str] = []
    warns: list[str] = []

    # 同一个字符可能有多个源文件（E.png + E (1).png + E(2).png 都是"E"的素材）。
    # 以前是同一个字符目录被反复 cut_sheet，而后一次会清空前一次的结果，
    # 安装阶段就找不到 _staging/E（真机踩到 FileNotFoundError）。现在按字符分组、
    # 每个源拆到独立临时目录，再按顺序合并成一套。
    groups: dict[str, list[str]] = {}
    for src, letter in pairs:
        groups.setdefault(letter, []).append(src)

    parts_dir = os.path.join(staging, "_parts")
    os.makedirs(parts_dir, exist_ok=True)

    def natkey(name: str):
        """E_2.png 排在 E_10.png 前面（纯字符串排序会反过来）。"""
        digits = "".join(ch for ch in name if ch.isdigit())
        return (int(digits) if digits else 0, name)

    for letter, srcs in groups.items():
        d = dir_name_for(letter)
        final = os.path.join(staging, d)
        os.makedirs(final, exist_ok=True)
        agg_files: list[str] = []
        agg_items: list[dict] = []
        agg_rejects: list[dict] = []
        comps = grp = splits = 0
        for k, src in enumerate(srcs):
            print(f"[拆字] {os.path.basename(src)} → {letter}" + (f"（第 {k + 1}/{len(srcs)} 张）" if len(srcs) > 1 else ""))
            tmp = os.path.join(parts_dir, f"{k:02d}")
            try:
                r = glyphcut.cut_sheet(src, letter, tmp)
            except glyphcut.GlyphCutError as e:
                msg = str(e)
                write_summary(summary, "ERR", msg, [], {}, _letter_counts(builtin_glyph_root()))
                print(f"[错误] {msg}", file=sys.stderr)
                shutil.rmtree(staging, ignore_errors=True)
                return 3
            rep, meta = r["report"], r["meta"]
            print(f"      连通域 {rep['components_kept']}(+{len(rep['tiny_dropped'])}) → 归组 {rep['groups']}"
                  f" → 拆分 {len(rep['splits'])} → 候选 {rep['candidates']}"
                  f" → 通过 {rep['accepted']} / 剔除 {len(rep['rejected'])}")
            comps += rep["components_kept"]
            grp += rep["groups"]
            splits += len(rep["splits"])
            agg_rejects += [{"bbox": rj["bbox"], "reason": rj["reason"]} for rj in rep["rejected"]]
            fs = sorted((f for f in os.listdir(tmp) if f.endswith(".png") and f.startswith(letter + "_")), key=natkey)
            agg_files += [os.path.join(tmp, f) for f in fs]
            agg_items += meta["items"]          # 与 fs 同序（01,02,…）

        # 合并到该字符的最终目录，重排编号（跨源连续）
        items_final: list[dict] = []
        for i, src_path in enumerate(agg_files, 1):
            name = f"{letter}_{i:02d}.png"
            shutil.copy2(src_path, os.path.join(final, name))
            base = agg_items[i - 1] if i - 1 < len(agg_items) else {}
            items_final.append({"file": name, "w": base.get("w", 0), "h": base.get("h", 0),
                                "bars": base.get("bars", 0)})

        # 装之前自检：重新从合并后的 PNG 算（不看构建期结论）
        ver = glyphcut.verify_dir(letter, final)
        print(f"      合并 {len(srcs)} 张 → {len(items_final)} 个字" +
              (f"；复核 {ver['passed']}/{ver['total']}" if ver.get("expected_bars") else ""))
        results.append({
            "letter": letter,
            "accepted": len(items_final),
            "rejected": len(agg_rejects),
            "comps": comps,
            "groups": grp,
            "splits": splits,
            "items": items_final,
            "rejects": agg_rejects,
            "verify_passed": ver.get("passed", -1),
            "verify_failed": ver.get("failed", -1),
        })
        # 硬失败只有两种：一个都没通过像素校验，或复核（上横/宽高/粘连）不达标。
        # 数量**不作为**拒绝理由——任意字符、任意张数都能用，少了只是提示。
        if not items_final:
            failed_letters.append(f"{letter}（一个都没通过像素校验：{agg_rejects[0]['reason'] if agg_rejects else '—'}）")
        elif ver.get("expected_bars") and ver.get("failed", 0) > 0:
            failed_letters.append(f"{letter}（复核 {ver['failed']} 个不合格：{ver['failures'][0]['why']}）")
        else:
            base_n = _builtin_count(letter)
            if len(items_final) < 3:
                warns.append(f"{letter}：只有 {len(items_final)} 个样本，贴图时会重复用这几个字形"
                             + (f"（内置有 {base_n} 个）" if base_n else ""))
            elif base_n and len(items_final) < (base_n + 1) // 2:
                warns.append(f"{letter}：拆出 {len(items_final)} 个，比内置的 {base_n} 个少，字形变化会变少")

    # failed_letters 里记的是"这个字符硬失败"，其余字符照常安装（不再整批回滚）。
    failed_chars = {s.split("（")[0] for s in failed_letters}
    good = [r for r in results if r["letter"] not in failed_chars]

    if not good:
        msg = "素材不合格，已保留原默认字形：" + "；".join(failed_letters)
        write_summary(summary, "FAIL", msg, results, {}, _letter_counts(builtin_glyph_root()),
                      nonconform=nonconform, warns=warns)
        print("[失败] " + msg, file=sys.stderr)
        shutil.rmtree(staging, ignore_errors=True)
        return 2

    # 安装：只替换本次成功拆出的字符，其它字符保留原状
    os.makedirs(root, exist_ok=True)
    for r in good:
        L = r["letter"]
        dst = os.path.join(root, dir_name_for(L))
        shutil.rmtree(dst, ignore_errors=True)
        shutil.move(os.path.join(staging, dir_name_for(L)), dst)
    shutil.rmtree(staging, ignore_errors=True)

    active = _letter_counts(root)
    builtin = _letter_counts(builtin_glyph_root())
    msg = "已应用：" + "、".join(f"{r['letter']}×{r['accepted']}" for r in good)
    if failed_letters:
        msg += "；未应用（保留原默认）：" + "；".join(failed_letters)
    if nonconform:
        msg += f"；{len(nonconform)} 个文件名看不出是哪个字，已跳过"
    verdict = "PART" if failed_letters else "OK"
    write_summary(summary, verdict, msg, results, active, builtin,
                  nonconform=nonconform, warns=warns)
    print(("[部分] " if failed_letters else "[完成] ") + msg + "；存放于 " + root)
    return 1 if failed_letters else 0


if __name__ == "__main__":
    sys.exit(main())
