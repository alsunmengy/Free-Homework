"""结构性校验（**不含任何图像分析/视觉判定**）。

只检查"逻辑与数值"层面的事实：
  A. 覆盖：answer.json 的题数 == 卷面题数；placement 里每题至少 1 张贴纸（无空题）
  B. 语义：每题贴出的字母序列 == answer 字段；易错题 == wrong_answer 且 ≠ correct；
     普通题 == correct
  C. 取值：角度 ∈ [-4, 6]；缩放 ∈ [0.8, 1.2]；图片编号 ∈ 1..该字母实际张数
  D. 规则：易错题必须给出 wrong_answer，且 wrong_answer != correct
  E. 成本：整轮 LLM 调用次数（应只在生成阶段发生 1 次，贴图阶段 0 次）

不读像素、不做 OCR、不比对图像相似度，也不需要人眼确认。
"""
from __future__ import annotations

import json
import os
import re


class CheckError(Exception):
    pass


def run(layout_path: str, answer_path: str, placement_path: str, log=print) -> dict:
    layout = json.load(open(layout_path, encoding="utf-8"))
    answer_data = json.load(open(answer_path, encoding="utf-8"))
    placement = json.load(open(placement_path, encoding="utf-8"))

    questions = {q["key"]: q for q in layout["questions"]}
    records = answer_data["questions"]
    counts = placement.get("glyph_counts") or {}
    failures: list[str] = []

    # ---- A. 覆盖 ----
    missing_records = sorted(set(questions) - set(records))
    if missing_records:
        failures.append(f"answer.json 缺 {len(missing_records)} 道题：{', '.join(missing_records)}")

    by_key: dict[str, list[dict]] = {}
    for st in placement["stickers"]:
        by_key.setdefault(st["key"], []).append(st)

    uncovered = sorted(set(questions) - set(by_key))
    if uncovered:
        failures.append(f"有 {len(uncovered)} 道题没贴图（留空）：{', '.join(uncovered)}")

    # ---- B/C/D. 逐题结构与取值 ----
    details = []
    checked = 0
    for key, q in sorted(questions.items()):
        stickers = by_key.get(key, [])
        rec = records.get(key)
        if not stickers or rec is None:
            continue

        got = " ".join(s["letter"] for s in sorted(stickers, key=lambda s: s["x"]))
        want = rec["answer"]
        if got != want:
            failures.append(f"{key}: 贴出 {got!r} 但 answer 应为 {want!r}")

        if rec.get("easy_wrong"):
            if not rec.get("wrong_answer"):
                failures.append(f"{key}: 标了易错题却没有 wrong_answer")
            elif rec["wrong_answer"] == rec.get("correct"):
                failures.append(f"{key}: 易错项与正确答案相同（{rec['wrong_answer']}），无效")
            if got != rec.get("wrong_answer"):
                failures.append(f"{key}: 易错题应贴易错项 {rec.get('wrong_answer')!r}，实际 {got!r}")
        else:
            if got != rec.get("correct"):
                failures.append(f"{key}: 普通题应贴正确答案 {rec.get('correct')!r}，实际 {got!r}")

        for s in stickers:
            if not (-4.0 <= s["angle"] <= 6.0):
                failures.append(f"{key}: 旋转角 {s['angle']} 超出 -4~6")
            if not (0.8 - 1e-9 <= s["scale"] <= 1.2 + 1e-9):
                failures.append(f"{key}: 缩放 {s['scale']} 超出 0.8~1.2")
            letter = s["letter"]
            m = re.search(r"_(\d+)\.png$", s["image"])
            if not m:
                failures.append(f"{key}: 图片名 {s['image']} 不符合 <字母>_<数字>.png")
            elif letter not in counts:
                failures.append(f"{key}: 答案用到字母 {letter}，但 placement 里没有它的素材数量记录")
            elif not (1 <= int(m.group(1)) <= counts[letter]):
                failures.append(f"{key}: 用了 {s['image']}，但 {letter} 只有 {counts[letter]} 张")

        checked += 1
        details.append({
            "key": key, "got": got,
            "kind": "易错" if rec.get("easy_wrong") else "正确",
            "correct": rec.get("correct"), "wrong_answer": rec.get("wrong_answer"),
            "error_rate": rec.get("error_rate"),
        })

    # ---- E. LLM 调用次数（由生成阶段写进 answer.json 的 meta 里）----
    llm_calls = (answer_data.get("llm") or {}).get("calls")
    if llm_calls is None:
        failures.append("answer.json 缺少 llm.calls 记录，无法证明贴图阶段没有多余模型调用")
    elif llm_calls != 1:
        failures.append(f"answer.json 记录 LLM 调用 {llm_calls} 次，预期只在生成阶段调 1 次")

    report = {
        "layout_questions": len(questions),
        "answered_questions": len(records),
        "questions_covered": checked,
        "sticker_count": len(placement["stickers"]),
        "easy_wrong_questions": sum(1 for v in records.values() if v.get("easy_wrong")),
        "multi_questions": sum(1 for v in records.values() if v.get("multi")),
        "uncovered": uncovered,
        "missing_records": missing_records,
        "llm_calls": llm_calls,
        "seed": placement.get("seed"),
        "glyph_counts": counts,
        "failures": failures,
        "details": details,
        "checks": [
            "coverage: 每题都有答案且都贴了图",
            "semantics: 贴出字母 == answer 字段；易错题贴易错项、普通题贴正确项",
            "range: 角度 -4~6、缩放 0.8~1.2、图片编号在该字母实际张数内",
            "llm: 生成阶段 1 次调用，贴图阶段 0 次",
        ],
    }

    log("结构校验：%d 道题 / %d 张贴纸（seed=%s）" % (checked, len(placement["stickers"]), placement.get("seed")))
    log("  卷面题数 %d，有答案 %d，已贴 %d，易错题 %d，多选 %d，LLM 调用 %s 次"
        % (len(questions), len(records), checked, report["easy_wrong_questions"],
           report["multi_questions"], llm_calls))
    if failures:
        log("  ✗ %d 项未通过：" % len(failures))
        for f in failures:
            log("    - " + f)
        raise CheckError(f"{len(failures)} 项结构校验未通过")
    log("  ✓ 全部通过：每题都有答案且都贴了图；易错题贴易错项、普通题贴正确项；取值在范围内；贴图阶段零 LLM 调用")
    return report
