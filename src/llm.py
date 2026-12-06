"""真实 chat/completions 调用。

只用标准库 urllib，不引第三方 HTTP 库。要点：
- 每次调用都把「请求要点 + 响应要点」写进 evidence，供汇报时当证据（不含 key）。
- 任何失败（网络、HTTP 状态、JSON 结构）都抛异常并带上可读原因，不吞掉、不造假。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .config import Config


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    content: str
    evidence: dict = field(default_factory=dict)


def chat(config: Config, system_prompt: str, user_content: str, api_key: str) -> LLMResult:
    url = config.base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": config.model,
        "temperature": config.temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        **config.extra_headers,
    }
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")

    evidence: dict = {
        "provider": config.provider,
        "model": config.model,
        "url": url,
        "request_bytes": len(body),
        "system_prompt_chars": len(system_prompt),
        "user_content_chars": len(user_content),
        "temperature": config.temperature,
        "api_key_env": config.api_key_env,
        "api_key_present": True,          # 只记"有/没有"，绝不记值
        "headers": sorted(k for k in headers if k.lower() != "authorization"),
    }

    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=config.timeout_s) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:500]
        evidence.update({"http_status": e.code, "error_body": detail, "elapsed_s": round(time.time() - started, 2)})
        raise LLMError(f"LLM 返回 HTTP {e.code}：{detail}") from e
    except urllib.error.URLError as e:
        evidence.update({"error": str(e.reason), "elapsed_s": round(time.time() - started, 2)})
        raise LLMError(
            f"连不上 {url}：{e.reason}\n"
            "  检查 base_url 是否正确、网络/代理是否通、服务是否在跑。"
        ) from e

    evidence.update({"http_status": status, "elapsed_s": round(time.time() - started, 2)})

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        evidence.update({"raw_head": raw[:300]})
        raise LLMError(f"LLM 响应不是 JSON：{raw[:300]}") from e

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        evidence.update({"raw_head": raw[:300]})
        raise LLMError(f"LLM 响应里没有 choices：{raw[:300]}")
    message = choices[0].get("message") or {}
    content = message.get("content") or ""

    evidence.update({
        "response_id": data.get("id"),
        "response_model": data.get("model"),
        "usage": data.get("usage"),
        "finish_reason": choices[0].get("finish_reason"),
        "content_chars": len(content),
    })
    if not content.strip():
        raise LLMError("LLM 返回了空内容（content 为空）")

    return LLMResult(content=content, evidence=evidence)
