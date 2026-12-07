"""LLM 调用层：整个项目里唯一会「说话」的地方。

设计原则：
1. **只在这一层出现模型调用**。上层（route / assemble）不要直接碰 HTTP，
   这样换供应商、换模型、加缓存、加预算限制，都只改这一个文件。
2. **key 只从环境变量或 .env 读**，不进代码、不进日志、不进报错信息。
3. **失败要显式**。超时、限流、返回不是 JSON，都必须抛错让人看见，
   不许返回一段「大概是这样」的文本冒充结构。
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"


def _load_env() -> dict:
    env = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    # 真实环境变量优先于 .env
    for k in ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE", "DEEPSEEK_MODEL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def config() -> dict:
    env = _load_env()
    return {
        "key": env.get("DEEPSEEK_API_KEY", ""),
        "base": env.get("DEEPSEEK_BASE", "https://api.deepseek.com").rstrip("/"),
        "model": env.get("DEEPSEEK_MODEL", "deepseek-chat"),
    }


def available() -> bool:
    return bool(config()["key"])


def chat(messages: list[dict], temperature: float = 0.2,
         max_tokens: int = 8000, timeout: int = 300) -> str:
    """一次对话调用，返回纯文本。"""
    cfg = config()
    if not cfg["key"]:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY（请写在项目根 .env）")

    payload = json.dumps({
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        f"{cfg['base']}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg['key']}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:400]
        raise RuntimeError(f"HTTP {e.code}：{detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"网络不可达：{e.reason}") from e

    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"返回结构异常：{str(body)[:300]}") from e


def chat_json(messages: list[dict], **kw) -> dict:
    """要求模型只输出 JSON，并把它解析出来。

    模型经常加 ```json 围栏或前后解释，这里剥掉；剥完还不合法就直接报错，
    不做「猜它想说什么」的容错——那会把错误藏起来。
    """
    text = chat(messages, **kw)
    return extract_json(text)


def extract_json(text: str) -> dict:
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"返回中没有 JSON：{text[:200]}")
    cand = t[start:end + 1]
    try:
        return json.loads(cand)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON 解析失败：{e}；原文片段：{cand[:200]}") from e
