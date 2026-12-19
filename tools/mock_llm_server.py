#!/usr/bin/env python3
"""mock_llm_server.py —— 本地假 LLM 服务（测试用，**不花钱、不联网**）

为什么需要它：验证「GUI → 答案生成 → 贴图」整条链路时，如果用真模型，
每测一次就烧一次 token。这个假服务实现 OpenAI 兼容的 /v1/chat/completions，
按请求里的「题目清单」原样造出合法答案 JSON，让整条代码路径（HTTP 请求、
JSON 解析、题号对齐、易错项、多选、answer.json 落盘）都真的跑一遍。

用法:
  python3 tools/mock_llm_server.py --port 8791 --host 0.0.0.0
  # 然后在 config 里把 base_url 指向 http://<本机IP>:8791/v1，api_key 随便填

输出规则（确定性，同输入同输出）：
  correct    = A/B/C/D 轮换
  error_rate = 0.1 ~ 0.9 按题号散列
  easy_wrong = error_rate > 0.75
  wrong_answer = 与 correct 不同的字母
  每 17 道题给一个多选（"A C"），用来验证多选规格没被破坏
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIST_RE = re.compile(r"^p(\d+):\s*(.+)$", re.M)
ANCHOR_RE = re.compile(r"^-\s*p(\d+)-(\d+)\s*→\s*\[(\d+)\s*,\s*(\d+)\]", re.M)
ANCHOR_NONE_RE = re.compile(r"^-\s*p(\d+)-(\d+)\s*→\s*无可用位置", re.M)
LEtters = "ABCD"


def answers_for(prompt_blob: str) -> dict:
    listing_part = prompt_blob.split("试卷文本")[0]
    anchor_opts = {}
    for m in ANCHOR_RE.finditer(listing_part):
        page_no, num = int(m.group(1)), m.group(2)
        loc = [int(m.group(3)), int(m.group(4))]
        anchor_opts.setdefault(f"p{page_no}-{num}", []).append(loc)
    for m in ANCHOR_NONE_RE.finditer(listing_part):
        anchor_opts.setdefault(f"p{int(m.group(1))}-{m.group(2)}", [])
    items = []
    n = 0
    for m in LIST_RE.finditer(listing_part):
        page = int(m.group(1))
        for num in m.group(2).split(","):
            num = num.strip()
            if not num.isdigit():
                continue
            n += 1
            h = int(hashlib.sha256(f"{page}-{num}".encode()).hexdigest(), 16)
            correct = LEtters[h % 4]
            rate = round(0.1 + (h >> 8) % 81 / 100.0, 2)      # 0.10 ~ 0.90
            easy = rate > 0.75
            wrong = None
            if easy:
                pool = [c for c in LEtters if c != correct]
                wrong = pool[(h >> 16) % len(pool)]
            if n % 17 == 0:                                    # 多选规格
                extra = "C" if correct != "C" else "D"
                correct = correct + " " + extra
                if easy:
                    wrong = "B" if correct.split()[0] != "B" else "A"
            opts = anchor_opts.get(f"p{page}-{num}") or []
            anchor = opts[(h >> 24) % len(opts)] if opts else "位置待确认"
            items.append({"page": page, "number": num, "correct": correct,
                          "error_rate": rate, "easy_wrong": easy,
                          "wrong_answer": wrong, "anchor": anchor})
    return {"answers": items}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "mock"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            req = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            req = {}
        blob = "\n".join(str(m.get("content", "")) for m in req.get("messages", []))
        payload = answers_for(blob)
        content = json.dumps(payload, ensure_ascii=False)
        resp = {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": req.get("model") or "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": len(blob) // 4, "completion_tokens": len(content) // 4,
                      "total_tokens": (len(blob) + len(content)) // 4},
        }
        body = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8791)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"mock LLM 监听 http://{args.host}:{args.port}/v1/chat/completions", flush=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
