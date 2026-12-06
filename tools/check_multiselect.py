#!/usr/bin/env python3
"""多选分支自检：证明"多答案"规格是活的，不是写死的单答案。

做法：复制一份 answer.json，把 p3-45 改成多选 "B D"（普通题），把 p4-46 改成
多选易错题（correct "A C"、wrong_answer "B D"），然后用**同一套真实页面**跑一次贴图，
检查每题是否贴出正确数量的字母、从左到右读出顺序是否与答案一致。

注意：只是规格自检，产物写进独立的运行目录（out/<日期_时分>/multiselect-test/），
不覆盖正式成品；全程零模型调用。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import answers as answers_mod   # noqa: E402
from src import compose as compose_mod   # noqa: E402
from src import paths                    # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="输出目录；不给则新建 out/<日期_时分>/")
    args = ap.parse_args()

    layout = json.load(open(os.path.join(ROOT, "layout.json"), encoding="utf-8"))
    base = answers_mod.load(os.path.join(ROOT, "answer.json"))
    data = json.loads(json.dumps(base))   # deep copy

    multi_normal = "p3-45"
    multi_easy = "p4-46"
    data["questions"][multi_normal].update({
        "correct": "B D", "multi": True, "easy_wrong": False,
        "wrong_answer": None, "answer": "B D",
    })
    data["questions"][multi_easy].update({
        "correct": "A C", "multi": True, "easy_wrong": True,
        "wrong_answer": "B D", "error_rate": 0.85, "answer": "B D",
    })

    run_dir = os.path.abspath(args.out) if args.out else paths.new_run_dir(ROOT)
    tmp_answer = os.path.join(run_dir, "answer-multiselect.json")
    answers_mod.save(tmp_answer, data)

    out_dir = os.path.join(run_dir, "multiselect-test")
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    placement = compose_mod.run(
        layout, data,
        pages_dir=os.path.join(ROOT, "pages"),
        out_dir=out_dir,
        glyph_root=os.path.join(ROOT, "Answer"),
        dpi=400, seed=7, log=lambda *_a, **_k: None)   # 静音，只保留结论

    by_key = {}
    for st in placement["stickers"]:
        by_key.setdefault(st["key"], []).append(st)

    failures = []
    for key, want, kind in [(multi_normal, "B D", "普通多选题"),
                            (multi_easy, "B D", "易错多选题")]:
        got = " ".join(s["letter"] for s in sorted(by_key.get(key, []), key=lambda s: s["x"]))
        n = len(by_key.get(key, []))
        ok = got == want and n == 2
        print(f"  {key}（{kind}）→ 贴出 {got!r}，{n} 张贴纸  {'✓' if ok else '✗ 期望 ' + want}")
        if not ok:
            failures.append(f"{key}: 期望 {want}（2 张），实际 {got!r}（{n} 张）")

    print(f"总贴纸 {placement['totals']['stickers']}（60 题 + 2 道多选各多 1 张 = 62）")
    if failures:
        print("✗ 多选分支失败：", failures)
        return 1
    print("✓ 多选分支正常：单答案/多答案双分支都走得通，多选按字母逐张拼贴")
    return 0


if __name__ == "__main__":
    sys.exit(main())
