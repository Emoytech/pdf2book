"""Optional OpenAI-compatible LLM cleanup pass (off by default).

Strictly repairs broken headings, code fences, and obvious extraction artifacts
without rewriting, summarizing, or altering the author's prose.
"""

from __future__ import annotations

import httpx

from .config import LLMConfig

SYSTEM_PROMPT = (
    "You are a faithful Markdown typesetting fixer for technical books extracted from PDF.\n"
    "Rules:\n"
    "1. Do NOT rewrite, summarize, paraphrase, omit, or add any prose.\n"
    "2. Fix broken heading levels (#, ##, ###) and obvious line-wrap breaks inside paragraphs.\n"
    "3. Wrap code listings in properly fenced Markdown code blocks with the right language tag when clear.\n"
    "4. Preserve image links (![...](...)) and tables verbatim unless their formatting is broken.\n"
    "5. Output ONLY the cleaned Markdown with no preamble or commentary."
)


def cleanup_markdown(markdown: str, config: LLMConfig) -> str:
    if not config.enabled or not markdown.strip():
        return markdown

    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    url = f"{config.base_url}/chat/completions"
    payload = {
        "model": config.model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": markdown},
        ],
    }

    with httpx.Client(timeout=120.0) as client:
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    cleaned = data["choices"][0]["message"]["content"]
    return cleaned.strip() + "\n" if cleaned and cleaned.strip() else markdown
