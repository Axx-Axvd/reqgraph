"""The final matrix of S6 (T-602, author's decision 27.12): `matrix --final` and its locks. Test
scenarios here are copies of dev-01 under a tmp root: the real test files are never opened."""

import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic_ai.embeddings import TestEmbeddingModel
from reqgraph_evals import final
from reqgraph_evals import scenario as scenario_files
from reqgraph_evals.metrics import harness

from .test_interview_eval import agents, simulator
from .test_metrics import judge_first

pytestmark = pytest.mark.anyio

APPROVED = "# План\n\n> **Утверждён автором 20.01.2027**\n\nтекст\n"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """dev-01 and its copy test-01, sealed like the real test scenarios."""
    root = tmp_path / "scenarios"
    source = scenario_files.SCENARIOS / "dev-01"
    shutil.copytree(source, root / "dev-01")
    shutil.copytree(source, root / "test-01")
    info = root / "test-01" / "scenario.yaml"
    text = info.read_text(encoding="utf-8").replace("id: dev-01", "id: test-01")
    info.write_text(text.replace("split: dev", "split: test"), encoding="utf-8")
    (root / scenario_files.MANIFEST).write_text(scenario_files.manifest(root), encoding="utf-8")
    return root


@pytest.fixture
def plan(tmp_path: Path) -> Path:
    path = tmp_path / "analysis-plan.md"
    path.write_text(APPROVED, encoding="utf-8")
    return path


def ok(_: Path) -> bool:
    return True


def test_the_locks_open_for_named_test_scenarios_a_whole_seal_and_an_approved_plan(
    root: Path, plan: Path
) -> None:
    assert final.problems(["test-01"], root=root, plan=plan, committed=ok) == []
    stamp = final.stamp(root=root, plan=plan)
    assert stamp.plan_approved == "20.01.2027" and len(stamp.seal_sha256) == 64
    assert stamp.seal_sha256 in stamp.line() and stamp.plan_sha256 in stamp.line()


@pytest.mark.parametrize(
    ("scenarios", "why"),
    [
        (None, "перечисляются явно"),
        ([], "перечисляются явно"),
        (["test-01", "dev-01"], "только test-сценарии: dev-01"),
        (["test-01", "test-99"], "нет таких test-сценариев: test-99"),
    ],
)
def test_the_scenarios_are_named_and_all_of_them_are_test_ones(
    root: Path, plan: Path, scenarios: list[str] | None, why: str
) -> None:
    found = final.problems(scenarios, root=root, plan=plan, committed=ok)
    assert len(found) == 1 and why in found[0]


def test_a_changed_test_scenario_breaks_the_seal(root: Path, plan: Path) -> None:
    brief = root / "test-01" / "brief.md"
    brief.write_text(brief.read_text(encoding="utf-8") + "\nещё строка\n", encoding="utf-8")
    found = final.problems(["test-01"], root=root, plan=plan, committed=ok)
    assert len(found) == 1 and "печать test-сценариев нарушена" in found[0]


def test_no_seal_is_a_problem(root: Path, plan: Path) -> None:
    (root / scenario_files.MANIFEST).unlink()
    found = final.problems(["test-01"], root=root, plan=plan, committed=ok)
    assert len(found) == 1 and "нет печати" in found[0]


def test_the_plan_must_be_approved_and_committed(root: Path, plan: Path) -> None:
    plan.write_text("# План\n\n> **Статус:** черновик\n", encoding="utf-8")
    found = final.problems(["test-01"], root=root, plan=plan, committed=lambda _: False)
    assert len(found) == 2
    assert "не утверждён" in found[0] and "не закоммичен" in found[1]


def test_roles_yaml_holds_the_models_frozen_for_s6() -> None:
    """T-601: a change of the S6 profile in roles.yaml turns CI red until a new version."""
    assert final.models_sha256() == final.MODELS_FROZEN_SHA256


def test_only_the_frozen_profile_counts_and_the_rate_is_not_part_of_it(tmp_path: Path) -> None:
    roles = tmp_path / "roles.yaml"
    text = final.ROLES_YAML.read_text(encoding="utf-8")
    roles.write_text(text.replace("rub_per_usd: 80", "rub_per_usd: 101.5"), encoding="utf-8")
    assert final.models_sha256(roles) == final.MODELS_FROZEN_SHA256
    other = text.replace(
        '"*": [openrouter/deepseek/deepseek-v4-flash]   # every call',
        '"*": [openrouter/deepseek/deepseek-v4-pro]   # every call',
    )
    assert other != text
    roles.write_text(other, encoding="utf-8")
    assert final.models_sha256(roles) == final.MODELS_FROZEN_SHA256
    changed = text.replace("polza/qwen/qwen3.8-27b]", "polza/qwen/qwen3.9-32b]", 1)
    assert changed != text
    roles.write_text(changed, encoding="utf-8")
    assert final.models_sha256(roles) != final.MODELS_FROZEN_SHA256


def test_the_final_matrix_needs_the_frozen_profile_and_models(
    root: Path, plan: Path, tmp_path: Path
) -> None:
    found = final.problems(["test-01"], root=root, plan=plan, committed=ok, profile="cheap")
    assert len(found) == 1 and "замороженном профиле polza" in found[0]
    found = final.problems(["test-01"], root=root, plan=plan, committed=ok, frozen="0" * 64)
    assert len(found) == 1 and "изменён после заморозки" in found[0]
    assert final.stamp(root=root, plan=plan).models_sha256 == final.MODELS_FROZEN_SHA256


def test_git_clean_needs_the_committed_version_on_disk(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    path = repo / "analysis-plan.md"
    path.write_text(APPROVED, encoding="utf-8")
    assert not final.git_clean(path)  # untracked
    git("add", path.name)
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "plan")
    assert final.git_clean(path)
    path.write_text(APPROVED + "правка\n", encoding="utf-8")
    assert not final.git_clean(path)


async def test_the_final_flag_reaches_every_place_that_opens_a_scenario(
    root: Path, tmp_path: Path
) -> None:
    """The interview, the one-shot and the judge load the scenario: each needs final=True."""
    cases = [harness.RunInputs("test-01", "cooperative", m) for m in ("M1", "B1")]

    async def run(final_flag: bool) -> list[harness.Result]:
        task = harness.run_task(
            max_turns=2,
            runs=tmp_path / f"runs-{final_flag}",
            models=agents(),
            sim_model=simulator(["H-013"]),
            root=root,
            final=final_flag,
        )
        results, _ = await harness.evaluate(
            cases,
            task,
            judge_model=judge_first(),
            embedder=TestEmbeddingModel(),
            root=root,
            final=final_flag,
        )
        return results

    opened = await run(True)
    assert [r.error for r in opened] == ["", ""] and all(r.hidden for r in opened)
    sealed = await run(False)
    assert all("финальной матрицы" in r.error for r in sealed)


def test_the_cli_refuses_the_final_matrix_while_a_lock_is_shut(root: Path, plan: Path) -> None:
    from reqgraph_evals.cli import app
    from typer.testing import CliRunner

    plan.write_text("# План\n", encoding="utf-8")  # not approved
    args = ["matrix", "--profile", "free", "--final", "--root", str(root), "--plan", str(plan)]
    refused = CliRunner().invoke(app, [*args, "--scenarios", "test-01"])
    assert refused.exit_code == 2 and "не утверждён" in refused.output
    unnamed = CliRunner().invoke(app, args)
    assert unnamed.exit_code == 2 and "перечисляются явно" in unnamed.output


def test_the_rescore_of_a_final_launch_needs_the_frozen_profile(tmp_path: Path) -> None:
    from reqgraph_evals.cli import app
    from typer.testing import CliRunner

    progress = tmp_path / "results-x.progress.jsonl"
    progress.write_text("", encoding="utf-8")
    args = ["matrix-rescore", str(progress), "--match", "x", "--profile", "cheap", "--final"]
    refused = CliRunner().invoke(app, args)
    assert refused.exit_code == 2 and "замороженном профиле polza" in refused.output
