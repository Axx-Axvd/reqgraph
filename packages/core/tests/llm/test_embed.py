"""Embeddings without network: an outage is waited out, a client error is not (24.12)."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from pydantic_ai.embeddings import EmbeddingResult
from pydantic_ai.embeddings.settings import EmbeddingSettings
from pydantic_ai.embeddings.test import TestEmbeddingModel
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from reqgraph.llm import embed as embed_mod
from reqgraph.llm.embed import embed, transient

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Flaky(TestEmbeddingModel):
    """Fails with the given errors first, then answers."""

    def __init__(self, errors: list[Exception]) -> None:
        super().__init__(dimensions=3)
        self.errors = errors
        self.calls = 0

    async def embed(
        self,
        inputs: str | Sequence[str],
        *,
        input_type: object,
        settings: EmbeddingSettings | None = None,
    ) -> EmbeddingResult:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return await super().embed(inputs, input_type=input_type, settings=settings)  # type: ignore[arg-type]


@pytest.fixture
def no_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("reqgraph.llm.embed.asyncio.sleep", sleep)
    return waits


def unavailable() -> ModelHTTPError:
    return ModelHTTPError(503, "google/gemini-embedding-001", {"code": "SERVICE_UNAVAILABLE"})


async def test_an_outage_is_waited_out(tmp_path: Path, no_waits: list[float]) -> None:
    model = Flaky([unavailable(), unavailable()])
    vectors = await embed(["Система должна"], model=model, model_id="x/y", cache=tmp_path)
    assert vectors == [[1.0, 1.0, 1.0]]
    assert model.calls == 3 and no_waits == list(embed_mod.RETRY_WAITS_S[:2])


async def test_a_long_outage_still_fails(tmp_path: Path, no_waits: list[float]) -> None:
    model = Flaky([unavailable() for _ in range(len(embed_mod.RETRY_WAITS_S) + 1)])
    with pytest.raises(ModelHTTPError):
        await embed(["Система должна"], model=model, model_id="x/y", cache=tmp_path)
    assert model.calls == len(embed_mod.RETRY_WAITS_S) + 1


async def test_a_client_error_is_not_retried(tmp_path: Path, no_waits: list[float]) -> None:
    model = Flaky([ModelHTTPError(401, "m", "no key")])
    with pytest.raises(ModelHTTPError):
        await embed(["Система должна"], model=model, model_id="x/y", cache=tmp_path)
    assert model.calls == 1 and no_waits == []


def test_which_errors_pass_by_themselves() -> None:
    assert transient(unavailable())
    assert transient(ModelHTTPError(429, "m"))
    assert transient(ModelAPIError("m", "connection lost"))
    assert not transient(ModelHTTPError(400, "m"))
    assert not transient(ValueError("x"))


class Counting(TestEmbeddingModel):
    """Answers like the test model and keeps the size of every request."""

    def __init__(self) -> None:
        super().__init__(dimensions=2)
        self.sizes: list[int] = []

    async def embed(
        self,
        inputs: str | Sequence[str],
        *,
        input_type: object,
        settings: EmbeddingSettings | None = None,
    ) -> EmbeddingResult:
        self.sizes.append(1 if isinstance(inputs, str) else len(inputs))
        return await super().embed(inputs, input_type=input_type, settings=settings)  # type: ignore[arg-type]


async def test_many_texts_go_in_requests_of_at_most_a_batch(tmp_path: Path) -> None:
    """Polza.ai answers 503 to more than 100 inputs (24.12): 230 texts are three requests."""
    model = Counting()
    texts = [f"Требование {i}" for i in range(230)]
    vectors = await embed(texts, model=model, model_id="x/y", cache=tmp_path)
    assert model.sizes == [100, 100, 30] and len(vectors) == 230
