#!/usr/bin/env python3
"""GUI 后端入口：一条命令跑完全流程，并向 GUI 汇报结构化进度。

给 Windows 的 FreeHomework.exe 调用（也可以直接在命令行用）。
输出协议（写 stdout，UTF-8，行首标记，GUI 用它画进度条）：

  @@STEP|当前步|总步数|说明
  @@PROGRESS|0-100
  @@RUN_DIR|本次输出目录（绝对路径）
  @@DONE|成品目录（绝对路径）
  @@ERROR|错误信息

普通日志行原样输出，GUI 显示在日志面板里。

流程与 run.sh 完全一致（5 步），区别只有两点：
1. 不依赖 bash / poppler —— 渲染页面用 src/pdfio（poppler 或 PyMuPDF）。
2. layout.json / answer.json 写进**本次输出目录**，不污染程序目录。

LLM 仍然只在第 3 步调用一次；第 1/2/4/5 步零模型调用。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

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

from src import glyphs  # noqa: E402
from src import pdfio  # noqa: E402
from src import paths  # noqa: E402

TOTAL = 5


def say(msg: str) -> None:
    print(msg, flush=True)


def step(idx: int, text: str) -> None:
    print(f"@@STEP|{idx}|{TOTAL}|{text}", flush=True)
    print(f"== {idx}/{TOTAL} {text}", flush=True)


def progress(pct: int) -> None:
    print(f"@@PROGRESS|{max(0, min(100, int(pct)))}", flush=True)


def run_child(args: list[str], env: dict | None = None) -> int:
    """跑一个 tools/*.py 子进程，把它的输出原样转发（同时保留 @@ 行）。

    注意：子进程必须显式给 PYTHONIOENCODING=utf-8。
    中文 Windows 的控制台默认 GBK，脚本里打印 "✓" 这类字符会直接
    UnicodeEncodeError 把校验步骤打挂（已在真机上踩到）。
    """
    if env is None:
        env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    cmd = [sys.executable, "-u"] + args
    say("$ " + " ".join(os.path.basename(a) if i == 1 else a for i, a in enumerate(cmd)))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=ROOT, env=env, text=True, encoding="utf-8", errors="replace")
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line if line.endswith("\n") else line + "\n")
        sys.stdout.flush()
    return proc.wait()


def _user_glyph_root() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "FreeHomework", "glyphs")


def resolve_glyph_root() -> tuple[str, str]:
    """决定这次贴图用哪套字形。返回 (root, 说明)。

    - 用户目录里没有字形 → 用包内 Answer/（默认）
    - 有 → 在 %APPDATA%\FreeHomework\glyphs_merged 里做一份"用户覆盖 + 默认补齐"的合并集，
      这样用户只换 E/F 也能跑，其它字母仍用内置的。
    合并集是纯拷贝，不含任何用户隐私写入。
    """
    builtin = os.path.join(ROOT, "Answer")
    user = _user_glyph_root()
    if not os.path.isdir(user):
        return builtin, "包内默认字形"
    # 任意单字符目录都算（7 / a / 中 / Ω 与 A~F 同等对待），不再有任何字母白名单
    letters = [d for d in sorted(os.listdir(user))
               if glyphs.char_from_dir(d) and os.path.isdir(os.path.join(user, d))]
    if not letters:
        return builtin, "包内默认字形"
    merged = os.path.join(os.path.dirname(user), "glyphs_merged")
    shutil.rmtree(merged, ignore_errors=True)
    os.makedirs(merged, exist_ok=True)
    if os.path.isdir(builtin):
        for d in sorted(os.listdir(builtin)):
            src = os.path.join(builtin, d)
            if glyphs.char_from_dir(d) and os.path.isdir(src):
                shutil.copytree(src, os.path.join(merged, d))
    for d in letters:
        dst = os.path.join(merged, d)
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(os.path.join(user, d), dst)
    return merged, "用户自定义字形（%s）+ 内置补齐" % "、".join(
        (glyphs.char_from_dir(d) or d) for d in letters)


def main() -> int:
    ap = argparse.ArgumentParser(description="Free-Homework 全流程（GUI 后端）")
    ap.add_argument("--pdf", required=True, help="试卷 PDF（必须有文本层）")
    ap.add_argument("--out-root", default=None, help="输出根目录；默认 <程序目录>/out")
    ap.add_argument("--run-id", default=None, help="指定本次输出目录名（默认日期_时分，自动去重）")
    ap.add_argument("--dpi", type=int, default=None, help="渲染 DPI；默认读 config，再退 400")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（可复现）")
    ap.add_argument("--config", default=None, help="配置文件路径")
    ap.add_argument("--skip-llm", action="store_true", help="复用 --answers 指定的 answer.json，不调模型")
    ap.add_argument("--answers", default=None, help="--skip-llm 时要复用的 answer.json")
    ap.add_argument("--anchor-priority", default=None,
                    help="答题位置优先级（逗号分隔）；默认读 gui.json 的 anchorPriority，再退 answer_area,brackets,underline,number_before")
    args = ap.parse_args()

    t0 = time.time()
    pdf = os.path.abspath(args.pdf)
    if not os.path.isfile(pdf):
        print(f"@@ERROR|PDF 不存在: {pdf}", flush=True)
        return 1
    if not pdf.lower().endswith(".pdf"):
        print(f"@@ERROR|只接受 .pdf 文件: {os.path.basename(pdf)}", flush=True)
        return 1

    out_root = os.path.abspath(args.out_root) if args.out_root else os.path.join(ROOT, "out")
    if args.run_id:
        run_dir = os.path.join(out_root, args.run_id)
        os.makedirs(run_dir, exist_ok=True)
    else:
        run_dir = os.path.normpath(paths.new_run_dir(out_root, out_root="."))
    say(f"本次输出目录：{run_dir}")
    print(f"@@RUN_DIR|{run_dir}", flush=True)
    progress(2)

    # ---- 1/5 题号坐标 ----
    step(1, "读取题号坐标（PDF 文本层）")
    say(f"[后端] PDF 解析：{pdfio.backend()}")
    rc = run_child([os.path.join(HERE, "pdf_layout.py"), pdf, "-o", os.path.join(run_dir, "layout.json")])
    if rc != 0:
        print("@@ERROR|读取题号坐标失败（PDF 可能没有文本层，扫描件需先 OCR）", flush=True)
        return rc
    progress(15)

    # ---- 2/5 渲染页面 ----
    dpi = args.dpi
    if not dpi:
        dpi = 400
        for name in ("config.local.json", "config.json"):
            p = os.path.join(ROOT, name) if not args.config else args.config
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        dpi = int(json.load(f).get("dpi", 400))
                except Exception:
                    pass
                break
    step(2, f"渲染 {dpi} DPI 页面")
    pages_dir = os.path.join(run_dir, "pages-src")
    try:
        rendered = pdfio.render(pdf, pages_dir, dpi)
    except pdfio.PDFError as e:
        print(f"@@ERROR|渲染页面失败：{e}", flush=True)
        return 2
    say(f"[渲染] {len(rendered)} 页 → {pages_dir}")
    progress(40)

    # ---- 3/5 答案 ----
    answer_path = os.path.join(run_dir, "answer.json")
    if args.skip_llm:
        step(3, "复用已有 answer.json（0 次模型调用）")
        src = args.answers or os.path.join(ROOT, "answer.json")
        if not os.path.isfile(src):
            print(f"@@ERROR|--skip-llm 需要一份 answer.json，找不到：{src}", flush=True)
            return 3
        shutil.copyfile(src, answer_path)
        say(f"[复用] {src} → {answer_path}")
    else:
        step(3, "生成答案（整卷 1 次模型调用）")
        cmd = [os.path.join(HERE, "generate_answers.py"), "--pdf", pdf,
               "--layout", os.path.join(run_dir, "layout.json"),
               "-o", answer_path, "--out-dir", run_dir]
        if args.config:
            cmd += ["--config", args.config]
        rc = run_child(cmd)
        if rc != 0:
            print("@@ERROR|生成答案失败，详见上方日志", flush=True)
            return rc
    progress(65)

    # ---- 4/5 贴手写答案（纯脚本）----
    step(4, "贴手写答案（纯脚本，0 次模型调用）")
    glyph_root, glyph_src = resolve_glyph_root()
    say(f"[字形] 使用：{glyph_src} → {glyph_root}")
    cmd = [os.path.join(HERE, "compose.py"),
           "--layout", os.path.join(run_dir, "layout.json"),
           "--answers", answer_path,
           "--pages", pages_dir,
           "--out", run_dir,
           "--glyphs", glyph_root,
           "--dpi", str(dpi)]
    if args.seed is not None:
        cmd += ["--seed", str(args.seed)]
    # 字符偏移量（界面的「字符偏移…」菜单保存的文件）；不存在就用全部 0
    offsets_path = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                                "FreeHomework", "glyph_offsets.json")
    if os.path.isfile(offsets_path):
        cmd += ["--glyph-offsets", offsets_path]
    # 答题位置优先级：显式参数 > gui.json 的 anchorPriority > 默认（答题区→括号→横线→题号前）
    prio = args.anchor_priority
    if not prio:
        try:
            gui_json = os.path.join(os.path.dirname(offsets_path), "gui.json")
            with open(gui_json, encoding="utf-8") as f:
                val = json.load(f).get("anchorPriority")
            if isinstance(val, list) and val:
                prio = ",".join(str(x) for x in val)
        except Exception:
            prio = None
    if prio:
        cmd += ["--anchor-priority", prio]
        say(f"[答题位置] 优先级：{prio}")
    rc = run_child(cmd)
    if rc != 0:
        print("@@ERROR|贴图失败，详见上方日志", flush=True)
        return rc
    progress(88)

    # ---- 5/5 结构校验 ----
    step(5, "结构校验")
    rc = run_child([os.path.join(HERE, "check.py"),
                    "--layout", os.path.join(run_dir, "layout.json"),
                    "--answers", answer_path,
                    "--out", run_dir])
    if rc != 0:
        print("@@ERROR|结构校验未通过，详见上方日志", flush=True)
        return rc
    progress(100)

    say("")
    say(f"成品目录：{run_dir}")
    print(f"@@DONE|{run_dir}", flush=True)
    say(f"总耗时 {time.time() - t0:.1f}s；模型调用：{'0（跳过了 LLM）' if args.skip_llm else '1（只在写答案时）'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
