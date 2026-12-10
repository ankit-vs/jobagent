"""Provider-agnostic JSON-mode LLM client over plain HTTPS (stdlib only; D-23).

Adapters: Gemini (generateContent) and Mistral (chat/completions). Model names are configuration.
Only the prompt text we pass is sent; the API key is sent in a header and never logged.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("jobagent.llm")

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
MISTRAL_BASE = "https://api.mistral.ai/v1"


class LLMError(Exception):
    """Any provider/network failure. `quota` marks rate or daily-quota exhaustion."""

    def __init__(self, message: str, *, quota: bool = False, status: int | None = None):
        super().__init__(message)
        self.quota = quota
        self.status = status


@dataclass
class LLMClient:
    provider: str
    model: str
    api_key: str
    base_url: str | None = None
    min_interval: float = 7.0
    timeout: float = 60.0
    max_retries: int = 2
    _last_call: float = 0.0
    calls: int = 0

    # -- plumbing ----------------------------------------------------------------------------
    def _base(self) -> str:
        if self.base_url:
            return self.base_url.rstrip("/")
        return GEMINI_BASE if self.provider == "gemini" else MISTRAL_BASE

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.provider == "gemini":
            h["x-goog-api-key"] = self.api_key
        else:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _request(self, method: str, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        attempt = 0
        while True:
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0 and self._last_call:
                time.sleep(wait)
            self._last_call = time.monotonic()
            req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = _safe_detail(e)
                if e.code in (429, 503) and attempt < self.max_retries:
                    attempt += 1
                    delay = _retry_after(e) or min(60.0, 15.0 * attempt)
                    log.warning("llm_retry status=%s attempt=%s wait=%.0fs", e.code, attempt, delay)
                    time.sleep(delay)
                    continue
                raise LLMError(
                    f"{self.provider} HTTP {e.code}: {detail}", quota=e.code == 429, status=e.code
                ) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                raise LLMError(f"{self.provider} request failed: {e}") from None
            except json.JSONDecodeError:
                raise LLMError(f"{self.provider} returned a non-JSON response") from None

    # -- API -------------------------------------------------------------------------------------
    def generate_json(self, system: str, prompt: str) -> str:
        """Return the model's raw text (expected to be a JSON document)."""
        if not self.model:
            raise LLMError(
                "llm.model is not set. Run: agent llm models  then  agent llm set --model NAME"
            )
        self.calls += 1
        if self.provider == "gemini":
            url = f"{self._base()}/models/{self.model}:generateContent"
            body: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            }
            out = self._request("POST", url, body)
            try:
                parts = out["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts)
            except (KeyError, IndexError, TypeError):
                reason = (out.get("promptFeedback") or {}).get("blockReason") or "empty response"
                raise LLMError(f"gemini gave no answer ({reason})") from None
        if self.provider == "mistral":
            url = f"{self._base()}/chat/completions"
            body = {
                "model": self.model,
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
            }
            out = self._request("POST", url, body)
            try:
                return str(out["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError):
                raise LLMError("mistral gave no answer") from None
        raise LLMError(f"unsupported provider: {self.provider}")

    def list_models(self) -> list[str]:
        if self.provider == "gemini":
            out = self._request("GET", f"{self._base()}/models?pageSize=200")
            return sorted(
                m["name"].removeprefix("models/")
                for m in out.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])
            )
        out = self._request("GET", f"{self._base()}/models")
        return sorted(m["id"] for m in out.get("data", []))


def _safe_detail(e: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(e.read().decode("utf-8"))
        err = body.get("error", body)
        msg = err.get("message") if isinstance(err, dict) else str(err)
        return str(msg)[:300]
    except Exception:  # noqa: BLE001
        return e.reason if isinstance(e.reason, str) else "error"


def _retry_after(e: urllib.error.HTTPError) -> float | None:
    v = e.headers.get("Retry-After") if e.headers else None
    try:
        return min(90.0, float(v)) if v else None
    except ValueError:
        return None
