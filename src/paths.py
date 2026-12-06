"""输出目录规划：每次运行一个独立目录，历史产物不互相覆盖。

命名规则：out/<YYYY-MM-DD_HHMM>/
  例：out/2026-12-06_1530/
同一天多次运行靠"时分"区分；如果同一分钟里又跑了一次（脚本连跑、自动化），
自动追加 -2、-3 后缀，绝不覆盖已有目录。

所有产物都进这个目录：
  page-1.png …          逐页成品（400 DPI 可配）
  homework-filled.pdf   合成后的成品 PDF
  placement.json        每题用的图片/角度/缩放/坐标
  verification.json     结构校验报告
  preview/page-N.jpg    缩小预览（快速翻看用）
"""
from __future__ import annotations

import datetime as _dt
import os

RUN_FORMAT = "%Y-%m-%d_%H%M"


def new_run_dir(root: str, out_root: str = "out", now: _dt.datetime | None = None) -> str:
    """创建并返回一个新的输出目录（绝对路径）。"""
    stamp = (now or _dt.datetime.now()).strftime(RUN_FORMAT)
    base = os.path.join(root, out_root)
    os.makedirs(base, exist_ok=True)
    candidate = os.path.join(base, stamp)
    suffix = 2
    while os.path.exists(candidate):
        candidate = os.path.join(base, f"{stamp}-{suffix}")
        suffix += 1
    os.makedirs(candidate)
    return candidate


def latest_run_dir(root: str, out_root: str = "out") -> str | None:
    """按名字（日期+时分，天然可排序）取最近一次的输出目录。"""
    base = os.path.join(root, out_root)
    if not os.path.isdir(base):
        return None
    names = [n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))]
    if not names:
        return None
    return os.path.join(base, sorted(names)[-1])
