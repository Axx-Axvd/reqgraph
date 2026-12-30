"""Router behaviour without network: fallback, retries, budget, cost (T-005)."""

from collections.abc import Callable

import pytest
from pydantic import BaseModel
from pydantic_ai.exceptions import FallbackExceptionGroup, ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from reqgraph.llm import router
from reqgraph.llm.config import Step, load_roles
from reqgraph.llm.router import BudgetExceeded, RunBudget, model_for, structured

pytestmark = pytest.mark.anyio


class Requirement(BaseModel):
    statement: str
    priority: int


def answer(text: str) -> Callable[[list[ModelMessage], AgentInfo], ModelResponse]:
    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    return fn


def ok_model(name: str) -> FunctionModel:
    return FunctionModel(
        answer('{"statement": "Система должна ...", "priority": 1}'), model_name=name
    )


def failing_model(name: str, status: int = 429) -> FunctionModel:
    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(status, name)

    return FunctionModel(fn, model_name=name)


@pytest.fixture
def fake_models(monkeypatch: pytest.MonkeyPatch) -> dict[str, Model]:
    """Replace real provider models with in-process fakes, keyed by 'provider/model' ids."""
    models: dict[str, Model] = {}

    def build(step: Step) -> Model:
        return models.get(step.id) or ok_model(step.model)

    monkeypatch.setattr(router, "_build_model", build)
    return models


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_structured_returns_object_and_stats(fake_models: dict[str, Model]) -> None:
    req, stats = await structured("reviewer", "Сформулируй требование", Requirement, profile="free")
    assert req.priority == 1
    assert stats.role == "reviewer"
    assert stats.provider == "groq"
    assert stats.outcome == "ok"
    assert stats.requests == 1
    assert stats.cost_usd == 0  # Groq free tier
    assert stats.latency_ms >= 0


async def test_falls_back_to_next_model_on_429(fake_models: dict[str, Model]) -> None:
    first, second = load_roles().ladder("reviewer", "free")[:2]
    fake_models[first.id] = failing_model(first.model, 429)
    _, stats = await structured("reviewer", "x", Requirement, profile="free")
    assert stats.model == second.model


async def test_falls_back_when_a_provider_blocks_the_answer(fake_models: dict[str, Model]) -> None:
    """Gemini answered a repair prompt with finish_reason «content_filter: PROHIBITED_CONTENT»
    (dev-02, 27.10): pydantic-ai raises UnexpectedModelBehavior, the ladder must go on."""
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    first, second = load_roles().ladder("analyst", "free")[:2]

    def blocked(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise UnexpectedModelBehavior("Invalid response: content_filter: PROHIBITED_CONTENT")

    fake_models[first.id] = FunctionModel(blocked, model_name=first.model)
    _, stats = await structured("analyst", "x", Requirement, profile="free")
    assert stats.model == second.model


async def test_all_models_failing_raises(fake_models: dict[str, Model]) -> None:
    for step in load_roles().ladder("reviewer", "free"):
        fake_models[step.id] = failing_model(step.model, 503)
    with pytest.raises(FallbackExceptionGroup):
        await structured("reviewer", "x", Requirement, profile="free")


async def test_invalid_output_is_retried(fake_models: dict[str, Model]) -> None:
    calls = {"n": 0}

    def flaky(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls["n"] += 1
        text = "не JSON" if calls["n"] == 1 else '{"statement": "ok", "priority": 2}'
        return ModelResponse(parts=[TextPart(text)])

    step = load_roles().ladder("reviewer", "free")[0]
    fake_models[step.id] = FunctionModel(flaky, model_name=step.model)
    req, stats = await structured("reviewer", "x", Requirement, profile="free")
    assert req.priority == 2
    assert stats.requests == 2


async def test_long_prompt_skips_small_context_provider(fake_models: dict[str, Model]) -> None:
    cfg = load_roles()
    groq_limit = cfg.providers["groq"].max_input_tokens
    assert groq_limit is not None
    long_prompt = "слово " * (groq_limit * 2)
    _, stats = await structured("interviewer", long_prompt, Requirement, profile="free")
    assert (
        stats.provider == "openrouter"
    )  # both Groq steps skipped up front instead of failing with 429


async def test_analyst_reads_long_interviews_on_gemini_first(fake_models: dict[str, Model]) -> None:
    long_prompt = "слово " * 30_000
    _, stats = await structured("analyst", long_prompt, Requirement, profile="free")
    assert stats.provider == "gemini"


def test_no_model_fits_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_roles()
    cfg.profiles["free"]["stakeholder"] = ["groq/qwen/qwen3.8-27b"]  # Groq only
    monkeypatch.setattr(router, "_CONFIG", cfg)
    with pytest.raises(ValueError, match="не помещается"):
        model_for("stakeholder", "free", prompt_chars=10**7)  # and the prompt is huge


async def test_budget_stops_the_run(fake_models: dict[str, Model]) -> None:
    budget = RunBudget(usd=0.10, tokens=10**6)
    await structured("reviewer", "x", Requirement, profile="free", budget=budget)
    assert budget.spent_tokens > 0
    budget.tokens = budget.spent_tokens  # nothing left
    with pytest.raises(BudgetExceeded):
        await structured("reviewer", "x", Requirement, profile="free", budget=budget)


async def test_call_is_capped_by_remaining_tokens(fake_models: dict[str, Model]) -> None:
    with pytest.raises(BudgetExceeded, match="токен"):
        await structured(
            "reviewer", "x", Requirement, profile="free", budget=RunBudget(usd=1, tokens=5)
        )


async def test_paid_model_cost_is_counted(
    fake_models: dict[str, Model], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router, "_list_price", lambda response: 0.0125)
    monkeypatch.setattr(router._config(), "prices", {})  # the price comes from genai-prices
    budget = RunBudget(usd=0.01, tokens=10**6)
    _, stats = await structured("analyst", "x", Requirement, profile="cheap", budget=budget)
    assert stats.cost_usd == pytest.approx(0.0125)
    assert stats.list_cost_usd == pytest.approx(0.0125)
    with pytest.raises(BudgetExceeded):
        await structured("analyst", "x", Requirement, profile="cheap", budget=budget)


async def test_own_price_is_used_when_genai_prices_lacks_the_model(
    fake_models: dict[str, Model], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Qwen3.8-27B is not in genai-prices: the cost comes from roles.yaml, not a silent zero."""
    monkeypatch.setattr(router, "_list_price", lambda response: None)
    _, stats = await structured("stakeholder", "x", Requirement, profile="cheap")
    assert stats.model == "qwen/qwen3.8-27b"
    expected = (stats.input_tokens * 0.15 + stats.output_tokens * 1.875) / 1e6
    assert stats.cost_usd == pytest.approx(expected) and stats.cost_usd > 0
    assert stats.list_cost_usd == pytest.approx(expected)


async def test_free_model_keeps_list_price_separately(
    fake_models: dict[str, Model], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router, "_list_price", lambda response: 0.002)
    _, stats = await structured("reviewer", "x", Requirement, profile="free")
    assert stats.cost_usd == 0
    assert stats.list_cost_usd == pytest.approx(0.002)


def test_extra_body_reaches_the_model_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from reqgraph.llm.config import ModelOptions

    cfg = load_roles()
    low = ModelOptions(extra_body={"reasoning": {"effort": "low"}})
    cfg.model_settings = {"openrouter/qwen/qwen3.8-27b": low}
    monkeypatch.setattr(router, "_CONFIG", cfg)
    paid = router._build_model(Step.parse("openrouter/qwen/qwen3.8-27b"))
    free = router._build_model(Step.parse("groq/qwen/qwen3.8-27b"))
    assert (paid.settings or {}).get("extra_body") == {"reasoning": {"effort": "low"}}
    assert "extra_body" not in (free.settings or {})


async def test_on_call_hook_receives_stats(fake_models: dict[str, Model]) -> None:
    seen: list[router.CallStats] = []
    await structured("reviewer", "x", Requirement, profile="free", on_call=seen.append)
    assert [s.role for s in seen] == ["reviewer"]


async def test_missing_key_uses_placeholder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    step = load_roles().ladder("reviewer", "free")[0]
    assert router.api_key(load_roles().providers[step.provider]) == "placeholder"


def test_seed_only_for_providers_that_accept_it() -> None:
    cfg = load_roles()
    groq = router._build_model(cfg.ladder("reviewer", "free")[0])
    gemini = router._build_model(cfg.ladder("analyst", "free")[0])
    assert (groq.settings or {}).get("seed") == cfg.defaults.seed
    assert "seed" not in (gemini.settings or {})


async def test_model_id_pins_one_model(fake_models: dict[str, Model]) -> None:
    _, stats = await structured("analyst", "x", Requirement, model_id="groq/openai/gpt-oss-20b")
    assert (stats.provider, stats.model) == ("groq", "openai/gpt-oss-20b")


async def test_model_id_with_unknown_provider_is_rejected(fake_models: dict[str, Model]) -> None:
    with pytest.raises(ValueError, match="провайдер"):
        await structured("analyst", "x", Requirement, model_id="nosuch/model")


def test_output_mode_from_provider() -> None:
    cfg = load_roles()
    groq = router._build_model(cfg.ladder("reviewer", "free")[0])
    gemini = router._build_model(cfg.ladder("analyst", "free")[0])
    assert groq.profile.get("default_structured_output_mode") == "native"
    assert gemini.profile.get("default_structured_output_mode") == "tool"


async def test_given_model_replaces_the_ladder() -> None:
    """Agents' tests and dry runs pass a stub model: no ladder, no provider, no cost."""
    model = ok_model("stub")
    output, stats = await structured("analyst", "бриф", Requirement, model=model)
    assert output.priority == 1
    assert (stats.provider, stats.model, stats.cost_usd, stats.list_cost_usd) == (
        "function",
        "stub",
        0.0,
        None,
    )


async def test_a_rate_limited_ladder_waits_and_asks_again(
    fake_models: dict[str, Model], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Free tiers count tokens per minute: when every model answers 429, wait and retry."""
    calls: list[int] = []

    def flaky(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(1)
        if len(calls) < 3:
            raise ModelHTTPError(429, "qwen", retry_after=7)
        return ModelResponse(parts=[TextPart('{"statement": "Система должна ...", "priority": 1}')])

    waits: list[float] = []

    async def no_sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("reqgraph.llm.router.asyncio.sleep", no_sleep)
    for step in load_roles().ladder("stakeholder", "cheap"):  # one model: no fallback to try
        fake_models[step.id] = FunctionModel(flaky, model_name=step.model)
    out, stats = await structured("stakeholder", "п", Requirement, profile="cheap")
    assert out.priority == 1 and waits == [7, 7] and stats.latency_ms < 7000


async def test_other_errors_and_too_many_429_are_not_waited_out(
    fake_models: dict[str, Model], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr("reqgraph.llm.router.asyncio.sleep", no_sleep)
    for step in load_roles().ladder("stakeholder", "cheap"):  # one model
        fake_models[step.id] = failing_model(step.model, 500)
    with pytest.raises(ModelHTTPError):
        await structured("stakeholder", "п", Requirement, profile="cheap")
    for step in load_roles().ladder("stakeholder", "cheap"):
        fake_models[step.id] = failing_model(step.model, 429)
    with pytest.raises(ModelHTTPError):
        await structured("stakeholder", "п", Requirement, profile="cheap")
    assert router.rate_limited(FallbackExceptionGroup("x", [ModelHTTPError(429, "a")])) == 20.0
    assert router.rate_limited(ModelHTTPError(429, "a", retry_after=3600)) is None  # a daily limit
    mixed = FallbackExceptionGroup("x", [ModelHTTPError(429, "a"), ModelHTTPError(500, "b")])
    assert router.rate_limited(mixed) is None


def test_a_key_of_the_run_overrides_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-503: a user's own OpenRouter key goes only to that run's calls, then is gone."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "server-key")
    openrouter = load_roles().providers["openrouter"]
    groq = load_roles().providers["groq"]
    with router.provider_keys({"openrouter": "user-key"}):
        assert router.api_key(openrouter) == "user-key"
        assert router.api_key(groq) != "user-key"  # other providers keep the server's keys
        model = router._build_model(Step.parse("openrouter/deepseek/deepseek-v4-flash"))
        assert model.client.api_key == "user-key"  # type: ignore[attr-defined]
    assert router.api_key(openrouter) == "server-key"


async def test_the_key_stays_in_its_own_task(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    openrouter = load_roles().providers["openrouter"]
    seen: dict[str, str] = {}

    async def run(name: str, key: str | None) -> None:
        if key is None:
            await asyncio.sleep(0.01)
            seen[name] = router.api_key(openrouter)
            return
        with router.provider_keys({"openrouter": key}):
            await asyncio.sleep(0.02)
            seen[name] = router.api_key(openrouter)

    await asyncio.gather(run("byok", "user-key"), run("ours", None))
    assert seen == {"byok": "user-key", "ours": "placeholder"}


async def test_a_reserve_answer_is_marked_as_fallback(fake_models: dict[str, Model]) -> None:
    """ADR-017: a run where the reserve answered is marked; the first model is not a fallback."""
    _, first_ok = await structured("reviewer", "x", Requirement, profile="free")
    assert first_ok.fallback is False and first_ok.served_model == ""
    first, second = load_roles().ladder("reviewer", "free")[:2]
    fake_models[first.id] = failing_model(first.model, 429)
    _, stats = await structured("reviewer", "x", Requirement, profile="free")
    assert stats.model == second.model and stats.fallback is True


async def test_a_dated_model_name_is_matched_and_kept(fake_models: dict[str, Model]) -> None:
    """OpenRouter may report a dated name, or another model it routed to: the step is found by
    prefix and the reported name is kept, so a silently swapped model is visible in the record."""
    step = load_roles().ladder("analyst", "cheap")[0]
    fake_models[step.id] = ok_model(step.model + "-20260423")
    _, stats = await structured("analyst", "x", Requirement, profile="cheap")
    assert stats.model == step.model and stats.fallback is False
    assert stats.served_model == step.model + "-20260423"

    fake_models[step.id] = ok_model("deepseek/deepseek-v4.1-flash")
    _, swapped = await structured("analyst", "x", Requirement, profile="cheap")
    assert swapped.model == step.model and swapped.served_model == "deepseek/deepseek-v4.1-flash"


async def test_a_call_that_fails_after_retries_still_counts_its_tokens(
    fake_models: dict[str, Model],
) -> None:
    """Audit P2-6: invalid answers are billed; a call that gives up must not cost nothing."""
    for step in load_roles().ladder("stakeholder", "cheap"):
        fake_models[step.id] = FunctionModel(answer("не JSON"), model_name=step.model)
    budget = RunBudget(usd=1.0, tokens=10**6)
    seen: list[router.CallStats] = []
    with pytest.raises(Exception):  # noqa: B017 - pydantic-ai's own error after the retries
        await structured(
            "stakeholder", "x", Requirement, profile="cheap", budget=budget, on_call=seen.append
        )
    assert [s.outcome for s in seen] == ["failed"]
    failed = seen[0]
    assert failed.requests == load_roles().defaults.retries + 1
    assert failed.input_tokens > 0 and failed.cost_usd > 0
    assert budget.spent_usd == pytest.approx(failed.cost_usd)


async def test_a_ladder_down_with_http_errors_reports_a_failed_call_at_no_cost(
    fake_models: dict[str, Model],
) -> None:
    for step in load_roles().ladder("reviewer", "cheap"):
        fake_models[step.id] = failing_model(step.model, 503)
    seen: list[router.CallStats] = []
    with pytest.raises(FallbackExceptionGroup):
        await structured("reviewer", "x", Requirement, profile="cheap", on_call=seen.append)
    assert [(s.outcome, s.requests, s.cost_usd) for s in seen] == [("failed", 0, 0.0)]


def billed_model(name: str, rub: float | None) -> FunctionModel:
    """A Polza model whose response carries the sum it was billed (BilledChatModel's details)."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[TextPart('{"statement": "Система должна ...", "priority": 1}')],
            provider_details=None if rub is None else {"billed_cost": rub, "upstream": "novita"},
        )

    return FunctionModel(fn, model_name=name)


async def test_the_billed_sum_is_the_cost_and_the_list_price_stays(
    fake_models: dict[str, Model],
) -> None:
    """Polza bills Qwen by the upstream it picks, up to 8x the list (24.12): the bill counts."""
    fake_models["polza/qwen/qwen3.8-27b"] = billed_model("qwen/qwen3.8-27b", 4.0)
    _, stats = await structured("stakeholder", "x", Requirement, profile="polza")
    rate = router._config().rub_per_usd
    assert rate is not None
    assert stats.cost_usd == pytest.approx(4.0 / rate)
    listed = (stats.input_tokens * 9.90 + stats.output_tokens * 43.31) / 1e6 / rate
    assert stats.list_cost_usd == pytest.approx(listed)


async def test_the_upstream_that_served_the_call_is_in_the_stats(
    fake_models: dict[str, Model],
) -> None:
    """Polza picks Qwen's upstream by itself, at 4-8x the list price (24.12): kept per call."""
    fake_models["polza/qwen/qwen3.8-27b"] = billed_model("qwen/qwen3.8-27b", 4.0)
    _, stats = await structured("stakeholder", "x", Requirement, profile="polza")
    assert stats.upstream == "novita"


async def test_no_upstream_reported_leaves_it_empty(fake_models: dict[str, Model]) -> None:
    fake_models["polza/qwen/qwen3.8-27b"] = billed_model("qwen/qwen3.8-27b", None)
    _, stats = await structured("stakeholder", "x", Requirement, profile="polza")
    assert stats.upstream == ""


async def test_without_a_billed_sum_the_price_list_counts(fake_models: dict[str, Model]) -> None:
    fake_models["polza/qwen/qwen3.8-27b"] = billed_model("qwen/qwen3.8-27b", None)
    _, stats = await structured("stakeholder", "x", Requirement, profile="polza")
    assert stats.cost_usd == pytest.approx(stats.list_cost_usd or -1) and stats.cost_usd > 0


def test_polza_models_read_the_billed_sum_and_others_do_not() -> None:
    polza = router._build_model(Step.parse("polza/qwen/qwen3.8-27b"))
    openrouter = router._build_model(Step.parse("openrouter/qwen/qwen3.8-27b"))
    assert isinstance(polza, router.BilledChatModel) and polza.billed_field == "cost_rub"
    assert not isinstance(openrouter, router.BilledChatModel)


def test_the_billed_sum_and_upstream_are_read_from_the_response() -> None:
    from openai.types.chat import ChatCompletion

    response = ChatCompletion.model_validate(
        {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "qwen/qwen3.8-27b",
            "provider": "novita",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Париж"},
                }
            ],
            "usage": {
                "prompt_tokens": 19,
                "completion_tokens": 4,
                "total_tokens": 23,
                "cost_rub": 0.00163649,
            },
        }
    )
    model = router._build_model(Step.parse("polza/qwen/qwen3.8-27b"))
    assert isinstance(model, router.BilledChatModel)
    details = model._process_provider_details(response) or {}
    assert details["billed_cost"] == pytest.approx(0.00163649)
    assert details["upstream"] == "novita"


async def test_a_longer_timeout_for_one_request_goes_to_the_model() -> None:
    seen: list[float | None] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append((info.model_settings or {}).get("timeout"))  # type: ignore[arg-type]
        return answer('{"statement": "s", "priority": 1}')(messages, info)

    await structured("analyst", "x", Requirement, model=FunctionModel(fn), timeout_s=900)
    await structured("analyst", "x", Requirement, model=FunctionModel(fn))
    assert seen == [900, 60]
