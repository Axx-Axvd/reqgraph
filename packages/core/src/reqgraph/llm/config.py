"""roles.yaml: providers, model ladders per role and profile, defaults and run budget."""

import os
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ROLES_YAML = Path(__file__).with_name("roles.yaml")
DEFAULT_PROFILE = "free"


class ConfigError(ValueError):
    """roles.yaml is invalid or a role/profile does not exist."""


class Billed(BaseModel):
    """Where a provider reports the billed cost of a call: a field of the response's `usage`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    field: str
    currency: Literal["USD", "RUB"] = "USD"


class Provider(BaseModel):
    model_config = ConfigDict(frozen=True)

    base_url: str
    base_url_env: str | None = None
    key_env: str | None
    free: bool = False
    max_input_tokens: int | None = None
    supports_seed: bool = True
    # How structured output is requested: tool call (pydantic-ai default), native JSON schema
    # (response_format) or JSON in the text. None keeps the pydantic-ai default.
    output_mode: Literal["tool", "native", "prompted"] | None = None
    # The provider writes what it billed for a call into `usage` (Polza.ai: `cost_rub`): that sum
    # is the call's cost; the price list stays as `list_cost_usd`. None — the price list only.
    billed: Billed | None = None


class Step(BaseModel):
    """One rung of a ladder: a model at a provider."""

    model_config = ConfigDict(frozen=True)

    provider: str
    model: str

    @property
    def id(self) -> str:
        return f"{self.provider}/{self.model}"

    @classmethod
    def parse(cls, raw: str) -> "Step":
        provider, sep, model = raw.partition("/")
        if not sep or not model:
            raise ConfigError(f"модель «{raw}» должна иметь вид провайдер/модель")
        return cls(provider=provider, model=model)


class Defaults(BaseModel):
    temperature: float = 0.2
    timeout_s: float = 60
    retries: int = Field(default=2, ge=0)
    rate_limit_retries: int = Field(default=3, ge=0)  # waits when every model answered 429
    seed: int | None = 42


class RoleSettings(BaseModel):
    """Settings of one role that differ from the defaults (the simulator answers at 0.7)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    temperature: float | None = Field(default=None, ge=0, le=2)


class Price(BaseModel):
    """Per million tokens, from the provider's price page: USD, or RUB for a provider that bills in
    roubles (Polza.ai) — then roles.yaml gives `rub_per_usd` and costs are kept in USD."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    currency: Literal["USD", "RUB"] = "USD"


class ModelOptions(BaseModel):
    """Request parameters of one model at its provider (T-310), e.g. OpenRouter's `reasoning`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    extra_body: dict[str, Any] | None = None


class Budget(BaseModel):
    run_usd: float = Field(gt=0)
    run_tokens: int = Field(gt=0)


class RolesConfig(BaseModel):
    providers: dict[str, Provider]
    profiles: dict[str, dict[str, list[str]]]
    defaults: Defaults = Defaults()
    role_settings: dict[str, RoleSettings] = {}
    embeddings: dict[str, str] = {}  # profile -> "provider/model" (recall of T-304)
    budget: Budget = Budget(run_usd=0.5, run_tokens=800_000)
    prices: dict[str, Price] = {}  # "provider/model" -> price; models genai-prices does not list
    rub_per_usd: float | None = Field(default=None, gt=0)  # for prices in RUB
    model_settings: dict[str, ModelOptions] = {}  # "provider/model" -> request parameters

    @model_validator(mode="after")
    def _known_providers(self) -> "RolesConfig":
        for profile, roles in self.profiles.items():
            for role, ids in roles.items():
                for raw in ids:
                    step = Step.parse(raw)
                    if step.provider not in self.providers:
                        raise ConfigError(
                            f"{profile}.{role}: неизвестный провайдер «{step.provider}» в «{raw}»"
                        )
        if self.rub_per_usd is None and (
            any(p.currency == "RUB" for p in self.prices.values())
            or any(v.billed and v.billed.currency == "RUB" for v in self.providers.values())
        ):
            raise ConfigError("prices: цены в рублях без rub_per_usd — не пересчитать в доллары")
        for raw in self.model_settings:
            step = Step.parse(raw)
            if step.provider not in self.providers:
                raise ConfigError(
                    f"model_settings: неизвестный провайдер «{step.provider}» в «{raw}»"
                )
        return self

    @cached_property
    def _ladders(self) -> dict[str, dict[str, tuple[Step, ...]]]:
        return {
            profile: {role: tuple(Step.parse(raw) for raw in ids) for role, ids in roles.items()}
            for profile, roles in self.profiles.items()
        }

    def ladder(self, role: str, profile: str | None = None) -> tuple[Step, ...]:
        """Models to try for a role, in order. The "*" entry covers roles not listed explicitly."""
        name = profile or os.environ.get("REQGRAPH_PROFILE") or DEFAULT_PROFILE
        if name not in self._ladders:
            raise ConfigError(
                f"нет профиля «{name}» в roles.yaml (есть: {', '.join(self._ladders)})"
            )
        roles = self._ladders[name]
        steps = roles.get(role) or roles.get("*")
        if not steps:
            raise ConfigError(f"в профиле «{name}» нет роли «{role}» и нет записи «*»")
        return steps

    def temperature(self, role: str) -> float:
        """The role's own temperature, else the default one."""
        own = self.role_settings.get(role)
        if own is not None and own.temperature is not None:
            return own.temperature
        return self.defaults.temperature

    def embedding(self, profile: str | None = None) -> Step:
        """The embedding model of a profile."""
        name = profile or os.environ.get("REQGRAPH_PROFILE") or DEFAULT_PROFILE
        raw = self.embeddings.get(name)
        if raw is None:
            raise ConfigError(f"в roles.yaml нет модели эмбеддингов для профиля «{name}»")
        step = Step.parse(raw)
        if step.provider not in self.providers:
            raise ConfigError(f"embeddings.{name}: неизвестный провайдер «{step.provider}»")
        return step

    def extra_body(self, step: Step) -> dict[str, Any] | None:
        """Extra request parameters of a model (T-310); None if roles.yaml sets none."""
        own = self.model_settings.get(step.id)
        return own.extra_body if own is not None else None

    def price(self, step: Step, input_tokens: int, output_tokens: int) -> float | None:
        """Cost of a call by the own price list; None if the model is not in it."""
        own = self.prices.get(step.id)
        if own is None:
            return None
        cost = (input_tokens * own.input + output_tokens * own.output) / 1_000_000
        return self.usd(cost, own.currency)

    def usd(self, amount: float, currency: Literal["USD", "RUB"]) -> float:
        """An amount in dollars: roubles by `rub_per_usd`."""
        if currency == "USD":
            return amount
        assert self.rub_per_usd is not None  # checked when roles.yaml is read
        return amount / self.rub_per_usd

    def is_free(self, step: Step) -> bool:
        """Free tier provider, or an OpenRouter model whose id ends with ":free"."""
        return self.providers[step.provider].free or step.model.endswith(":free")


def load_roles(path: Path | None = None) -> RolesConfig:
    """Read and validate roles.yaml (the bundled one by default)."""
    source = path or ROLES_YAML
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    try:
        cfg = RolesConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    if (usd := os.environ.get("REQGRAPH_RUN_BUDGET_USD")) is not None:
        cfg.budget = Budget(run_usd=float(usd), run_tokens=cfg.budget.run_tokens)
    # the day's rate set by the launch (the S6 matrix, T-602): roles.yaml itself stays frozen
    if (rate := os.environ.get("REQGRAPH_RUB_PER_USD")) is not None:
        value = float(rate)
        if value <= 0:
            raise ConfigError(f"REQGRAPH_RUB_PER_USD={rate}: курс должен быть больше нуля")
        cfg.rub_per_usd = value
    return cfg
