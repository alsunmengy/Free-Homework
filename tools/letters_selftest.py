#!/usr/bin/env python3
"""letters_selftest.py —— 字母集合的两项自检

1) 兜底容错：把字形库复制成"只有 A~D"的临时目录，用原 answer.json（不含 E/F）跑一遍，
   必须成功 —— 证明 E/F 目录缺失不影响 A~D 的产出。
2) 全字母：把若干题改成答案是 E / F（含一题易错项=E），跑一遍完整合成 + 结构校验，
   必须六个字母 A~F 全部出现在贴图记录里，且每张图的编号都在该字母实际张数之内。

产物写进独立目录（默认 out/<日期_时分>/letters-test/），不覆盖正式成品；全程零模型调用。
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
from src import check as check_mod       # noqa: E402
from src import compose as compose_mod   # noqa: E402
from src import glyphs as glyphs_mod     # noqa: E402
from src import paths                    # noqa: E402

QUIET = lambda *_a, **_k: None   # noqa: E731

# 兜底测试用的"基础字母"（不含兜底字母 E/F）；不是生产逻辑里的字母集合
BASE_LETTERS = "ABCD"


def _count(pool_root: str, letter: str) -> int:
    return len(glyphs_mod.scan(pool_root, required={letter}).files[letter])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="输出目录；不给则新建 out/<日期_时分>/")
    ap.add_argument("--glyphs", default=os.path.join(ROOT, "Answer"))
    args = ap.parse_args()

    run_dir = os.path.abspath(args.out) if args.out else paths.new_run_dir(ROOT)
    base = answers_mod.load(os.path.join(ROOT, "answer.json"))
    layout = json.load(open(os.path.join(ROOT, "layout.json"), encoding="utf-8"))
    pages = os.path.join(ROOT, "pages")
    on_disk = [glyphs_mod.char_from_dir(d) for d in glyphs_mod.available_letters(args.glyphs)]
    on_disk = [c for c in on_disk if c]
    print("磁盘上的字母目录:", " ".join(on_disk))
    for L in on_disk:
        print(f"   {L} = {_count(args.glyphs, L)} 张")

    failures: list[str] = []

    # ---------- 1) 兜底缺失容错：只放 A~D 的字形库 ----------
    d34 = os.path.join(run_dir, "glyphs-abcd-only")
    shutil.rmtree(d34, ignore_errors=True)
    os.makedirs(d34)
    # 这里故意只用 A~D 搭"残缺字形库"，模拟 E/F 目录缺失的兜底场景
    for L in BASE_LETTERS:
        if os.path.isdir(os.path.join(args.glyphs, L)):
            os.symlink(os.path.join(args.glyphs, L), os.path.join(d34, L))
    out1 = os.path.join(run_dir, "fallback-missing-test")
    shutil.rmtree(out1, ignore_errors=True)
    try:
        p1 = compose_mod.run(layout, base, pages, out1, d34, 400, 2026, log=QUIET)
        ok1 = p1["totals"]["questions_covered"] == p1["totals"]["questions"]
        print(f"[1] 只有 A~D 的字形库跑原答案：覆盖 {p1['totals']['questions_covered']}/"
              f"{p1['totals']['questions']}  {'✓' if ok1 else '✗'}")
        if not ok1:
            failures.append("兜底缺失容错：覆盖不全")
    except Exception as e:
        print(f"[1] 只有 A~D 的字形库跑原答案：失败 ✗ {e}")
        failures.append(f"兜底缺失容错失败：{e}")

    # ---------- 2) 全字母：让 A~F 都真的被用到 ----------
    need = [L for L in on_disk if L in set("ABCDEF")]
    missing_letters = [L for L in "ABCDEF" if L not in on_disk]
    if missing_letters:
        print(f"[2] 跳过：磁盘缺字母 {''.join(missing_letters)}，无法做全字母验证")
        return 1 if failures else 0

    data = json.loads(json.dumps(base))   # deep copy
    keys = sorted(data["questions"])
    picks = keys[:len(need)]              # 取前 6 道题
    for key, letter in zip(picks, need):
        rec = data["questions"][key]
        rec["correct"] = letter           # 该题正确答案就用这个字母
        rec["easy_wrong"] = False
        rec["wrong_answer"] = None
        rec["answer"] = letter
        rec["multi"] = False
    # 再造一道"易错项=E"的题，验证易错分支也支持新字母
    easy_key = keys[len(need)] if len(keys) > len(need) else None
    if easy_key:
        rec = data["questions"][easy_key]
        rec["correct"] = "A" if "A" != "E" else "B"
        rec["easy_wrong"] = True
        rec["wrong_answer"] = "E"
        rec["error_rate"] = 0.9
        rec["answer"] = "E"
        rec["multi"] = False

    tmp_answer = os.path.join(run_dir, "answer-letters.json")
    answers_mod.save(tmp_answer, data)
    out2 = os.path.join(run_dir, "letters-test")
    shutil.rmtree(out2, ignore_errors=True)
    try:
        p2 = compose_mod.run(layout, data, pages, out2, args.glyphs, 400, 2026, log=QUIET)
    except Exception as e:
        print(f"[2] 全字母合成失败 ✗ {e}")
        return 1

    used = {}
    for st in p2["stickers"]:
        used.setdefault(st["letter"], []).append(st["image"])
    print("[2] 全字母合成结果：")
    for L in "ABCDEF":
        files = used.get(L, [])
        ok = bool(files)
        print(f"   {L}: {len(files)} 张贴纸  {files[:2]}{' ✓' if ok else ' ✗ 没用到'}")
        if not ok:
            failures.append(f"全字母：{L} 没有被贴出")

    # 结构校验也跑一遍（覆盖/语义/取值/LLM 次数）
    try:
        rep = check_mod.run(os.path.join(ROOT, "layout.json"), tmp_answer,
                            os.path.join(out2, "placement.json"), log=QUIET)
        print(f"[2] 结构校验：{rep['questions_covered']}/{rep['layout_questions']} 覆盖，"
              f"failures={len(rep['failures'])}  {'✓' if not rep['failures'] else '✗'}")
        if rep["failures"]:
            failures.extend(rep["failures"])
    except Exception as e:
        print(f"[2] 结构校验失败 ✗ {e}")
        failures.append(str(e))

    if failures:
        print("\n✗ 自检未通过：")
        for f in failures:
            print("   -", f)
        return 1
    print("\n✓ 两项自检通过：E/F 缺失时不影响 A~D；A~F 全部可用且校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
