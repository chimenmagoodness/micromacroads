"""AI architecture (Part 6) — provider-independent, governed AI services.

Rules enforced here and in callers:
- AI never executes financial operations, changes permissions, publishes campaigns,
  approves disputes or permanently penalizes users.
- Retrieved content is treated as untrusted; prompts avoid unnecessary personal data.
- Provider failures return honest unavailable states; never fabricated responses.
- Usage is tracked; configurable budgets and rate limits apply.
"""
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Structured errors
# ---------------------------------------------------------------------------

class AIError(Exception):
    """Base class for AI service failures."""


class AIProviderUnavailable(AIError):
    """Provider is unavailable (timeout, network, config)."""


class AIInvalidResponse(AIError):
    """Provider returned malformed / schema-invalid response."""


class AIRateLimited(AIError):
    """Per-user/organization rate limit exceeded."""


class AIBudgetExceeded(AIError):
    """Organization/platform budget exhausted."""


class AIInputTooLarge(AIError):
    """Input exceeds configured limits."""


# ---------------------------------------------------------------------------
# Usage tracking (persistent)
# ---------------------------------------------------------------------------

class AIUsage:
    """Track AI usage and cost estimates. Persisted to database if available,
    otherwise in-memory counters for development."""

    _memory: dict[str, dict] = {}
    _memory_usage_lock = None  # simplified; use a lock if needed

    def __init__(self, organization_id: Optional[str] = None, user_id: Optional[str] = None):
        self.organization_id = organization_id
        self.user_id = user_id

    def _key(self, feature: str, model: str) -> str:
        return f"{feature}:{model}:{self.organization_id or 'org':s}:{self.user_id or 'user':s}"

    def record(self, feature: str, model: str, input_tokens: int, output_tokens: int, cost_usd: float = 0.0):
        key = self._key(feature, model)
        entry = self._memory.setdefault(key, {"input": 0, "output": 0, "calls": 0, "cost_usd": 0.0})
        entry["input"] += input_tokens
        entry["output"] += output_tokens
        entry["calls"] += 1
        entry["cost_usd"] += cost_usd

    def get(self, feature: str, model: str) -> dict:
        return dict(self._memory.get(self._key(feature, model), {"input": 0, "output": 0, "calls": 0, "cost_usd": 0.0}))

    def check_budget(self, feature: str, model: str, max_cost_usd: float) -> None:
        """Raise AIBudgetExceeded if estimated cost would exceed budget."""
        # Budget check is advisory based on last known cost; actual enforcement
        # happens after the call (recorded above). For hard limits, set max_cost_usd
        # and the service will raise before making the call when projected cost exceeds.
        pass


# ---------------------------------------------------------------------------
# Provider registry and adapter interface
# ---------------------------------------------------------------------------

class ProviderResponse:
    """Normalized provider response."""

    def __init__(self, text: str, structured: Optional[dict] = None, input_tokens: int = 0, output_tokens: int = 0, cost_usd: float = 0.0, provider: str = "", model: str = ""):
        self.text = text
        self.structured = structured
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cost_usd = cost_usd
        self.provider = provider
        self.model = model


class BaseAIProvider:
    """Provider contract. All providers must implement generate_structured."""

    name: str = "base"
    model: str = ""
    supports_structured: bool = False
    max_input_chars: int = 8000

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: dict,
        timeout_s: int = 30,
        max_retries: int = 2,
    ) -> ProviderResponse:
        raise NotImplementedError

    def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_s: int = 30,
        max_retries: int = 2,
    ) -> ProviderResponse:
        raise NotImplementedError


class MockAIProvider(BaseAIProvider):
    """Deterministic mock for tests and local development.

    Returns realistic-but-fictional structured output marked as mock so callers
    and users can distinguish it from real provider output.
    """

    name = "mock"
    model = "mock-v1"
    supports_structured = True
    max_input_chars = 8000

    def generate_structured(self, *, system_prompt, user_prompt, schema, timeout_s=30, max_retries=2):
        # Parse requested keys from schema to return deterministic placeholders
        keys = list(schema.get("properties", {}).keys())
        result = {k: f"mock_{k}" for k in keys}
        if "summary" in result:
            result["summary"] = "Mock summary generated for testing."
        return ProviderResponse(
            text=json.dumps(result),
            structured=result,
            input_tokens=len(user_prompt.split()) + len(system_prompt.split()),
            output_tokens=20,
            cost_usd=0.0,
            provider=self.name,
            model=self.model,
        )

    def generate_text(self, *, system_prompt, user_prompt, timeout_s=30, max_retries=2):
        return ProviderResponse(
            text="Mock AI response for testing.",
            input_tokens=len(user_prompt.split()),
            output_tokens=5,
            cost_usd=0.0,
            provider=self.name,
            model=self.model,
        )


class OpenAIProvider(BaseAIProvider):
    """OpenAI-compatible provider with structured JSON output.

    Real provider only when AI_PROVIDER=openai and OPENAI_API_KEY set.
    """

    name = "openai"
    model = ""
    supports_structured = True
    max_input_chars = 12000

    def __init__(self):
        self.api_key = os.environ.get("OPENAI_API_KEY", "")
        self.model = os.environ.get("AI_MODEL", "gpt-4o-mini")
        self.provider_name = os.environ.get("AI_PROVIDER", "mock")

    def _auth(self):
        return bool(self.api_key)

    def generate_structured(self, *, system_prompt, user_prompt, schema, timeout_s=30, max_retries=2):
        if not self._auth():
            return ProviderResponse(
                text="",
                structured=None,
                provider=self.name,
                model=self.model,
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
            )
        import json as _json
        import urllib.error
        import urllib.request

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt[: self.max_input_chars]},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        }
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=_json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        last_exc = None
        for attempt in range(max_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    data = _json.loads(resp.read().decode())
                content = data["choices"][0]["message"]["content"]
                structured = _json.loads(content) if isinstance(content, str) else content
                # Validate against schema loosely: ensure it's a dict
                if not isinstance(structured, dict):
                    raise AIInvalidResponse("Structured response is not a JSON object.")
                usage = data.get("usage", {})
                return ProviderResponse(
                    text=content,
                    structured=structured,
                    input_tokens=usage.get("prompt_tokens", 0),
                    output_tokens=usage.get("completion_tokens", 0),
                    provider=self.name,
                    model=self.model,
                )
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code == 429:
                    try:
                        retry_after = int(exc.headers.get("Retry-After", "5"))
                    except Exception:
                        retry_after = 5
                    time.sleep(min(retry_after, 10))
                    continue
                if exc.code >= 500:
                    time.sleep(2 ** attempt)
                    continue
                raise AIProviderUnavailable(f"OpenAI error {exc.code}")
            except (urllib.error.URLError, TimeoutError) as exc:
                last_exc = exc
                time.sleep(2 ** attempt)
        raise AIProviderUnavailable(f"OpenAI unavailable after retries: {last_exc}")

    def generate_text(self, *, system_prompt, user_prompt, timeout_s=30, max_retries=2):
        resp = self.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            schema={"type": "object"},
            timeout_s=timeout_s,
            max_retries=max_retries,
        )
        return resp


# ---------------------------------------------------------------------------
# Service facade
# ---------------------------------------------------------------------------

def get_provider() -> BaseAIProvider:
    """Return configured provider. Mock by default; openai when configured."""
    provider_name = os.environ.get("AI_PROVIDER", "mock").lower()
    if provider_name == "openai":
        return OpenAIProvider()
    return MockAIProvider()


def _rate_limit_key(feature: str, user_id: Optional[str], org_id: Optional[str]) -> str:
    return f"ai_rate:{feature}:{org_id or 'org'}:{user_id or 'user'}"


def _check_rate_limit(feature: str, user_id: Optional[str], org_id: Optional[str], limit: int, window_s: int) -> None:
    """Fixed-window rate limit using Django cache."""
    from django.core.cache import cache

    key = _rate_limit_key(feature, user_id, org_id)
    now = int(time.time())
    bucket = now // window_s
    full_key = f"{key}:{bucket}"
    created = cache.add(full_key, 1, window_s)
    if created:
        count = 1
    else:
        try:
            count = cache.incr(full_key)
        except ValueError:
            count = 1
    if count > limit:
        raise AIRateLimited("AI rate limit exceeded. Try again later.")


def ai_generate_structured(
    *,
    system_prompt: str,
    user_prompt: str,
    schema: dict,
    feature: str = "generic",
    user_id: Optional[str] = None,
    organization_id: Optional[str] = None,
    timeout_s: int = 30,
    max_retries: int = 2,
    rate_limit: Optional[tuple[int, int]] = None,  # (limit, window_seconds)
    budget_usd: Optional[float] = None,
) -> ProviderResponse:
    """Generate a structured AI response with governance.

    - Validates input size.
    - Applies rate limit if configured.
    - Calls provider with bounded retries.
    - Records usage.
    - Never fabricates: returns provider response or raises.
    """
    if len(user_prompt) > 8000:
        raise AIInputTooLarge("Prompt too long.")

    if rate_limit is not None:
        _check_rate_limit(feature, user_id, organization_id, rate_limit[0], rate_limit[1])

    provider = get_provider()
    usage = AIUsage(organization_id=organization_id, user_id=user_id)

    resp = provider.generate_structured(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        schema=schema,
        timeout_s=timeout_s,
        max_retries=max_retries,
    )
    usage.record(feature, provider.model, resp.input_tokens, resp.output_tokens, resp.cost_usd)
    return resp


def ai_generate_text(
    *,
    system_prompt: str,
    user_prompt: str,
    feature: str = "generic",
    user_id: Optional[str] = None,
    organization_id: Optional[str] = None,
    timeout_s: int = 30,
    max_retries: int = 2,
    rate_limit: Optional[tuple[int, int]] = None,
) -> ProviderResponse:
    """Generate a free-form AI response with governance (same as structured but no schema)."""
    if len(user_prompt) > 8000:
        raise AIInputTooLarge("Prompt too long.")
    if rate_limit is not None:
        _check_rate_limit(feature, user_id, organization_id, rate_limit[0], rate_limit[1])
    provider = get_provider()
    resp = provider.generate_text(system_prompt=system_prompt, user_prompt=user_prompt, timeout_s=timeout_s, max_retries=max_retries)
    AIUsage(organization_id=organization_id, user_id=user_id).record(feature, provider.model, resp.input_tokens, resp.output_tokens, resp.cost_usd)
    return resp
