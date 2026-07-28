"""LLM client via Anthropic-compatible endpoint (Volcengine Ark /coding).

Uses the Anthropic SDK against an Anthropic Messages API base_url.
Default config targets Volcengine Ark's /api/coding proxy serving glm-5.2.
"""

from __future__ import annotations

import json
import re
import yaml
from pathlib import Path
from anthropic import Anthropic

_CONFIG_LOCAL = Path(__file__).parent / "config.local.yaml"
_CONFIG_PATH = Path(__file__).parent / "config.yaml"


def _load_config() -> dict:
    path = _CONFIG_LOCAL if _CONFIG_LOCAL.exists() else _CONFIG_PATH
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def get_client() -> Anthropic:
    cfg = _load_config()["llm"]
    return Anthropic(api_key=cfg["api_key"], base_url=cfg["base_url"])


def chat(
    prompt: str,
    *,
    system: str = "你是一个专业的AI求职助手。",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    response_format: dict | None = None,
) -> str:
    cfg = _load_config()["llm"]
    client = get_client()

    kwargs: dict = {
        "model": model or cfg["model"],
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature if temperature is not None else cfg["temperature"],
        "max_tokens": max_tokens or cfg["max_tokens"],
    }
    # glm-5.2 defaults to extended thinking; disable unless config opts in.
    thinking = cfg.get("thinking", "disabled")
    if thinking == "disabled":
        kwargs["thinking"] = {"type": "disabled"}

    resp = client.messages.create(**kwargs)
    # Response may contain ThinkingBlock + TextBlock; keep only text-bearing blocks.
    texts = []
    for block in resp.content:
        text = getattr(block, "text", None)
        if text:
            texts.append(text)
    content = "".join(texts)
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    return content


def chat_json(prompt: str, *, system: str = "你是一个专业的AI求职助手。回复必须是合法JSON，不要包含任何其他内容。") -> dict:
    text = chat(prompt, system=system)
    text = _extract_json(text)
    return json.loads(text)


def _extract_json(text: str) -> str:
    """Strip think tags, markdown fences, and other noise to extract pure JSON."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = text.strip()
    if "```" in text:
        lines = text.split("\n")
        inside = False
        json_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("```"):
                inside = not inside
                continue
            if inside:
                json_lines.append(line)
        if json_lines:
            text = "\n".join(json_lines)
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end != -1:
        text = text[brace_start : brace_end + 1]
    return text.strip()
