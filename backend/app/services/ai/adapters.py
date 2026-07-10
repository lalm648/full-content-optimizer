"""Concrete provider adapters.

OpenAICompatibleAdapter covers: OpenAI, Azure OpenAI, Ollama (/v1), vLLM,
llama.cpp server, LM Studio, Together, Groq, HF TGI's OpenAI route — anything
speaking the /chat/completions dialect. Dedicated adapters exist for the
HF Inference API and Anthropic. Google Gemini uses its OpenAI-compatible route.
"""
from __future__ import annotations

import time

import httpx

from app.services.ai.base import (
    AIAuthError,
    AIInvalidResponseError,
    AIProviderError,
    AIRateLimitError,
    AITimeoutError,
    CompletionRequest,
    CompletionResult,
    ProviderAdapter,
)


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code == 429:
        retry_after = response.headers.get("retry-after")
        raise AIRateLimitError(retry_after=float(retry_after) if retry_after else None)
    if response.status_code in (401, 403):
        raise AIAuthError(f"HTTP {response.status_code}: {response.text[:200]}")
    if response.status_code >= 500:
        raise AIProviderError(f"HTTP {response.status_code}: {response.text[:200]}")
    if response.status_code >= 400:
        raise AIProviderError(
            f"HTTP {response.status_code}: {response.text[:300]}", retryable=False,
            code="bad_request",
        )


class OpenAICompatibleAdapter(ProviderAdapter):
    chat_path = "/chat/completions"

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def complete(self, request: CompletionRequest) -> CompletionResult:
        messages: list[dict] = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        if request.images_base64:
            content: list[dict] = [{"type": "text", "text": request.user_prompt}]
            for img in request.images_base64:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{img}"},
                })
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": request.user_prompt})

        payload: dict = {
            "model": request.model,
            "messages": messages,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "top_p": request.top_p,
            **request.extra_params,
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.monotonic()
        try:
            response = httpx.post(
                f"{self.base_url}{self.chat_path}",
                json=payload,
                headers=self._headers(),
                timeout=request.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise AITimeoutError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError(f"connection error: {exc}") from exc
        _raise_for_status(response)

        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
        except (KeyError, IndexError, ValueError) as exc:
            raise AIInvalidResponseError(f"unexpected response shape: {response.text[:300]}") from exc

        return CompletionResult(
            text=text,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            model=data.get("model", request.model),
            latency_ms=(time.monotonic() - started) * 1000,
        )

    def health_check(self) -> tuple[bool, str]:
        try:
            response = httpx.get(
                f"{self.base_url}/models", headers=self._headers(), timeout=10
            )
            if response.status_code < 400:
                return True, "ok"
            return False, f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            return False, str(exc)


class AnthropicAdapter(ProviderAdapter):
    API_VERSION = "2023-06-01"

    def complete(self, request: CompletionRequest) -> CompletionResult:
        content: list[dict] | str
        if request.images_base64:
            content = [{"type": "text", "text": request.user_prompt}]
            for img in request.images_base64:
                content.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/jpeg", "data": img},
                })
        else:
            content = request.user_prompt

        payload = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "top_p": request.top_p,
            "system": request.system_prompt or "",
            "messages": [{"role": "user", "content": content}],
            **request.extra_params,
        }
        started = time.monotonic()
        try:
            response = httpx.post(
                f"{self.base_url or 'https://api.anthropic.com'}/v1/messages",
                json=payload,
                headers={
                    "x-api-key": self.api_key or "",
                    "anthropic-version": self.API_VERSION,
                    "Content-Type": "application/json",
                },
                timeout=request.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise AITimeoutError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError(f"connection error: {exc}") from exc
        _raise_for_status(response)

        try:
            data = response.json()
            text = "".join(
                block.get("text", "") for block in data.get("content", [])
                if block.get("type") == "text"
            )
            usage = data.get("usage") or {}
        except ValueError as exc:
            raise AIInvalidResponseError(response.text[:300]) from exc

        return CompletionResult(
            text=text,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            model=data.get("model", request.model),
            latency_ms=(time.monotonic() - started) * 1000,
        )

    def health_check(self) -> tuple[bool, str]:
        try:
            response = httpx.post(
                f"{self.base_url or 'https://api.anthropic.com'}/v1/messages",
                json={"model": "claude-haiku-4-5-20251001", "max_tokens": 1,
                      "messages": [{"role": "user", "content": "ping"}]},
                headers={"x-api-key": self.api_key or "",
                         "anthropic-version": self.API_VERSION},
                timeout=15,
            )
            if response.status_code in (200, 400, 404):  # reachable + authed
                return True, "ok"
            if response.status_code in (401, 403):
                return False, "authentication failed"
            return False, f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            return False, str(exc)


class HuggingFaceInferenceAdapter(ProviderAdapter):
    """Serverless HF Inference API / dedicated endpoints (text-generation task)."""

    def complete(self, request: CompletionRequest) -> CompletionResult:
        url = self.base_url or f"https://api-inference.huggingface.co/models/{request.model}"
        prompt = (
            f"<|system|>\n{request.system_prompt}\n<|user|>\n{request.user_prompt}\n<|assistant|>\n"
            if request.system_prompt
            else request.user_prompt
        )
        payload = {
            "inputs": prompt,
            "parameters": {
                "max_new_tokens": request.max_tokens,
                "temperature": max(0.01, request.temperature),
                "top_p": request.top_p,
                "return_full_text": False,
                **request.extra_params,
            },
        }
        started = time.monotonic()
        try:
            response = httpx.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                timeout=request.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise AITimeoutError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError(f"connection error: {exc}") from exc
        if response.status_code == 503:
            raise AIRateLimitError("model is loading", retry_after=20)
        _raise_for_status(response)

        try:
            data = response.json()
            if isinstance(data, list):
                text = data[0].get("generated_text", "")
            else:
                text = data.get("generated_text", "")
        except (ValueError, AttributeError, IndexError) as exc:
            raise AIInvalidResponseError(response.text[:300]) from exc

        return CompletionResult(
            text=text, model=request.model,
            latency_ms=(time.monotonic() - started) * 1000,
        )

    def health_check(self) -> tuple[bool, str]:
        try:
            url = self.base_url or "https://api-inference.huggingface.co/status"
            response = httpx.get(
                url,
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                timeout=10,
            )
            return response.status_code < 500, f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            return False, str(exc)


class TGIAdapter(OpenAICompatibleAdapter):
    """HF Text Generation Inference ≥1.4 exposes /v1/chat/completions."""


def build_adapter(kind: str, base_url: str | None, api_key: str | None) -> ProviderAdapter:
    from app.models.enums import ProviderKind

    mapping: dict[str, type[ProviderAdapter]] = {
        ProviderKind.OLLAMA: OpenAICompatibleAdapter,
        ProviderKind.OPENAI_COMPATIBLE: OpenAICompatibleAdapter,
        ProviderKind.VLLM: OpenAICompatibleAdapter,
        ProviderKind.LLAMACPP: OpenAICompatibleAdapter,
        ProviderKind.OPENAI: OpenAICompatibleAdapter,
        ProviderKind.AZURE_OPENAI: OpenAICompatibleAdapter,
        ProviderKind.GOOGLE_GEMINI: OpenAICompatibleAdapter,
        ProviderKind.HUGGINGFACE_TGI: TGIAdapter,
        ProviderKind.HUGGINGFACE_INFERENCE: HuggingFaceInferenceAdapter,
        ProviderKind.ANTHROPIC: AnthropicAdapter,
    }
    adapter_cls = mapping.get(kind)
    if adapter_cls is None:
        raise AIProviderError(f"unknown provider kind '{kind}'", retryable=False)
    if kind == ProviderKind.OPENAI and not base_url:
        base_url = "https://api.openai.com/v1"
    if kind == ProviderKind.GOOGLE_GEMINI and not base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    return adapter_cls(base_url, api_key)
