#!/usr/bin/env python3
"""结构校验命令行（不含图像分析）。

用法: python3 tools/check.py --out out/2026-12-06_1530
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import check as check_mod   # noqa: E402
from src import paths               # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", default="layout.json")
    ap.add_argument("--answers", default="answer.json")
    ap.add_argument("--out", default=None, help="本次运行的输出目录（默认指向最新一次）")
    args = ap.parse_args()

    out_dir = args.out or paths.latest_run_dir(ROOT)
    if not out_dir:
        print("找不到任何输出目录，先跑 tools/compose.py", file=sys.stderr)
        return 2
    if not os.path.isabs(out_dir):
        out_dir = os.path.join(ROOT, out_dir)

    placement_path = os.path.join(out_dir, "placement.json")
    if not os.path.isfile(placement_path):
        print(f"缺少 {placement_path}", file=sys.stderr)
        return 2

    try:
        report = check_mod.run(os.path.join(ROOT, args.layout),
                               os.path.join(ROOT, args.answers),
                               placement_path)
    except check_mod.CheckError:
        return 1

    path = os.path.join(out_dir, "verification.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[报告] {os.path.abspath(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
