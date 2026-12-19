#!/usr/bin/env python3
"""生成阶段：PDF → 真调 chat/completions（**整轮只调 1 次**）→ answer.json

用法:
  export HOMEWORK_LLM_API_KEY='xxx'            # 变量名由 config 的 api_key_env 决定
  python3 tools/generate_answers.py --pdf sample.pdf
  python3 tools/generate_answers.py --pdf sample.pdf --out-dir out/2026-12-06_1530

设计要点（用户明确要求）：
1. **只有本脚本会调用模型**，而且是一次批量调用（题目清单 + 全文一起发），
   不是"每题一次 HTTP"。解析、校验、重跑都不再问模型——全部本地规则。
2. 提示词**不做哈希断言**：哈希在运行时计算并记录进 answer.json 的 llm 字段，
   提示词改了只更新记录值，不会失败。`--prompt-hash` 可覆盖记录值（脚本固定版本时用）。
3. 无 key / 配置不全 → 明确报错退出并列出缺哪一项，绝不用假数据糊过去。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import answers as answers_mod    # noqa: E402
from src import config as config_mod      # noqa: E402
from src import llm as llm_mod            # noqa: E402
from src import paths                     # noqa: E402
from src import pdfio                     # noqa: E402


def pdf_text(pdf: str) -> str:
    """整卷文本。有 poppler 用 pdftotext -layout（原有行为），没有就用 PyMuPDF。"""
    if pdfio.has_poppler():
        try:
            r = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", check=True)
        except FileNotFoundError:
            sys.exit("缺少 pdftotext（poppler-utils）")
        except subprocess.CalledProcessError as e:
            sys.exit(f"pdftotext 失败：{(e.stderr or '').strip()[:300]}")
        return r.stdout
    try:
        return pdfio.page_text(pdf)
    except pdfio.PDFError as e:
        sys.exit(f"读取 PDF 文本失败：{e}")


def extract_json(text: str) -> dict:
    """模型偶尔会用 ```json 包起来，剥离后再解析；不"猜"内容，解析失败就报错。"""
    cleaned = re.sub(r"^```(?:json)?\s*", "", text.strip())
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise answers_mod.AnswerError(f"模型输出里找不到 JSON 对象：{text[:300]}")
    body = cleaned[start:end + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise answers_mod.AnswerError(
            f"模型输出的 JSON 解析失败（第 {e.lineno} 行第 {e.colno} 列：{e.msg}）\n片段：{body[:400]}"
        ) from e


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--layout", default="layout.json")
    ap.add_argument("-o", "--out", default="answer.json")
    ap.add_argument("--config", default=None, help="默认依次找 config.local.json / config.json")
    ap.add_argument("--out-dir", default=None,
                    help="本次运行的输出目录；不给则新建 out/<日期_时分>/")
    ap.add_argument("--model", help="临时覆盖 config 里的 model")
    ap.add_argument("--prompt-hash", default=None,
                    help="覆盖记录用的提示词哈希（默认运行时计算，仅记录、不作断言）")
    args = ap.parse_args()

    # ---- 1. 配置（缺项就报错退出，逐条列出）----
    try:
        cfg = config_mod.load_config(args.config, ROOT)
        if args.model:
            cfg.model = args.model
        prompt, prompt_path, prompt_hash = config_mod.load_prompt(cfg, ROOT)
    except config_mod.ConfigError as e:
        print(f"[配置错误] {e}", file=sys.stderr)
        return 2
    recorded_hash = args.prompt_hash or prompt_hash
    hash_source = "override" if args.prompt_hash else "runtime"

    # ---- 2. 输出目录（按日期隔离，历史产物不互相覆盖）----
    out_dir = os.path.abspath(args.out_dir) if args.out_dir else paths.new_run_dir(ROOT)
    os.makedirs(out_dir, exist_ok=True)

    # ---- 3. 版面（题号清单，按页分）----
    layout_path = args.layout if os.path.isabs(args.layout) else os.path.join(ROOT, args.layout)
    if not os.path.isfile(layout_path):
        print(f"[布局] {layout_path} 不存在，先跑 tools/pdf_layout.py", file=sys.stderr)
        return 2
    layout = json.load(open(layout_path, encoding="utf-8"))
    per_page: dict[int, list[str]] = {}
    for q in layout["questions"]:
        per_page.setdefault(q["page"], []).append(q["num"])

    listing = "\n".join(f"p{page}: {', '.join(nums)}" for page, nums in sorted(per_page.items()))
    kind_cn = {"answer_area": "答题区", "brackets": "括号", "underline": "横线", "number_before": "题号前"}
    anchor_lines = []
    for q in layout["questions"]:
        items = q.get("anchors") or []
        got = False
        if isinstance(items, list):
            for a in items:
                if not isinstance(a, dict):
                    continue
                loc = a.get("loc")
                k = a.get("kind")
                if isinstance(loc, (list, tuple)) and len(loc) == 2 and k in kind_cn:
                    anchor_lines.append(f"- {q['key']} → [{int(loc[0])},{int(loc[1])}] {kind_cn[k]}")
                    got = True
        if not got:
            anchor_lines.append(f"- {q['key']} → 无可用位置（anchor 填「位置待确认」）")
    anchor_table = "\n".join(anchor_lines)
    text = pdf_text(args.pdf)
    user_content = (
        "题目清单（必须逐条作答，题号与页以这里为准；同一题号出现在不同页要分别作答）：\n"
        f"{listing}\n\n"
        f"共 {len(layout['questions'])} 道题。\n\n"
        "每题可用答题位置（anchor 直接回填这里的 [行,列] 坐标，只能从该题列出的坐标里原样选；都没列就填「位置待确认」）：\n"
        f"{anchor_table}\n\n"
        "试卷文本（pdftotext -layout 提取，空处用 ___ 或 ____ 表示）：\n"
        f"{text}"
    )

    print(f"[配置] {cfg.describe()}")
    print(f"[提示词] {prompt_path}  sha256={recorded_hash[:16]}…（{hash_source}）")
    print(f"[题目] {len(layout['questions'])} 题，共 {len(text)} 字符文本")
    print(f"[输出] {out_dir}")
    print(f"RUN_DIR={out_dir}")

    # ---- 4. 真调 LLM：整轮唯一一次调用（无重试、无逐题请求）----
    try:
        result = llm_mod.chat(cfg, prompt, user_content, cfg.api_key)
    except llm_mod.LLMError as e:
        print(f"[LLM 调用失败] {e}", file=sys.stderr)
        return 3

    ev = result.evidence
    print("[LLM] 第 1/1 次调用  HTTP %s  %.2fs  model=%s  usage=%s" % (
        ev.get("http_status"), ev.get("elapsed_s", 0), ev.get("response_model"), ev.get("usage")))

    evidence = {
        "llm_calls": 1,
        "request": {**ev, "prompt_sha256": recorded_hash, "prompt_sha256_source": hash_source,
                    "prompt_path": prompt_path},
        "response_head": result.content[:400],
    }
    with open(os.path.join(out_dir, "llm_evidence.json"), "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(os.path.join(out_dir, "llm_raw.txt"), "w", encoding="utf-8") as f:
        f.write(result.content)

    # ---- 5. 解析 + 对齐题号 → answer.json（纯本地规则，不再调模型）----
    warnings: list[str] = []
    llm_meta = {
        "calls": 1,
        "stage": "generate_answers.py（每题一次？否：单次批量调用）",
        "provider": cfg.provider,
        "model": cfg.model,
        "prompt_path": prompt_path,
        "prompt_sha256": recorded_hash,
        "prompt_sha256_source": hash_source,
        "http_status": ev.get("http_status"),
        "elapsed_s": ev.get("elapsed_s"),
        "usage": ev.get("usage"),
        "response_id": ev.get("response_id"),
        "temperature": cfg.temperature,
    }
    try:
        parsed = extract_json(result.content)
        items = parsed.get("answers")
        if not isinstance(items, list):
            raise answers_mod.AnswerError("模型 JSON 里缺少 answers 数组")
        data = answers_mod.build_records(layout, items, cfg, warnings, llm_meta=llm_meta)
    except answers_mod.AnswerError as e:
        print(f"[解析失败] {e}", file=sys.stderr)
        print("原始输出留档: %s" % os.path.join(out_dir, "llm_raw.txt"), file=sys.stderr)
        return 4

    for w in warnings:
        print("[警告] " + w)
    answers_mod.save(os.path.join(ROOT, args.out), data)

    st = answers_mod.stats(data)
    print(f"[写出] {args.out}：{st['total']} 题，易错题 {st['easy_wrong']} 道"
          f"（{', '.join(st['easy_wrong_keys'][:10]) or '无'}），多选 {st['multi']} 道，"
          f"平均错误率 {st['avg_error_rate']:.2f}")
    print("[LLM 总计] 本轮调用 1 次（贴图阶段 0 次，纯脚本）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
