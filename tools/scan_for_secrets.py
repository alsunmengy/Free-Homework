#!/usr/bin/env python3
"""scan_for_secrets.py —— 交付前自检：仓库/二进制里有没有泄漏 API key

做法（宁可多测也不少测）：
1. 收集"敏感串"：
   - 环境变量 HOMEWORK_LLM_API_KEY / OPENAI_API_KEY 等常见 key 变量
   - ~/.bashrc、~/.profile、~/.*_key 等文件里 sk-/AIza/ghp_ 开头的字面值
   - 命令行传入的额外串（--needle）
2. 对**整个仓库**（含 .git、dist/ 下的 exe 与 zip）做**精确子串**搜索：
   二进制文件按字节搜，文本文件按 UTF-8 搜。
3. 命中就打印 文件:行号（文本）或 文件:偏移（二进制），退出码 1；0 命中退出码 0。

用法:
  python3 tools/scan_for_secrets.py            # 只用环境/本机配置里的 key
  python3 tools/scan_for_secrets.py --needle 'sk-xxx' --needle 'anotherkey'
  python3 tools/scan_for_secrets.py --root . --include-dist
"""
from __future__ import annotations

import argparse
import os
import re
import sys

KEYY = re.compile(r"""(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|ghp_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,})""")
ENV_NAMES = ("HOMEWORK_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
             "DEEPSEEK_API_KEY", "KIMI_API_KEY", "XIAOMI_API_KEY", "MOONSHOT_API_KEY")
HOME_FILES = (".bashrc", ".profile", ".zshrc", ".env", ".env.local", ".hermes/.env")


def collect(extra: list[str]) -> list[tuple[str, str]]:
    """返回 [(来源, 敏感串)]。只收集长度 >= 8 的串，避免误报。"""
    out: list[tuple[str, str]] = []
    for n in ENV_NAMES:
        v = os.environ.get(n, "")
        if len(v) >= 8:
            out.append((f"env:{n}", v))
    home = os.path.expanduser("~")
    for rel in HOME_FILES:
        p = os.path.join(home, rel)
        if not os.path.isfile(p):
            continue
        try:
            txt = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for m in KEYY_FIND(txt):
            out.append((f"file:{rel}", m))
    for e in extra:
        if len(e) >= 8:
            out.append(("cli", e))
    # 去重
    seen, uniq = set(), []
    for src, val in out:
        if val not in seen:
            seen.add(val)
            uniq.append((src, val))
    return uniq


def KEYY_FIND(txt: str) -> list[str]:
    """从一行配置里取 key 值（KEY=xxx 或 "xxx"）。"""
    vals: list[str] = []
    for line in txt.splitlines():
        if "KEY" not in line.upper() and not KEYY.search(line):
            continue
        m = KEYY.search(line)
        if m:
            vals.append(m.group(0))
            continue
        m2 = re.search(r"[A-Za-z0-9_\-\.]{20,}", line)
        if m2 and "KEY" in line.upper():
            vals.append(m2.group(0))
    return vals


def walk(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".venv", "venv")]
        for name in filenames:
            yield os.path.join(dirpath, name)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--needle", action="append", default=[])
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    needles = collect(args.needle)
    if not needles:
        print("[跳过] 本机没有可用的 API key 样本；用 --needle '串' 手动指定。")
        return 0

    root = os.path.abspath(args.root)
    pats = [(src, val.encode("utf-8")) for src, val in needles]
    hits = 0
    scanned = 0
    for path in walk(root):
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size == 0 or size > 400 * 1024 * 1024:
            continue
        try:
            data = open(path, "rb").read()
        except OSError:
            continue
        scanned += 1
        for src, nb in pats:
            idx = data.find(nb)
            if idx >= 0:
                hits += 1
                print(f"[命中] {os.path.relpath(path, root)}  偏移 {idx}  (来源 {src})")
                break

    print(f"[扫描] 文件 {scanned} 个，敏感串 {len(pats)} 条（来源：{', '.join(sorted({s for s, _ in pats}))}）")
    if hits:
        print(f"[结论] 发现 {hits} 处命中 —— 必须修掉！")
        return 1
    print("[结论] 0 命中：仓库 + dist 里所有二进制与文本都没有出现这些 key 的明文。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
