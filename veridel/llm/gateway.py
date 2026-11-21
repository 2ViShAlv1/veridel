"""LLM gateway: one interface for `claude` | `ollama-local` | `rules-only`.

Guarantees, whichever provider is in use:
  * every response is validated against a JSON schema; one retry with the validation error,
    then the result is marked `needs_review`, never silently guessed;
  * a privacy guard refuses to send a payload containing a recognisable identifier to a
    remote provider (defence in depth behind the masking layer);
  * every call is logged (purpose, provider, latency, tokens, cost; full prompt in test mode).
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
import jsonschema

from ..config import settings
from ..discovery.masking import contains_identifier

PRICES = {  # USD per 1M tokens (input, output)
    "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50),
}


class PrivacyGuardError(RuntimeError):
    pass


@dataclass
class LLMResult:
    ok: bool
    data: Any = None
    needs_review: bool = False
    error: str = ""
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    attempts: int = 0


@dataclass
class CallLog:
    purpose: str
    provider: str
    model: str
    system: str
    prompt: str
    response: str
    valid: bool
    latency_ms: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    ts: float = field(default_factory=time.time)


CALLS: list[CallLog] = []  # in-process log; persisted to JSONL in test mode


def _persist(c: CallLog) -> None:
    CALLS.append(c)
    s = settings()
    if s.test_mode:
        p = Path(s.data_dir) / "llm_calls.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")


class LLM:
    def __init__(self, provider: str | None = None, allow_raw_egress: bool = False, model: str | None = None):
        s = settings()
        self.provider = provider or s.llm_provider
        self.allow_raw_egress = allow_raw_egress  # ONLY for the synthetic-data ablation (set-up b')
        self.model = model or (s.claude_model if self.provider == "claude" else s.ollama_model)
        self._client = None

    @property
    def enabled(self) -> bool:
        return self.provider != "rules-only"

    # ---------------------------------------------------------------- providers
    def _claude(self, system: str, user: str, schema: dict, max_tokens: int) -> tuple[str, int, int]:
        import anthropic

        if self._client is None:
            self._client = anthropic.Anthropic(max_retries=3)
        common = dict(model=self.model, max_tokens=max_tokens, system=system,
                      messages=[{"role": "user", "content": user}],
                      output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}})
        try:
            # Server-side refusal fallback (beta): a declined request is re-run on a fallback model.
            resp = self._client.beta.messages.create(**common, betas=["server-side-fallback-2026-07-01"],
                                                     fallbacks="default")
        except anthropic.BadRequestError as e:
            if "fallback" not in str(e).lower():
                raise
            resp = self._client.messages.create(**common)
        if resp.stop_reason == "refusal":
            raise RuntimeError("model declined (refusal)")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return text, resp.usage.input_tokens, resp.usage.output_tokens

    def _ollama(self, system: str, user: str, schema: dict, max_tokens: int) -> tuple[str, int, int]:
        r = httpx.post(f"{settings().ollama_url}/api/chat", timeout=300, json={
            "model": self.model, "stream": False, "format": schema,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": max_tokens},
        })
        r.raise_for_status()
        j = r.json()
        return j["message"]["content"], j.get("prompt_eval_count", 0), j.get("eval_count", 0)

    # ---------------------------------------------------------------- public
    def json(self, purpose: str, system: str, user: str, schema: dict, max_tokens: int = 2000) -> LLMResult:
        if not self.enabled:
            return LLMResult(ok=False, error="rules-only mode", provider=self.provider)
        if self.provider == "claude" and not self.allow_raw_egress:
            leaked = contains_identifier(system + "\n" + user)
            if leaked:
                _persist(CallLog(purpose, self.provider, self.model, system, "[BLOCKED]", "", False, 0, 0, 0, 0))
                raise PrivacyGuardError(f"refusing to send identifiers to a remote LLM: {leaked}")
        call = self._claude if self.provider == "claude" else self._ollama
        res = LLMResult(ok=False, provider=self.provider, model=self.model)
        prompt = user
        for attempt in (1, 2):
            res.attempts = attempt
            t0 = time.time()
            try:
                text, tin, tout = call(system, prompt, schema, max_tokens)
            except Exception as e:  # noqa: BLE001 - provider errors become needs_review, never crashes
                res.error = f"{type(e).__name__}: {e}"[:300]
                _persist(CallLog(purpose, self.provider, self.model, system, prompt, res.error, False,
                                 int((time.time() - t0) * 1000), 0, 0, 0))
                continue
            ms = int((time.time() - t0) * 1000)
            pin, pout = PRICES.get(self.model, (0.0, 0.0))
            cost = (tin * pin + tout * pout) / 1e6
            res.latency_ms += ms
            res.tokens_in += tin
            res.tokens_out += tout
            res.cost_usd += cost
            try:
                data = json.loads(text)
                jsonschema.validate(data, schema)
            except (json.JSONDecodeError, jsonschema.ValidationError) as e:
                err = e.msg if isinstance(e, json.JSONDecodeError) else e.message
                res.error = f"schema validation failed: {err}"[:300]
                _persist(CallLog(purpose, self.provider, self.model, system, prompt, text, False, ms, tin, tout, cost))
                prompt = (user + f"\n\nYour previous answer was invalid ({res.error}). "
                          "Reply again with JSON that matches the schema exactly.")
                continue
            _persist(CallLog(purpose, self.provider, self.model, system, prompt, text, True, ms, tin, tout, cost))
            res.ok, res.data, res.error = True, data, ""
            return res
        res.needs_review = True
        return res
