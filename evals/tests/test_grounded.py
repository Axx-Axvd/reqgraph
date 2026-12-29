"""T-611: groundedness of the requirements, counted by code from the graph."""

import csv
from pathlib import Path

import pytest
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.patch import GraphPatch
from reqgraph.graph.store import FileStore
from reqgraph.graph.store.config import ProjectConfig
from reqgraph.graph.store.project import Project
from reqgraph_evals import cli
from reqgraph_evals.metrics import grounded, harness
from reqgraph_evals.metrics.quality import quality
from typer.testing import CliRunner

GARAGE61 = Path(__file__).resolve().parents[2] / "examples" / "garage61"


def _turn(tmp: str, role: str) -> dict[str, object]:
    return {"op": "add", "kind": "TURN", "tmp_id": tmp, "fields": {"role": role, "text": tmp}}


def _fr(tmp: str, *, assumption: bool = False) -> dict[str, object]:
    fields = {"title": tmp, "statement": f"Система должна {tmp}.", "assumption": assumption}
    return {"op": "add", "kind": "FR", "tmp_id": tmp, "fields": fields}


def _link(src: str, dst: str) -> dict[str, object]:
    return {"op": "link", "from": src, "rel": "derived_from", "to": dst}


def _graph() -> ArtifactGraph:
    """The brief, a question and its answer; requirements from each source and none."""
    ops = [
        _turn("b0", "client"),
        _turn("q1", "agent"),
        _turn("a1", "client"),
        _fr("brief"),
        _fr("answer"),
        _fr("both"),
        _fr("asked"),
        _fr("nothing"),
        _fr("guess", assumption=True),
        _link("brief", "b0"),
        _link("answer", "a1"),
        _link("both", "b0"),
        _link("both", "a1"),
        _link("asked", "q1"),
    ]
    patch = GraphPatch.model_validate({"ops": ops})
    return ArtifactGraph.empty().apply(patch, actor="agent").graph


def test_grounded_counts_client_turns_and_the_brief_and_leaves_assumptions_out() -> None:
    g = grounded.grounded(_graph())
    assert (g.requirements, g.assumptions, g.sourced) == (6, 1, 3)
    assert (g.from_brief, g.agent_only, g.no_source) == (1, 1, 1)
    assert g.grounded == 0.6  # 3 of the 5 that are not assumptions


def test_a_graph_without_requirements_has_nothing_to_measure() -> None:
    assert grounded.grounded(ArtifactGraph.empty()).grounded is None


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_quality_of_a_project_carries_grounded(anyio_backend: str) -> None:
    q = await quality(GARAGE61)
    assert q.grounded is not None and 0 < q.grounded <= 1 and isinstance(q.assumptions, int)


def _results(path: Path, rows: list[dict[str, str]]) -> None:
    names = ["run", "scenario", "character", "method", "repeat", "it_level", "recall", "matched"]
    names.append("error")
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=names)
        writer.writeheader()
        writer.writerows(rows)


def test_the_command_rescores_a_saved_matrix_from_its_projects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports, runs = tmp_path / "reports", tmp_path / "projects"
    reports.mkdir()
    project = runs / "M2" / "dev-01-cooperative-r1"
    config = ProjectConfig.model_validate({"project": {"id": "dev-01", "name": "dev-01"}})
    FileStore(project).save(Project(project, config, _graph()))
    row = {"scenario": "dev-01", "character": "cooperative", "repeat": "1", "it_level": "3"}
    _results(
        reports / "results-x.csv",
        [
            {
                **row,
                "run": "dev-01-cooperative-M2-r1",
                "method": "M2",
                "recall": "0.5",
                "matched": "2",
                "error": "",
            },
            {
                **row,
                "run": "dev-01-cooperative-M1-r1",
                "method": "M1",
                "recall": "0",
                "matched": "",
                "error": "boom",
            },
        ],
    )
    monkeypatch.setattr(cli, "REPORTS", reports)
    out = CliRunner().invoke(cli.app, ["grounded", "results-x", "--runs", str(runs)])
    assert out.exit_code == 0, out.output
    text = (reports / "grounded-x.md").read_text(encoding="utf-8")
    assert "| M2 | 1 | 50% | 60.0% | 60.0% | 6.0 | 16.7% | 20.0% | 3.0 |" in text
    assert "Исключено прогонов: 1." in text and "во всех" not in text
    with (reports / "grounded-x.csv").open(encoding="utf-8") as fh:
        saved = list(csv.DictReader(fh))
    assert saved[0]["grounded"] == "0.6" and saved[0]["no_source"] == "1"


def test_the_command_needs_the_results_and_the_projects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "REPORTS", tmp_path)
    out = CliRunner().invoke(cli.app, ["grounded", "results-none", "--runs", str(tmp_path)])
    assert out.exit_code == 2


def test_results_carry_grounded_and_the_summary_shows_it() -> None:
    old = harness.Result("a", "dev-01", "cooperative", "M2", 1)
    new = harness.Result("b", "dev-01", "cooperative", "M2", 1, grounded=0.9, assumptions=2)
    assert "grounded" in harness.RESULT_FIELDS and "assumptions" in harness.RESULT_FIELDS
    text = harness.summary_markdown([old, new])
    assert "| Обоснованных |" in text and "| 90% |" in text and "| — |" in text
