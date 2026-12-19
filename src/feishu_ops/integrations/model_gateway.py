import asyncio
import json
from typing import Any

import httpx

from feishu_ops.config import Settings


class ModelOutputError(ValueError):
    """Raised when a model response cannot be decoded as JSON."""


class RetryableModelError(RuntimeError):
    """Raised after retryable model failures are exhausted."""


class ModelGateway:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        retry_backoff_seconds: float | None = None,
    ) -> None:
        self.settings = settings
        self.timeout = timeout if timeout is not None else settings.model_timeout_seconds
        self.max_retries = max_retries if max_retries is not None else settings.model_max_retries
        self.retry_backoff_seconds = (
            retry_backoff_seconds
            if retry_backoff_seconds is not None
            else settings.model_retry_backoff_seconds
        )
        self.client = client or httpx.AsyncClient(timeout=self.timeout)
        self.base_url = settings.model_base_url.rstrip("/")

    async def generate_json(
        self,
        prompt: str,
        image_uri: str | None,
        schema: dict[str, Any],
        model: str | None = None,
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if image_uri:
            content.append({"type": "image_url", "image_url": {"url": image_uri}})
        payload = {
            "model": model or self.settings.model_name,
            "messages": [
                {"role": "system", "content": "Return only a valid JSON object."},
                {"role": "user", "content": content},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        headers = {"Content-Type": "application/json"}
        if self.settings.model_api_key:
            headers["Authorization"] = f"Bearer {self.settings.model_api_key}"

        for attempt in range(self.max_retries + 1):
            try:
                response = await self.client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                return self._decode_json(response.json())
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt >= self.max_retries:
                    raise RetryableModelError("model request retries exhausted") from exc
                await self._wait_before_retry(attempt)
            except httpx.HTTPStatusError as exc:
                if not self._is_retryable_status(exc.response.status_code):
                    raise
                if attempt >= self.max_retries:
                    raise RetryableModelError("model request retries exhausted") from exc
                await self._wait_before_retry(attempt)
        raise RetryableModelError("model request retries exhausted")

    async def _wait_before_retry(self, attempt: int) -> None:
        delay = self.retry_backoff_seconds * (2**attempt)
        delay = min(delay, 30)
        if delay > 0:
            await asyncio.sleep(delay)

    @staticmethod
    def _is_retryable_status(status_code: int) -> bool:
        return status_code in {408, 425, 429} or status_code >= 500

    @staticmethod
    def _decode_json(response: dict[str, Any]) -> dict[str, Any]:
        try:
            content = response["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content)
            if isinstance(content, str):
                content = content.strip()
                if content.startswith("```"):
                    content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
                decoded = json.loads(content)
            else:
                decoded = content
            if not isinstance(decoded, dict):
                raise TypeError("model JSON must be an object")
            return decoded
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ModelOutputError("model response is not valid JSON object") from exc
