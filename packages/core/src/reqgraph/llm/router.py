"""The only way agents call LLMs: role -> model ladder -> structured output (ADR-013).

``structured()`` builds a pydantic-ai FallbackModel from roles.yaml, asks for a Pydantic object,
retries invalid output, falls back to the next model on 429 / 5xx / timeout, and reports tokens,
cost and latency as ``CallStats``. API keys are read from the environment and never logged.
"""

import asyncio
import logging
import os
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from openai.types import chat
from pydantic_ai import Agent, capture_run_messages
from pydantic_ai.exceptions import (
    FallbackExceptionGroup,
    ModelAPIError,
    ModelHTTPError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from reqgraph.llm.config import Provider, RolesConfig, Step, load_roles

log = logging.getLogger(__name__)

# Without a key in the environment a placeholder is sent: in cloud sessions the egress proxy
# injects the real key; elsewhere the provider answers 401 and the error names key_env.
PLACEHOLDER_KEY = "placeholder"
CHARS_PER_TOKEN = 3  # rough estimate for Russian text, enough to skip small-context providers
RATE_LIMIT_WAIT_S = 20.0  # free tiers count tokens per minute: wait a part of that minute
RATE_LIMIT_MAX_WAIT_S = 60.0  # a longer retry-after is a daily limit: do not wait it out


def rate_limited(exc: BaseException) -> float | None:
    """Seconds to wait when every model of the ladder answered 429, else None."""
    if isinstance(exc, ModelHTTPError):
        if exc.status_code != 429:
            return None
        wait = exc.retry_after or RATE_LIMIT_WAIT_S
        return wait if wait <= RATE_LIMIT_MAX_WAIT_S else None
    if isinstance(exc, FallbackExceptionGroup):
        waits = [rate_limited(e) for e in exc.exceptions]
        if waits and all(w is not None for w in waits):
            return min(w for w in waits if w is not None)
    return None


class BudgetExceeded(RuntimeError):
    """The run has spent its dollar or token budget."""


@dataclass(frozen=True)
class CallStats:
    """One structured() call, as written to run_events."""

    role: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    requests: int
    cost_usd: float
    list_cost_usd: float | None
    latency_ms: int
    outcome: Literal["ok", "failed"]
    fallback: bool = False  # answered by a reserve of the ladder, not its first model (ADR-017)
    served_model: str = ""  # the model name the provider reported, when it differs from `model`
    upstream: str = ""  # who served it behind the provider (Polza.ai, OpenRouter), comma-joined


@dataclass
class RunBudget:
    """Dollars and tokens left for one run (REQGRAPH_RUN_BUDGET_USD, roles.yaml budget)."""

    usd: float
    tokens: int
    spent_usd: float = 0.0
    spent_tokens: int = 0

    def check(self) -> None:
        if self.spent_usd >= self.usd or self.spent_tokens >= self.tokens:
            raise BudgetExceeded(
                f"бюджет прогона исчерпан: ${self.spent_usd:.4f} из ${self.usd:.2f}, "
                f"{self.spent_tokens} из {self.tokens} токенов"
            )

    def add(self, stats: CallStats) -> None:
        self.spent_usd += stats.cost_usd
        self.spent_tokens += stats.input_tokens + stats.output_tokens


# Keys of one run (T-503, a demo user's own OpenRouter key): key_env -> key, set by the worker for
# the run's task only (a ContextVar does not leak into other tasks); never logged, never stored.
_NO_KEYS: Mapping[str, str] = MappingProxyType({})
_RUN_KEYS: ContextVar[Mapping[str, str]] = ContextVar("reqgraph_run_keys", default=_NO_KEYS)


@contextmanager
def provider_keys(keys: Mapping[str, str]) -> Iterator[None]:
    """Calls inside use these keys (provider name -> key) instead of the environment's."""
    cfg = _config()
    by_env = {cfg.providers[name].key_env: key for name, key in keys.items() if key}
    token = _RUN_KEYS.set({k: v for k, v in by_env.items() if k is not None})
    try:
        yield
    finally:
        _RUN_KEYS.reset(token)


def api_key(provider: Provider) -> str:
    if provider.key_env is None:
        return "ollama"
    own = _RUN_KEYS.get().get(provider.key_env)
    return own or os.environ.get(provider.key_env) or PLACEHOLDER_KEY


def base_url(provider: Provider) -> str:
    if provider.base_url_env and (url := os.environ.get(provider.base_url_env)):
        return url
    return provider.base_url


_CONFIG: RolesConfig | None = None


def _config() -> RolesConfig:
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = load_roles()
    return _CONFIG


class BilledChatModel(OpenAIChatModel):
    """A chat model that keeps what the provider billed for each response (``usage.<field>``) and
    the upstream that served it (``provider``, Polza.ai and OpenRouter) in ``provider_details``."""

    def __init__(self, *args: Any, billed_field: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.billed_field = billed_field

    def _process_provider_details(self, response: chat.ChatCompletion) -> dict[str, Any] | None:
        details = dict(super()._process_provider_details(response) or {})
        extra = (response.usage.model_extra or {}) if response.usage is not None else {}
        if isinstance(cost := extra.get(self.billed_field), int | float):
            details["billed_cost"] = float(cost)
        if isinstance(upstream := (response.model_extra or {}).get("provider"), str):
            details["upstream"] = upstream
        return details or None


def _build_model(step: Step) -> Model:
    cfg = _config()
    provider = cfg.providers[step.provider]
    settings = ModelSettings()
    if cfg.defaults.seed is not None and provider.supports_seed:
        settings["seed"] = cfg.defaults.seed
    if (extra := cfg.extra_body(step)) is not None:  # e.g. OpenRouter `reasoning` (T-310)
        settings["extra_body"] = extra
    client = OpenAIProvider(base_url=base_url(provider), api_key=api_key(provider))
    model = OpenAIChatModel(step.model, provider=client, settings=settings)
    if provider.output_mode is None and provider.billed is None:
        return model
    profile = model.profile.copy()
    if provider.output_mode is not None:
        profile["default_structured_output_mode"] = provider.output_mode
    if provider.billed is None:
        return OpenAIChatModel(step.model, provider=client, settings=settings, profile=profile)
    return BilledChatModel(
        step.model,
        provider=client,
        settings=settings,
        profile=profile,
        billed_field=provider.billed.field,
    )


def _fitting_steps(role: str, profile: str | None, prompt_chars: int) -> tuple[Step, ...]:
    cfg = _config()
    tokens = prompt_chars // CHARS_PER_TOKEN
    steps = tuple(
        s
        for s in cfg.ladder(role, profile)
        if (limit := cfg.providers[s.provider].max_input_tokens) is None or tokens <= limit
    )
    if not steps:
        raise ValueError(f"промпт (~{tokens} токенов) не помещается ни в одну модель роли «{role}»")
    return steps


def model_for(role: str, profile: str | None = None, *, prompt_chars: int = 0) -> Model:
    """The model for a role: a single model or a FallbackModel over the ladder."""
    return _ladder([_build_model(s) for s in _fitting_steps(role, profile, prompt_chars)])


# A provider that blocks an answer (Gemini: finish_reason «content_filter: PROHIBITED_CONTENT»,
# dev-02 27.10) gives a response pydantic-ai cannot read: the next model of the ladder answers.
FALLBACK_ON = (ModelAPIError, UnexpectedModelBehavior)


def _ladder(models: list[Model]) -> Model:
    return models[0] if len(models) == 1 else FallbackModel(*models, fallback_on=FALLBACK_ON)


def _list_price(response: ModelResponse) -> float | None:
    """Price by the public price list (genai-prices); None if the model is not listed."""
    try:
        return float(response.cost().total_price)
    except Exception:  # LookupError and friends: unknown model or provider in genai-prices
        log.warning("нет цены для модели %s", response.model_name)
        return None


def _answered_by(steps: tuple[Step, ...], model_name: str | None) -> Step:
    """The ladder step whose model answered. Providers may report a dated or prefixed name
    (``deepseek/deepseek-v4-flash-20260423``, ``models/gemini-…``): a name that starts or ends with
    a step's model counts as that step. An unknown name is the first step — the caller keeps the
    reported name in ``served_model``."""
    for step in steps:
        if step.model == model_name:
            return step
    for step in steps:
        if model_name and (model_name.startswith(step.model) or model_name.endswith(step.model)):
            return step
    return steps[0]


def _billed(
    cfg: RolesConfig, steps: tuple[Step, ...], responses: list[ModelResponse]
) -> float | None:
    """Dollars the providers billed for these responses; None unless every one reports it."""
    total = 0.0
    for response in responses:
        billed = cfg.providers[_answered_by(steps, response.model_name).provider].billed
        cost = (response.provider_details or {}).get("billed_cost")
        if billed is None or not isinstance(cost, float):
            return None
        total += cfg.usd(cost, billed.currency)
    return total if responses else None


def _upstreams(responses: list[ModelResponse]) -> str:
    """The upstreams that served these responses, in the order of first use, comma-joined."""
    seen: dict[str, None] = {}
    for response in responses:
        if isinstance(upstream := (response.provider_details or {}).get("upstream"), str):
            seen[upstream] = None
    return ",".join(seen)


def _priced(cfg: RolesConfig, step: Step, input_tokens: int, output_tokens: int) -> float:
    """Dollars a call cost: zero on a free tier, else the own price list; unknown — zero."""
    if cfg.is_free(step):
        return 0.0
    return cfg.price(step, input_tokens, output_tokens) or 0.0


def _failed_stats(
    cfg: RolesConfig, role: str, steps: tuple[Step, ...], messages: list[object], latency_ms: int
) -> CallStats:
    """A call that raised after its retries: the tokens of every response it got are billed too
    (invalid outputs, responses a reserve was asked after), so they count in the run's cost."""
    responses = [m for m in messages if isinstance(m, ModelResponse)]
    cost, tokens_in, tokens_out = 0.0, 0, 0
    for response in responses:
        step = _answered_by(steps, response.model_name)
        tokens_in += response.usage.input_tokens
        tokens_out += response.usage.output_tokens
        cost += _priced(cfg, step, response.usage.input_tokens, response.usage.output_tokens)
    billed = _billed(cfg, steps, responses)
    last = _answered_by(steps, responses[-1].model_name) if responses else steps[0]
    return CallStats(
        role=role,
        model=last.model,
        provider=last.provider,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        requests=len(responses),
        cost_usd=cost if billed is None else billed,
        list_cost_usd=cost,
        latency_ms=latency_ms,
        outcome="failed",
        fallback=last != steps[0],
    )


async def structured[T](
    role: str,
    prompt: str,
    output_type: type[T],
    *,
    instructions: str | None = None,
    profile: str | None = None,
    budget: RunBudget | None = None,
    on_call: Callable[[CallStats], None] | None = None,
    model_id: str | None = None,
    model: Model | None = None,
    timeout_s: float | None = None,
) -> tuple[T, CallStats]:
    """Ask the role's models for an ``output_type`` object; return it with call statistics.

    ``model_id`` ("provider/model") pins one model without fallback: used by probe (T-006) to
    compare models on the same tasks. ``model`` replaces the ladder with a ready model (stub
    models of the agents' tests, T-201): its provider is the model's system, the cost is zero.
    """
    cfg = _config()
    if budget is not None:
        budget.check()
    given = model is not None
    if model is not None:
        steps: tuple[Step, ...] = (Step(provider=model.system, model=model.model_name),)
    elif model_id is not None:
        step = Step.parse(model_id)
        if step.provider not in cfg.providers:
            raise ValueError(f"неизвестный провайдер «{step.provider}» в «{model_id}»")
        steps = (step,)
    else:
        steps = _fitting_steps(role, profile, len(prompt) + len(instructions or ""))
    if model is None:
        model = _ladder([_build_model(s) for s in steps])
    # seed is set per model in _build_model: not every provider accepts it.
    # timeout_s: a longer wait for one request than roles.yaml gives (a reasoning model, R2)
    timeout = timeout_s or cfg.defaults.timeout_s
    settings = ModelSettings(temperature=cfg.temperature(role), timeout=timeout)
    token_cap = cfg.budget.run_tokens if budget is None else budget.tokens - budget.spent_tokens
    agent = Agent(
        model, output_type=output_type, instructions=instructions, retries=cfg.defaults.retries
    )

    started, waited = time.perf_counter(), 0.0
    for attempt in range(cfg.defaults.rate_limit_retries + 1):
        with capture_run_messages() as messages:
            try:
                # a hard cap over the whole ladder: a hung connection must not stop a run for good
                async with asyncio.timeout(
                    timeout * (cfg.defaults.retries + 2) * len(steps)
                ):
                    result = await agent.run(
                        prompt,
                        model_settings=settings,
                        usage_limits=UsageLimits(
                            request_limit=cfg.defaults.retries + 2, total_tokens_limit=token_cap
                        ),
                    )
                break
            except Exception as exc:
                wait = (
                    rate_limited(exc)
                    if isinstance(exc, ModelHTTPError | FallbackExceptionGroup)
                    else None
                )
                if wait is not None and attempt < cfg.defaults.rate_limit_retries:
                    log.info("llm %s: all models rate-limited, waiting %.0f s", role, wait)
                    await asyncio.sleep(wait)
                    waited += wait
                    continue
                if not given:  # what the failed call was billed still counts (audit P2-6)
                    latency = int((time.perf_counter() - started - waited) * 1000)
                    failed = _failed_stats(cfg, role, steps, list(messages), latency)
                    if budget is not None:
                        budget.add(failed)
                    if on_call is not None:
                        on_call(failed)
                if isinstance(exc, UsageLimitExceeded):
                    raise BudgetExceeded(
                        f"вызов роли «{role}» превысил остаток токенов прогона: {exc}"
                    ) from exc
                raise
    latency_ms = int((time.perf_counter() - started - waited) * 1000)  # waits are not the model's

    step = _answered_by(steps, result.response.model_name)
    usage = result.usage
    list_price = None
    if not given:  # the own price list first: genai-prices lacks some OpenRouter models
        list_price = cfg.price(step, usage.input_tokens, usage.output_tokens)
        if list_price is None:
            list_price = _list_price(result.response)
    responses = [m for m in result.new_messages() if isinstance(m, ModelResponse)]
    billed = None if given else _billed(cfg, steps, responses)
    stats = CallStats(
        role=role,
        model=step.model,
        provider=step.provider,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        requests=usage.requests,
        cost_usd=0.0 if given or cfg.is_free(step) else (billed or list_price or 0.0),
        list_cost_usd=list_price,
        latency_ms=latency_ms,
        outcome="ok",
        fallback=step != steps[0],
        served_model=""
        if result.response.model_name in (None, step.model)
        else result.response.model_name,
        upstream=_upstreams(responses),
    )
    if budget is not None:
        budget.add(stats)
    if on_call is not None:
        on_call(stats)
    log.info(
        "llm %s %s/%s in=%d out=%d $%.4f %dms",
        role,
        stats.provider,
        stats.model,
        stats.input_tokens,
        stats.output_tokens,
        stats.cost_usd,
        latency_ms,
    )
    return result.output, stats
