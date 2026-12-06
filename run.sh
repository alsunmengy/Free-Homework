#!/usr/bin/env bash
# run.sh —— 一条命令跑完：PDF → 题号坐标 → 400dpi 页面 → LLM 答案 → 贴图 → 结构校验
#
# LLM 只在第 3 步调用一次（整卷一次批量请求）；第 4、5 步纯脚本，零模型调用。
#
# 用法:
#   cp config.example.json config.local.json   # 填 provider/base_url/model/api_key_env
#   export HOMEWORK_LLM_API_KEY='xxx'          # 或写进 .env（两者都不入库）
#   ./run.sh sample.pdf
#   ./run.sh sample.pdf --seed 2026            # 固定 seed，可复现
#   ./run.sh sample.pdf --dpi 300              # 换 DPI
#   ./run.sh sample.pdf --skip-llm             # 复用已有 answer.json（不花模型额度）
#   ./run.sh sample.pdf --run-id 2026-12-06_1530   # 指定输出目录名
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

PDF="${1:?用法: $0 <试卷.pdf> [--seed N] [--dpi N] [--skip-llm] [--run-id 名字]}"
shift || true

SEED=""
DPI=""
SKIP_LLM=0
RUN_ID=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --seed)   SEED="${2:?缺参数}"; shift 2 ;;
    --dpi)    DPI="${2:?缺参数}"; shift 2 ;;
    --run-id) RUN_ID="${2:?缺参数}"; shift 2 ;;
    --skip-llm) SKIP_LLM=1; shift ;;
    *) echo "未知参数: $1" >&2; exit 1 ;;
  esac
done

[[ -f "$PDF" ]] || { echo "PDF 不存在: $PDF" >&2; exit 1; }
if [[ -z "$DPI" ]]; then
  DPI="$(python3 -c 'import json,os,sys
for n in ("config.local.json","config.json"):
    if os.path.isfile(n):
        print(json.load(open(n)).get("dpi",400)); break
else: print(400)' 2>/dev/null || echo 400)"
fi

if [[ -n "$RUN_ID" ]]; then
  OUT_DIR="$HERE/out/$RUN_ID"
  mkdir -p "$OUT_DIR"
else
  OUT_DIR="$(python3 -c 'import sys;sys.path.insert(0,".");from src import paths;print(paths.new_run_dir("."))')"
fi
echo "本次输出目录：$OUT_DIR"

echo "== 1/5 题号坐标（PDF 文本层）=="
python3 tools/pdf_layout.py "$PDF" -o layout.json

echo "== 2/5 渲染 ${DPI}dpi 页面 =="
./tools/render_pages.sh "$PDF" pages "$DPI"

if [[ $SKIP_LLM -eq 1 ]]; then
  echo "== 3/5 跳过 LLM，复用 answer.json（0 次模型调用）=="
  [[ -f answer.json ]] || { echo "没有 answer.json，不能 --skip-llm" >&2; exit 1; }
else
  echo "== 3/5 真调 LLM 生成 answer.json（整卷 1 次调用）=="
  python3 tools/generate_answers.py --pdf "$PDF" --layout layout.json -o answer.json --out-dir "$OUT_DIR"
fi

echo "== 4/5 贴手写答案（纯脚本，0 次模型调用）=="
if [[ -n "$SEED" ]]; then
  python3 tools/compose.py --dpi "$DPI" --seed "$SEED" --out "$OUT_DIR"
else
  python3 tools/compose.py --dpi "$DPI" --out "$OUT_DIR"
fi

echo "== 5/5 结构校验（不含图像分析）=="
python3 tools/check.py --out "$OUT_DIR"

echo
echo "成品目录：$OUT_DIR"
ls -1 "$OUT_DIR" | sed 's/^/  /'
