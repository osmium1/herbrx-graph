"""LiteLLM wrapper with temperature=0, disk cache, tenacity retries, and cost/latency logging."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import litellm
from pydantic import BaseModel
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"
DEFAULT_LLM_CACHE_DIR = Path("data/raw/llm_cache")


class LLMResponse(BaseModel):
    """Structured response and telemetry from an LLM call."""

    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    cached: bool = False


def load_prompt(name: str, prompts_dir: Path = PROMPTS_DIR) -> tuple[str, str]:
    """Load a versioned prompt markdown file, returning (version, body)."""
    path = prompts_dir / f"{name}.md"
    raw = path.read_text(encoding="utf-8")
    version = "0.0"
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            header, body = parts[1], parts[2].strip()
            for line in header.splitlines():
                if line.strip().startswith("version:"):
                    version = line.split(":", 1)[1].strip()
    return version, body


def prompt_cache_key(model: str, system_prompt: str, user_prompt: str) -> str:
    """Compute deterministic SHA-256 cache key for (model, prompt hash)."""
    payload = f"{model}\n---\n{system_prompt}\n---\n{user_prompt}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class LLMClient:
    """LiteLLM client enforcing temperature=0, disk caching, retries, and telemetry."""

    def __init__(
        self,
        model: str = "gpt-4o-mini",
        cache_dir: Path = DEFAULT_LLM_CACHE_DIR,
        completion_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.model = model
        self.cache_dir = cache_dir
        self._completion_fn = completion_fn

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    @retry(
        retry=retry_if_exception_type(Exception),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        reraise=True,
    )
    def _call_provider(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        json_mode: bool,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0.0,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if self._completion_fn is not None:
            return self._completion_fn(**kwargs)
        return litellm.completion(**kwargs)

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        json_mode: bool = True,
        use_cache: bool = True,
    ) -> LLMResponse:
        """Execute a temperature=0 LLM completion with disk caching and logging."""
        target_model = model or self.model
        key = prompt_cache_key(target_model, system_prompt, user_prompt)
        cache_file = self._cache_path(key)

        if use_cache and cache_file.exists():
            cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
            resp = LLMResponse.model_validate({**cached_data, "cached": True})
            logger.info(
                "llm_call model=%s cached=true tokens=%d+%d latency_ms=%.1f cost_usd=%.6f",
                resp.model,
                resp.prompt_tokens,
                resp.completion_tokens,
                resp.latency_ms,
                resp.cost_usd,
            )
            return resp

        t0 = time.perf_counter()
        raw_resp = self._call_provider(
            model=target_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            json_mode=json_mode,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0

        content = str(raw_resp.choices[0].message.content or "")
        usage = getattr(raw_resp, "usage", None)
        p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
        c_tok = int(getattr(usage, "completion_tokens", 0) or 0)

        cost_usd = 0.0
        if self._completion_fn is None:
            try:
                cost_usd = float(litellm.completion_cost(completion_response=raw_resp))
            except Exception:
                cost_usd = 0.0

        resp = LLMResponse(
            content=content,
            model=target_model,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            latency_ms=round(latency_ms, 2),
            cost_usd=round(cost_usd, 6),
            cached=False,
        )

        if use_cache:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(resp.model_dump(mode="json"), indent=2) + "\n",
                encoding="utf-8",
            )

        logger.info(
            "llm_call model=%s cached=false tokens=%d+%d latency_ms=%.1f cost_usd=%.6f",
            resp.model,
            resp.prompt_tokens,
            resp.completion_tokens,
            resp.latency_ms,
            resp.cost_usd,
        )
        return resp
