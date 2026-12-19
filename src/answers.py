"""answer.json 的读写与语义。

这份文件是**模型答案的中间产物**：生成阶段写它，贴图阶段只读它，
不再回头问模型、也不自己猜答案。

结构（键位按页分，多篇同卷同题号各自独立）：

{
  "source": "sample.pdf",
  "generated_at": "2026-12-06T11:12:33+08:00",
  "provider": "local-openai-compatible",
  "model": "deepseek/deepseek-flash",
  "page_size": [595.3, 841.9],
  "rules": "每题必答；错误率 > 0.75 视为易错题，贴易错项；否则贴正确答案",
  "questions": {
    "p1-41": {
      "page": 1,
      "number": "41",
      "correct": "B",          // 正确答案（多选写成 "A B C"）
      "multi": false,          // 是否多选（解析与贴图都保留这条分支）
      "easy_wrong": false,     // 是否易错题
      "wrong_answer": null,    // 易错项；易错题必须有
      "error_rate": 0.12,      // 错误率 0~1
      "answer": "B"            // 最终要贴的答案：易错题=wrong_answer，否则=correct
    }
  }
}

三条铁律（用户明确要求）：
1. 每道题都必须有答案，不存在"留空"；缺一条就报错，不许静默跳过。
2. 易错题贴的是**易错项**，非易错题贴的是**正确答案**。
3. 阈值 0.75：error_rate > 0.75 一律按易错题处理；此时必须给出 wrong_answer，
   否则报错（不替模型瞎编一个"易错项"）。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re

# 合法选项：**任意单个可见字符**（大写/小写/数字/希腊/中文都行），不做字符白名单。
# 具体哪些字符"有素材"由 src/glyphs.py 运行时按磁盘目录判断 —— 有目录就能用。
# 这行的作用只剩"挡掉空白和控制符"，不再枚举字符集。
def is_valid_option(ch: str) -> bool:
    return len(ch) == 1 and ch.isprintable() and not ch.isspace()

EASY_WRONG_THRESHOLD = 0.75

# 答题位置类型（模型逐题自选；anchor 由提示词里约定）
ANCHOR_TYPES = ("answer_area", "brackets", "underline", "number_before")
ANCHOR_ALIASES = {
    "答题区": "answer_area", "作答区": "answer_area", "答题处": "answer_area",
    "answer area": "answer_area", "answerarea": "answer_area",
    "括号": "brackets", "bracket": "brackets",
    "横线": "underline", "下划线": "underline", "line": "underline",
    "题号前": "number_before", "题号前面": "number_before",
    "numberbefore": "number_before",
}


def normalize_anchor(raw, layout_q: dict, key: str, warnings: list[str]) -> str | None:
    """模型为这道题选的答题位置（让模型每次自己决定用哪个位置）。

    非法取值、或者这个题目上并不存在该位置（layout 的 anchors 里没有）→ 忽略并警告，
    贴图阶段会退回用户在界面里设的优先级顺序。
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    low = s.lower()
    val = ANCHOR_ALIASES.get(s) or ANCHOR_ALIASES.get(low) or low
    if val not in ANCHOR_TYPES:
        warnings.append(f"{key}: 模型给的 anchor={raw!r} 不是合法答题位置，已忽略（按用户优先级）")
        return None
    if val != "number_before" and not (layout_q.get("anchors") or {}).get(val):
        warnings.append(f"{key}: 模型选了 anchor={val}，但本题没有检测到该位置，已忽略（按用户优先级）")
        return None
    return val


class AnswerError(Exception):
    pass


def normalize_letters(raw: object, field_name: str, key: str) -> list[str]:
    """把 "A B C" / "ABC" / ["A","B"] / "a,b" 统一成 ['A','B','C']。

    多选是正式支持的规格（未来会出现），所以这里不是"兼容垃圾数据"，是正经分支。
    """
    if isinstance(raw, (list, tuple)):
        parts = [str(x) for x in raw]
    elif isinstance(raw, str):
        parts = re.split(r"[\s,，、/]+", raw.strip())
    else:
        raise AnswerError(f"{key}: {field_name} 应该是字符串或数组，实际是 {type(raw).__name__}")

    letters: list[str] = []
    for part in parts:
        for ch in part:
            if not ch.strip():
                continue
            # 不做字符白名单：只要不是空白/控制符就接受（大小写区别保留，'a' 与 'A' 是两种字形）
            if not is_valid_option(ch):
                raise AnswerError(f"{key}: {field_name} 里出现非法选项 {ch!r}（需要单个可见字符）")
            if ch in letters:
                raise AnswerError(f"{key}: {field_name} 里选项重复（{ch}）")
            letters.append(ch)
    if not letters:
        raise AnswerError(f"{key}: {field_name} 为空")
    return letters


def join_letters(letters: list[str]) -> str:
    return " ".join(letters)


def build_records(layout: dict, model_items: list[dict], config, warnings: list[str],
                  llm_meta: dict | None = None) -> dict:
    """把模型返回的逐题记录，和 layout 里的题号对齐，生成最终 answer.json 结构。

    model_items: [{"page":1,"number":"41","correct":"B","easy_wrong":false,
                   "wrong_answer":null,"error_rate":0.12}, …]
    llm_meta: 本次生成阶段的调用元信息（次数、提示词哈希、模型等），原样写进 answer.json，
              供贴图阶段和校验阶段核对"整轮只调了一次模型"。
    """
    by_key: dict[str, dict] = {}
    for item in model_items:
        try:
            page = int(item.get("page"))
            number = str(item.get("number") or item.get("num") or "").strip().rstrip(".．")
        except (TypeError, ValueError):
            raise AnswerError(f"模型返回的记录缺 page/number：{item}")
        by_key[f"p{page}-{number}"] = item

    questions: dict[str, dict] = {}
    missing: list[str] = []

    for q in layout["questions"]:
        key = q["key"]
        item = by_key.get(key)
        if item is None:
            missing.append(key)
            continue

        correct = normalize_letters(item.get("correct"), "correct", key)
        rate_raw = item.get("error_rate")
        try:
            error_rate = float(rate_raw)
        except (TypeError, ValueError):
            raise AnswerError(f"{key}: error_rate 不是数字（{rate_raw!r}）")
        if not (0.0 <= error_rate <= 1.0):
            raise AnswerError(f"{key}: error_rate 应在 0~1 之间，实际 {error_rate}")

        model_flag = bool(item.get("easy_wrong"))
        # 语义对齐：阈值 0.75 与模型判断取"或"，两者任一成立就算易错题
        easy_wrong = model_flag or error_rate > EASY_WRONG_THRESHOLD

        wrong_raw = item.get("wrong_answer")
        wrong: list[str] | None = None
        if wrong_raw:
            wrong = normalize_letters(wrong_raw, "wrong_answer", key)

        if easy_wrong and wrong is None:
            raise AnswerError(
                f"{key}: 被判定为易错题（easy_wrong={model_flag}, error_rate={error_rate}），"
                f"但模型没给 wrong_answer。\n"
                f"  这道题必须有易错项才能贴，不能替你猜；请重跑生成阶段或手工补这一条。"
            )
        if easy_wrong and wrong == correct:
            # 易错项和正确答案一样等于没贴易错项，直接报错
            raise AnswerError(f"{key}: wrong_answer 和 correct 相同（{join_letters(correct)}），这是无效的易错项")

        effective = wrong if easy_wrong else correct
        anchor = normalize_anchor(item.get("anchor"), q, key, warnings)

        questions[key] = {
            "page": q["page"],
            "number": q["num"],
            "correct": join_letters(correct),
            "multi": len(correct) > 1,
            "easy_wrong": easy_wrong,
            "wrong_answer": join_letters(wrong) if wrong else None,
            "error_rate": round(error_rate, 4),
            "answer": join_letters(effective),
            "anchor": anchor,
        }

    if missing:
        raise AnswerError(
            f"模型漏答了 {len(missing)} 道题，而每题都必须贴答案：\n  " + ", ".join(missing) +
            "\n  重跑生成阶段（模型偶尔会漏项），或检查 layout.json 与提示词里的题号是否一致。"
        )

    extra = sorted(set(by_key) - {q["key"] for q in layout["questions"]})
    if extra:
        warnings.append(f"模型多答了 {len(extra)} 条不在卷面上的题号，已忽略：{', '.join(extra[:10])}")

    return {
        "source": layout.get("source", ""),
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider": config.provider,
        "model": config.model,
        "page_size": layout.get("page_size"),
        "rules": "每题必答；error_rate > 0.75 视为易错题并贴易错项，否则贴正确答案；多选按字母逐个拼贴",
        "llm": llm_meta or {},
        "questions": questions,
    }


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError as e:
        raise AnswerError(f"找不到 {path}，先跑生成阶段（tools/generate_answers.py）") from e
    except json.JSONDecodeError as e:
        raise AnswerError(f"{path} 不是合法 JSON：第 {e.lineno} 行 — {e.msg}") from e

    qs = data.get("questions")
    if not isinstance(qs, dict) or not qs:
        raise AnswerError(f"{path} 缺少 questions 对象（应为 {{\"p<页>-<题号>\": {{...}}}}）")
    return data


def save(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def effective_letters(record: dict) -> list[str]:
    """贴图阶段唯一取答案入口：直接读 answer 字段（生成阶段已经算好）。"""
    return normalize_letters(record.get("answer"), "answer", "?")


def stats(data: dict) -> dict:
    qs = data["questions"]
    easy = [k for k, v in qs.items() if v.get("easy_wrong")]
    multi = [k for k, v in qs.items() if v.get("multi")]
    return {
        "total": len(qs),
        "easy_wrong": len(easy),
        "easy_wrong_keys": sorted(easy),
        "multi": len(multi),
        "multi_keys": sorted(multi),
        "avg_error_rate": round(sum(v.get("error_rate", 0) for v in qs.values()) / len(qs), 4) if qs else 0,
    }
