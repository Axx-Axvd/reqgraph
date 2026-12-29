"""roles.yaml loading and validation (T-005)."""

from pathlib import Path

import pytest
from reqgraph.llm.config import ROLES_YAML, ConfigError, Step, load_roles

ROLES = ["interviewer", "analyst", "modeler", "standards", "reviewer", "stakeholder", "judge"]


def test_bundled_roles_yaml_loads() -> None:
    cfg = load_roles()
    assert set(cfg.profiles) == {"free", "cheap", "local", "byok", "polza"}
    assert cfg.defaults.retries >= 1
    assert cfg.budget.run_usd > 0


@pytest.mark.parametrize("profile", ["free", "cheap", "local", "byok", "polza"])
@pytest.mark.parametrize("role", ROLES)
def test_every_role_resolves_in_every_profile(profile: str, role: str) -> None:
    steps = load_roles().ladder(role, profile)
    assert steps, f"{role} has no models in {profile}"
    for step in steps:
        assert step.provider in load_roles().providers


def test_role_falls_back_to_wildcard() -> None:
    cfg = load_roles()
    assert cfg.ladder("analyst", "local") == cfg.ladder("*", "local")


def test_free_models_are_marked_free() -> None:
    cfg = load_roles()
    for step in cfg.ladder("analyst", "free"):
        assert cfg.is_free(step)  # OpenRouter ":free" ids
    assert cfg.is_free(cfg.ladder("reviewer", "free")[0])  # Groq is a free tier
    assert not cfg.is_free(cfg.ladder("analyst", "cheap")[0])  # DeepSeek is paid


FAMILIES = {
    "gpt-oss": "openai",
    "nemotron": "nvidia",
    "gemini": "google",
    "gemma": "google",
    "qwen": "alibaba",
    "llama": "meta",
    "glm": "zhipu",
    "deepseek": "deepseek",
    "kimi": "moonshot",
    "minimax": "minimax",
}
AGENT_ROLES = ["*", "interviewer", "analyst", "modeler", "standards", "reviewer"]
EXAMINER_ROLES = ["stakeholder", "judge"]


def family(model: str) -> str:
    for marker, name in FAMILIES.items():
        if marker in model.lower():
            return name
    raise AssertionError(f"неизвестное семейство модели {model}: добавьте в FAMILIES")


@pytest.mark.parametrize("profile", ["free", "cheap", "byok", "polza"])
def test_simulator_and_judge_are_another_family_than_agents(profile: str) -> None:
    """CLAUDE.md: the simulator and the judge must not share a family with the agents."""
    cfg = load_roles()
    agents = {
        family(s.model)
        for role in AGENT_ROLES
        if role in cfg.profiles[profile]
        for s in cfg.ladder(role, profile)
    }
    for role in EXAMINER_ROLES:
        examiners = {family(s.model) for s in cfg.ladder(role, profile)}
        assert examiners, f"{role} has no models in {profile}"
        assert not examiners & agents, (
            f"{role} shares a family with agents in {profile}: {examiners & agents}"
        )


def test_long_context_role_starts_on_a_provider_without_a_tight_limit() -> None:
    """The analyst reads the whole interview, so its first model must not be a small-context one."""
    cfg = load_roles()
    first = cfg.ladder("analyst", "free")[0]
    assert cfg.providers[first.provider].max_input_tokens is None


def test_unknown_provider_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "roles.yaml"
    bad.write_text(
        "providers:\n  groq: {base_url: 'https://x', key_env: GROQ_API_KEY}\n"
        "profiles:\n  free: {'*': [nosuch/model]}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="nosuch"):
        load_roles(bad)


def test_unknown_profile_and_role_are_errors(tmp_path: Path) -> None:
    cfg = load_roles()
    with pytest.raises(ConfigError, match="профил"):
        cfg.ladder("analyst", "premium")
    no_wildcard = tmp_path / "roles.yaml"
    no_wildcard.write_text(
        "providers:\n  groq: {base_url: 'https://x', key_env: GROQ_API_KEY}\n"
        "profiles:\n  free: {analyst: [groq/m]}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="рол"):
        load_roles(no_wildcard).ladder("nobody", "free")


def test_profile_comes_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQGRAPH_PROFILE", "local")
    cfg = load_roles()
    assert cfg.ladder("analyst")[0].provider == "ollama"


def test_the_simulated_client_has_its_own_temperature(tmp_path: Path) -> None:
    cfg = load_roles()
    assert cfg.temperature("stakeholder") == 0.7  # 03_agents: the client talks like a person
    assert cfg.temperature("analyst") == cfg.defaults.temperature
    bad = tmp_path / "roles.yaml"
    from reqgraph.llm.config import ROLES_YAML

    text = ROLES_YAML.read_text(encoding="utf-8")
    bad.write_text(text.replace("temperature: 0.7", "temperature: 5"), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_roles(bad)


@pytest.mark.parametrize("profile", ["free", "cheap", "local", "byok", "polza"])
def test_every_profile_has_an_embedding_model(profile: str) -> None:
    step = load_roles().embedding(profile)
    assert step.provider in load_roles().providers
    with pytest.raises(ConfigError, match="эмбеддингов"):
        load_roles().embedding("nope")


@pytest.mark.parametrize("profile", ["free", "cheap"])
def test_simulator_and_judge_run_on_paid_qwen_27b(profile: str) -> None:
    """Author's decision 02.11 (T-309): Qwen3.8-27B through OpenRouter, Groq as the free reserve."""
    cfg = load_roles()
    for role in EXAMINER_ROLES:
        assert cfg.ladder(role, profile)[0].id == "openrouter/qwen/qwen3.8-27b"


def test_own_price_list_covers_paid_models_unknown_to_genai_prices() -> None:
    cfg = load_roles()
    qwen = Step.parse("openrouter/qwen/qwen3.8-27b")
    assert cfg.price(qwen, 1_000_000, 1_000_000) == pytest.approx(0.15 + 1.875)
    assert cfg.price(qwen, 2000, 400) == pytest.approx((2000 * 0.15 + 400 * 1.875) / 1e6)
    assert cfg.price(Step.parse("groq/qwen/qwen3.8-27b"), 10, 10) is None


def test_model_settings_give_extra_body_to_one_model() -> None:
    """T-310: a provider's request parameters (OpenRouter `reasoning`) per model, not in code."""
    from reqgraph.llm.config import RolesConfig

    data = load_roles().model_dump()
    data["model_settings"] = {
        "openrouter/qwen/qwen3.8-27b": {"extra_body": {"reasoning": {"enabled": False}}}
    }
    cfg = RolesConfig.model_validate(data)
    assert cfg.extra_body(Step.parse("openrouter/qwen/qwen3.8-27b")) == {
        "reasoning": {"enabled": False}
    }
    assert cfg.extra_body(Step.parse("groq/qwen/qwen3.8-27b")) is None
    data["model_settings"] = {"nowhere/model": {"extra_body": {}}}
    with pytest.raises(ValueError, match="nowhere"):
        RolesConfig.model_validate(data)


def test_the_byok_profile_runs_every_role_on_openrouter_only() -> None:
    """T-503, author's decision 19.11: a user's own key pays for every call of the run; no step
    falls back to a provider whose key is ours."""
    cfg = load_roles()
    for role in [*ROLES, "*", "modeler_views"]:
        assert {s.provider for s in cfg.ladder(role, "byok")} == {"openrouter"}, role


def test_polza_has_the_models_of_cheap_on_another_provider() -> None:
    """Author 24.12: while OpenRouter is banned, the same three models through Polza.ai; cheap
    itself stays on OpenRouter as the reserve."""
    cfg = load_roles()
    for role in ("analyst", "interviewer", "modeler", "stakeholder", "judge"):
        cheap = [s.model for s in cfg.ladder(role, "cheap")]
        polza = [s.model for s in cfg.ladder(role, "polza")]
        assert polza == cheap, role
        assert cfg.ladder(role, "polza")[0].provider == "polza"
        assert cfg.ladder(role, "cheap")[0].provider == "openrouter"
    assert cfg.embedding("polza").model == cfg.embedding("cheap").model
    qwen = Step.parse("polza/qwen/qwen3.8-27b")
    assert cfg.extra_body(qwen) == cfg.extra_body(Step.parse("openrouter/qwen/qwen3.8-27b"))
    assert not cfg.is_free(qwen)


def test_rouble_prices_are_kept_in_dollars() -> None:
    cfg = load_roles()
    assert cfg.rub_per_usd is not None
    qwen = Step.parse("polza/qwen/qwen3.8-27b")
    assert cfg.price(qwen, 1_000_000, 1_000_000) == pytest.approx((9.90 + 43.31) / cfg.rub_per_usd)


def test_rouble_prices_without_a_rate_are_rejected() -> None:
    from pydantic import ValidationError
    from reqgraph.llm.config import RolesConfig

    data = load_roles().model_dump()
    data["rub_per_usd"] = None
    with pytest.raises(ValidationError, match="rub_per_usd"):
        RolesConfig.model_validate(data)


def test_a_rouble_bill_without_a_rate_is_rejected() -> None:
    from pydantic import ValidationError
    from reqgraph.llm.config import RolesConfig

    data = load_roles().model_dump()
    data["rub_per_usd"] = None
    data["prices"] = {k: v for k, v in data["prices"].items() if v["currency"] != "RUB"}
    assert data["providers"]["polza"]["billed"] == {"field": "cost_rub", "currency": "RUB"}
    with pytest.raises(ValidationError, match="rub_per_usd"):
        RolesConfig.model_validate(data)


def test_the_launch_rate_replaces_rub_per_usd_without_touching_roles_yaml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = ROLES_YAML.read_bytes()
    monkeypatch.setenv("REQGRAPH_RUB_PER_USD", "95.5")
    assert load_roles().rub_per_usd == pytest.approx(95.5)
    assert ROLES_YAML.read_bytes() == before
    monkeypatch.setenv("REQGRAPH_RUB_PER_USD", "0")
    with pytest.raises(ConfigError, match="больше нуля"):
        load_roles()
