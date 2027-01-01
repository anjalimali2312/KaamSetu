"""Provider-agnostic LLM helper.

Every agent calls `complete_json(...)`. When LLM_PROVIDER=mock, agents never call this
module: they check `is_mock()` first and use their scripted fallback instead.
"""
import base64
import json
import re

import requests

import config

TIMEOUT = 90


class LLMError(Exception):
    pass


def is_mock() -> bool:
    return config.LLM_PROVIDER == "mock"


def _image_parts(images):
    """images: list of (mime_type, raw_bytes)."""
    return [(mime, base64.b64encode(raw).decode()) for mime, raw in (images or [])]


def _post(url, payload, headers=None, params=None, timeout=TIMEOUT):
    try:
        return requests.post(url, headers=headers, params=params, json=payload, timeout=timeout)
    except requests.Timeout as exc:
        raise LLMError("LLM provider request timed out") from exc
    except requests.RequestException as exc:
        raise LLMError("LLM provider network request failed") from exc


def complete(system: str, user: str, images=None, max_tokens: int = 1800, json_mode: bool = False,
             timeout: int = TIMEOUT) -> str:
    provider = config.LLM_PROVIDER
    imgs = _image_parts(images)

    if provider == "anthropic":
        if not config.ANTHROPIC_API_KEY or not config.ANTHROPIC_MODEL:
            raise LLMError("Set ANTHROPIC_API_KEY and ANTHROPIC_MODEL in .env")
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": m, "data": d}}
            for m, d in imgs
        ]
        content.append({"type": "text", "text": user})
        r = _post(
            "https://api.anthropic.com/v1/messages",
            {
                "model": config.ANTHROPIC_MODEL,
                "max_tokens": max_tokens,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": content}],
            },
            headers={
                "x-api-key": config.ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            timeout=timeout,
        )
        _raise_for_status(r)
        return "".join(b.get("text", "") for b in r.json().get("content", []))

    if provider == "openai":
        if not config.OPENAI_API_KEY or not config.OPENAI_MODEL:
            raise LLMError("Set OPENAI_API_KEY and OPENAI_MODEL in .env")
        content = [{"type": "text", "text": user}]
        content += [
            {"type": "image_url", "image_url": {"url": f"data:{m};base64,{d}"}} for m, d in imgs
        ]
        payload = {
            "model": config.OPENAI_MODEL,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        # JSON mode stops many models wrapping the object in prose. Some compatible
        # servers reject response_format, so one retry drops it.
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        url = f"{config.OPENAI_BASE_URL.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {config.OPENAI_API_KEY}"}
        r = _post(url, payload, headers=headers, timeout=timeout)
        if json_mode and r.status_code == 400:
            payload.pop("response_format", None)
            r = _post(url, payload, headers=headers, timeout=timeout)
        _raise_for_status(r)
        return r.json()["choices"][0]["message"]["content"]

    if provider == "gemini":
        if not config.GEMINI_API_KEY or not config.GEMINI_MODEL:
            raise LLMError("Set GEMINI_API_KEY and GEMINI_MODEL in .env")
        parts = [{"text": user}]
        parts += [{"inline_data": {"mime_type": m, "data": d}} for m, d in imgs]
        gen = {"maxOutputTokens": max_tokens, "temperature": 0}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_MODEL}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen,
        }
        params = {"key": config.GEMINI_API_KEY}
        r = _post(url, payload, params=params, timeout=timeout)
        if json_mode and r.status_code == 400:
            gen.pop("responseMimeType", None)
            r = _post(url, payload, params=params, timeout=timeout)
        _raise_for_status(r)
        cands = r.json().get("candidates", [])
        if not cands:
            raise LLMError("Gemini returned no candidates")
        return "".join(p.get("text", "") for p in cands[0]["content"]["parts"])

    raise LLMError(f"Unknown or mock LLM_PROVIDER: {provider}")


def _raise_for_status(r):
    if r.status_code >= 400:
        raise LLMError(f"LLM API error {r.status_code}: {r.text[:300]}")


def extract_json(text: str):
    """Pull the first JSON object/array out of a model reply (handles code fences and trailing commas)."""
    text = (text or "").strip().lstrip("\ufeff")
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        raise LLMError("No JSON found in model reply")
    blob = text[min(starts):]
    try:
        obj, _ = json.JSONDecoder().raw_decode(blob)
        return obj
    except json.JSONDecodeError:
        repaired = re.sub(r",\s*([}\]])", r"\1", blob)
        obj, _ = json.JSONDecoder().raw_decode(repaired)
        return obj


def complete_json(system: str, user: str, images=None, max_tokens: int = 1800, timeout: int = TIMEOUT):
    """Call the model and parse a JSON reply. Retries once on a parse failure."""
    sys_prompt = (
        system
        + "\n\nReply with one JSON object only. Use double quotes. "
        "No markdown fences, no comments, no trailing commas."
    )
    last = None
    for _ in range(2):
        raw = complete(sys_prompt, user, images=images, max_tokens=max_tokens, json_mode=True, timeout=timeout)
        try:
            return extract_json(raw)
        except (LLMError, json.JSONDecodeError) as e:
            last = e
            user = user + "\n\nYour previous reply was not valid JSON. Reply with JSON only."
    raise LLMError(f"Could not parse JSON from model: {last}")
