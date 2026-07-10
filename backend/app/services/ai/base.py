"""Common adapter interface every AI provider implements (spec §11)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class AIProviderError(Exception):
    """Base class. `retryable` steers fallback/retry decisions."""
    def __init__(self, message: str, *, retryable: bool = True, code: str = "provider_error"):
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class AIRateLimitError(AIProviderError):
    def __init__(self, message: str = "rate limited", retry_after: float | None = None):
        super().__init__(message, retryable=True, code="rate_limited")
        self.retry_after = retry_after


class AITimeoutError(AIProviderError):
    def __init__(self, message: str = "request timed out"):
        super().__init__(message, retryable=True, code="timeout")


class AIAuthError(AIProviderError):
    def __init__(self, message: str = "authentication failed"):
        super().__init__(message, retryable=False, code="auth_failed")


class AIInvalidResponseError(AIProviderError):
    def __init__(self, message: str = "invalid provider response"):
        super().__init__(message, retryable=True, code="invalid_response")


@dataclass
class CompletionRequest:
    system_prompt: str
    user_prompt: str
    model: str
    max_tokens: int = 2048
    temperature: float = 0.7
    top_p: float = 0.9
    json_mode: bool = False
    timeout_seconds: int = 120
    images_base64: list[str] = field(default_factory=list)  # vision models
    extra_params: dict = field(default_factory=dict)


@dataclass
class CompletionResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    latency_ms: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ProviderAdapter(ABC):
    """Sync adapters (they run inside Celery workers)."""

    def __init__(self, base_url: str | None, api_key: str | None):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key

    @abstractmethod
    def complete(self, request: CompletionRequest) -> CompletionResult: ...

    @abstractmethod
    def health_check(self) -> tuple[bool, str]:
        """Returns (healthy, detail)."""
