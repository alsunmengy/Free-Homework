"""配置加载与校验。

设计原则（用户明确要求）：
1. API key **只**从环境变量（或本地未入库的 .env）读，绝不写进 config.json、绝不进日志。
2. 缺任何一项都明确报错退出，并列出**具体缺哪一项**。
3. config.example.json 只放占位符，可安全提交到公开仓库。
4. 提示词**不做哈希断言**：哈希在运行时计算并记录，提示词改了不会导致流程失败。
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any

# 必填项：缺一个都不许跑
REQUIRED_KEYS = ("provider", "base_url", "model", "api_key_env")

DEFAULTS: dict[str, Any] = {
    "prompt_template": "prompts/answer_prompt.md",
    "temperature": 0,
    "timeout_s": 300,
    "dpi": 400,
    "extra_headers": {},
}

# 这些值属于"还没填"的占位符
PLACEHOLDERS = {
    "",
    "REPLACE_ME",
    "YOUR_MODEL",
    "YOUR_PROVIDER",
    "https://your-provider.example.com/v1",
}

# 配置文件查找顺序：显式指定 → 本地私有 → 普通配置
CONFIG_SEARCH = ("config.local.json", "config.json")
DOTENV = ".env"


class ConfigError(Exception):
    """配置不完整。消息里会逐条列出缺什么，直接给人看。"""


@dataclass
class Config:
    path: str
    provider: str
    base_url: str
    model: str
    api_key_env: str
    prompt_template: str
    temperature: float
    timeout_s: int
    dpi: int
    extra_headers: dict[str, str] = field(default_factory=dict)
    api_key: str = ""          # 运行时填入，绝不落盘
    key_source: str = ""       # "env:NAME" / ".env:NAME"

    def describe(self) -> str:
        """给日志用的安全摘要：不含 key。"""
        return (f"provider={self.provider} model={self.model} base_url={self.base_url} "
                f"dpi={self.dpi} key_source={self.key_source or '未取到'}")


def load_dotenv(path: str) -> dict[str, str]:
    """极简 .env 解析（KEY=VALUE，支持 # 注释与成对引号）。"""
    values: dict[str, str] = {}
    if not os.path.isfile(path):
        return values
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            if key:
                values[key] = val
    return values


def _read_json(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} 不是合法 JSON：第 {e.lineno} 行第 {e.colno} 列 — {e.msg}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path} 顶层必须是 JSON 对象")
    return data


def find_config(explicit: str | None, root: str) -> str:
    if explicit:
        if not os.path.isfile(explicit):
            raise ConfigError(f"指定的配置文件不存在: {explicit}")
        return explicit
    for name in CONFIG_SEARCH:
        path = os.path.join(root, name)
        if os.path.isfile(path):
            return path
    raise ConfigError(
        "找不到配置文件。\n"
        "  解决：cp config.example.json config.local.json   # 再填 provider / base_url / model / api_key_env\n"
        "  注：config.local.json / config.json / .env 都在 .gitignore 里，不会进仓库。"
    )


def load_config(path: str | None = None, root: str = ".") -> Config:
    cfg_path = find_config(path, root)
    raw = _read_json(cfg_path)

    missing: list[str] = []
    bad_placeholder: list[str] = []
    for key in REQUIRED_KEYS:
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            missing.append(f"{key}（必填）")
        elif value.strip() in PLACEHOLDERS or "your-provider" in value or value.strip().startswith("REPLACE_ME"):
            bad_placeholder.append(f"{key} = {value!r}")

    if missing or bad_placeholder:
        lines = []
        if missing:
            lines.append("缺少或为空：" + "、".join(missing))
        if bad_placeholder:
            lines.append("还是占位符，需要填真值：" + "、".join(bad_placeholder))
        raise ConfigError(
            f"{cfg_path} 配置不完整：\n  " + "\n  ".join(lines) +
            "\n\n需要填的字段：provider / base_url / model / api_key_env\n"
            "api_key 本身不要写进这个文件，放进 api_key_env 指定的环境变量（或 .env）。"
        )

    merged = {**DEFAULTS, **raw}
    extra_headers = merged.get("extra_headers") or {}
    if not isinstance(extra_headers, dict):
        raise ConfigError('extra_headers 必须是对象，比如 {"User-Agent": "xxx"}')

    cfg = Config(
        path=cfg_path,
        provider=str(merged["provider"]).strip(),
        base_url=str(merged["base_url"]).strip(),
        model=str(merged["model"]).strip(),
        api_key_env=str(merged["api_key_env"]).strip(),
        prompt_template=str(merged["prompt_template"]).strip(),
        temperature=float(merged["temperature"]),
        timeout_s=int(merged["timeout_s"]),
        dpi=int(merged["dpi"]),
        extra_headers={str(k): str(v) for k, v in extra_headers.items()},
    )

    # ---- 取 key：环境变量优先，其次仓库根的 .env（同样在 .gitignore 里）----
    env_val = os.environ.get(cfg.api_key_env, "").strip()
    if env_val:
        cfg.api_key, cfg.key_source = env_val, f"env:{cfg.api_key_env}"
    else:
        dot = load_dotenv(os.path.join(root, DOTENV))
        if dot.get(cfg.api_key_env, "").strip():
            cfg.api_key = dot[cfg.api_key_env].strip()
            cfg.key_source = f".env:{cfg.api_key_env}"

    if not cfg.api_key:
        raise ConfigError(
            f"取不到 API key：环境变量 {cfg.api_key_env} 未设置，{DOTENV} 里也没有这一项。\n"
            f"  export {cfg.api_key_env}='你的 key'      # 变量名来自 config 的 api_key_env\n"
            f"  或写进 {os.path.join(root, DOTENV)}：{cfg.api_key_env}=你的key\n"
            f"（{DOTENV} 与 config.local.json 都在 .gitignore 里，不会进仓库）"
        )
    return cfg


def load_prompt(config: Config, root: str) -> tuple[str, str, str]:
    """返回 (提示词全文, 提示词路径, 运行时算出的 sha256)。

    **不做哈希断言**：提示词随时可改，改了只影响记录下来的值，不会让流程失败。
    """
    text = config.prompt_template
    if "\n" in text:                     # config 里内联的多行提示词
        return text, "<inline>", hashlib.sha256(text.encode("utf-8")).hexdigest()
    path = text if os.path.isabs(text) else os.path.join(root, text)
    try:
        with open(path, encoding="utf-8") as f:
            body = f.read()
    except FileNotFoundError as e:
        raise ConfigError(f"找不到提示词模板 {path}（config.prompt_template = {text}）") from e
    return body, path, hashlib.sha256(body.encode("utf-8")).hexdigest()
