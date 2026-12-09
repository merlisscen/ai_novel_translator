"""Lightweight OpenAI-compatible LLM API client with real-time SSE streaming & cancellation (stdlib only)."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    temperature: float = 0.4
    timeout: int = 180


@dataclass
class LLMResponse:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model: str = ""
    cancelled: bool = False


class LLMClientError(RuntimeError):
    """Raised when an API call fails."""


def _build_request(cfg: LLMConfig, system_prompt: str, user_text: str, stream: bool) -> urllib.request.Request:
    base = cfg.base_url.strip().rstrip("/")
    if not base:
        raise LLMClientError("Не указан Base URL API.")
    if not cfg.model.strip():
        raise LLMClientError("Не указана модель API.")

    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"

    payload: dict = {
        "model": cfg.model.strip(),
        "temperature": float(cfg.temperature),
        "stream": stream,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
        "User-Agent": "AI-Novel-Translator/15.0",
    }
    if cfg.api_key.strip():
        headers["Authorization"] = f"Bearer {cfg.api_key.strip()}"

    return urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )


def call_chat_completion(
    cfg: LLMConfig,
    system_prompt: str,
    user_text: str,
) -> LLMResponse:
    """Send a standard non-streaming chat completion request."""
    req = _build_request(cfg, system_prompt, user_text, stream=False)
    try:
        with urllib.request.urlopen(req, timeout=int(cfg.timeout)) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise LLMClientError(f"HTTP {exc.code}: {err_body or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise LLMClientError(f"Ошибка сети: {exc.reason}") from exc
    except TimeoutError as exc:
        raise LLMClientError("Превышено время ожидания ответа от API.") from exc
    except Exception as exc:
        raise LLMClientError(f"Ошибка запроса: {exc}") from exc

    try:
        data = json.loads(body)
        choices = data.get("choices") or []
        if not choices:
            raise LLMClientError(f"API вернул пустой список choices: {body[:300]}")
        message = choices[0].get("message") or {}
        content = message.get("content", "")
        usage = data.get("usage") or {}
        return LLMResponse(
            content=content,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            model=data.get("model", cfg.model),
        )
    except LLMClientError:
        raise
    except Exception as exc:
        raise LLMClientError(f"Некорректный JSON-ответ API: {exc}") from exc


def stream_chat_completion(
    cfg: LLMConfig,
    system_prompt: str,
    user_text: str,
    *,
    on_chunk: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> LLMResponse:
    """Stream SSE chat completion chunks in real time, with safe cancellation & JSON fallback."""
    req = _build_request(cfg, system_prompt, user_text, stream=True)
    chunks: list[str] = []
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model_used = cfg.model

    try:
        with urllib.request.urlopen(req, timeout=int(cfg.timeout)) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            # Some compatible endpoints ignore stream=true and return plain application/json
            if "application/json" in ctype:
                body = resp.read().decode("utf-8", errors="replace")
                data = json.loads(body)
                choices = data.get("choices") or []
                content = (choices[0].get("message") or {}).get("content", "") if choices else ""
                if content and on_chunk:
                    on_chunk(content)
                usage = data.get("usage") or {}
                return LLMResponse(
                    content=content,
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    model=data.get("model", cfg.model),
                )

            for raw_line in resp:
                if cancel_event and cancel_event.is_set():
                    return LLMResponse(
                        content="".join(chunks),
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        model=model_used,
                        cancelled=True,
                    )
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                payload_str = line[5:].strip()
                if payload_str == "[DONE]":
                    break
                try:
                    event_data = json.loads(payload_str)
                except json.JSONDecodeError:
                    continue

                if event_data.get("model"):
                    model_used = str(event_data["model"])
                usage = event_data.get("usage")
                if isinstance(usage, dict):
                    prompt_tokens = usage.get("prompt_tokens", prompt_tokens)
                    completion_tokens = usage.get("completion_tokens", completion_tokens)

                choices = event_data.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    text_piece = delta.get("content")
                    if text_piece:
                        chunks.append(text_piece)
                        if on_chunk:
                            on_chunk(text_piece)

    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise LLMClientError(f"HTTP {exc.code}: {err_body or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise LLMClientError(f"Ошибка сети: {exc.reason}") from exc
    except TimeoutError as exc:
        raise LLMClientError("Превышено время ожидания ответа от API.") from exc
    except Exception as exc:
        if cancel_event and cancel_event.is_set():
            return LLMResponse(content="".join(chunks), model=model_used, cancelled=True)
        raise LLMClientError(f"Ошибка стриминга API: {exc}") from exc

    return LLMResponse(
        content="".join(chunks),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        model=model_used,
    )
