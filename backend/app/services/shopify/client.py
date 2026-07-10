"""Shopify Admin GraphQL client with cost-aware throttling and retries."""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class ShopifyError(Exception):
    def __init__(self, message: str, *, code: str = "shopify_error", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class ShopifyAuthError(ShopifyError):
    def __init__(self, message: str = "Shopify token invalid or expired"):
        super().__init__(message, code="auth_failed", retryable=False)


class ShopifyThrottledError(ShopifyError):
    def __init__(self, message: str = "throttled"):
        super().__init__(message, code="throttled", retryable=True)


class ShopifyClient:
    def __init__(self, shop_domain: str, access_token: str, api_version: str | None = None):
        self.shop_domain = shop_domain
        self.access_token = access_token
        self.api_version = api_version or settings.shopify_api_version
        self.endpoint = f"https://{shop_domain}/admin/api/{self.api_version}/graphql.json"

    def execute(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        max_attempts: int = 5,
    ) -> dict:
        """Run a GraphQL operation. Handles 429s and THROTTLED cost errors by
        waiting for the cost bucket to restore, with exponential backoff."""
        attempt = 0
        while True:
            attempt += 1
            try:
                response = httpx.post(
                    self.endpoint,
                    json={"query": query, "variables": variables or {}},
                    headers={
                        "X-Shopify-Access-Token": self.access_token,
                        "Content-Type": "application/json",
                    },
                    timeout=60,
                )
            except httpx.HTTPError as exc:
                if attempt >= max_attempts:
                    raise ShopifyError(f"connection error: {exc}", retryable=True) from exc
                time.sleep(min(30, 2 ** attempt))
                continue

            if response.status_code in (401, 403):
                raise ShopifyAuthError()
            if response.status_code == 429:
                if attempt >= max_attempts:
                    raise ShopifyThrottledError()
                retry_after = float(response.headers.get("retry-after", 2.0))
                time.sleep(retry_after)
                continue
            if response.status_code >= 500:
                if attempt >= max_attempts:
                    raise ShopifyError(f"HTTP {response.status_code}", retryable=True)
                time.sleep(min(30, 2 ** attempt))
                continue
            if response.status_code >= 400:
                raise ShopifyError(f"HTTP {response.status_code}: {response.text[:300]}")

            data = response.json()
            errors = data.get("errors") or []
            if errors:
                if any(e.get("extensions", {}).get("code") == "THROTTLED" for e in errors):
                    wait = self._throttle_wait(data)
                    if attempt >= max_attempts:
                        raise ShopifyThrottledError()
                    logger.info("shopify_throttled", wait_seconds=wait, shop=self.shop_domain)
                    time.sleep(wait)
                    continue
                messages = "; ".join(e.get("message", "?") for e in errors)
                raise ShopifyError(f"GraphQL errors: {messages}")

            self._respect_cost(data)
            return data.get("data") or {}

    @staticmethod
    def _throttle_wait(data: dict) -> float:
        cost = (data.get("extensions") or {}).get("cost") or {}
        status = cost.get("throttleStatus") or {}
        requested = cost.get("requestedQueryCost", 100)
        available = status.get("currentlyAvailable", 0)
        restore_rate = status.get("restoreRate", 50) or 50
        return max(1.0, (requested - available) / restore_rate + 0.5)

    @staticmethod
    def _respect_cost(data: dict) -> None:
        """Preemptively pause when the cost bucket is nearly drained."""
        cost = (data.get("extensions") or {}).get("cost") or {}
        status = cost.get("throttleStatus") or {}
        available = status.get("currentlyAvailable")
        maximum = status.get("maximumAvailable")
        restore_rate = status.get("restoreRate", 50) or 50
        if available is not None and maximum and available < maximum * 0.1:
            time.sleep(min(5.0, (maximum * 0.25 - available) / restore_rate))

    def verify_connection(self) -> dict:
        data = self.execute("{ shop { name myshopifyDomain plan { displayName } } }")
        return data.get("shop") or {}
