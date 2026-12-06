#!/usr/bin/env bash
# render_pages.sh —— 把 PDF 渲染成逐页 PNG（默认 400 DPI，A4 → 3308×4678）
#
# 用法: ./tools/render_pages.sh sample.pdf [输出目录] [DPI]
set -euo pipefail

PDF="${1:?用法: $0 <试卷.pdf> [输出目录] [DPI]}"
OUT="${2:-pages}"
DPI="${3:-400}"

[[ -f "$PDF" ]] || { echo "PDF 不存在: $PDF" >&2; exit 1; }
mkdir -p "$OUT"
pdftoppm -r "$DPI" -png "$PDF" "$OUT/page"
echo "完成：$(ls -1 "$OUT"/page-*.png | wc -l) 页 @ ${DPI}DPI → $OUT"
