"""scripts/pr_class.py: the class comes from paths and author; the gate stops red main."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pr_class

RULES = yaml.safe_load(pr_class.RULES.read_text(encoding="utf-8"))
APPROVED = "Approved-by-author: https://claude.ai/code/project/x?thread=y\n"


def cls(files: list[str], author: str = "Axx-Axvd", **kw: str) -> str:
    return pr_class.classify(files, author, RULES, **kw).pr_class  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("pattern", "path", "hit"),
    [
        ("*.md", "README.md", True),
        ("*.md", "docs/journal.md", False),
        ("docs/**", "docs/adr/001.md", True),
        ("**/prompts/**", "packages/core/src/reqgraph/agents/prompts/analyst/system.md", True),
        ("**/pyproject.toml", "pyproject.toml", True),
        ("**/pyproject.toml", "apps/api/pyproject.toml", True),
        ("CLAUDE.md", "docs/CLAUDE.md", False),
    ],
)
def test_globs_keep_star_inside_one_directory(pattern: str, path: str, hit: bool) -> None:
    assert pr_class.matches(path, [pattern]) is hit


def test_documents_only_are_auto_docs() -> None:
    assert cls(["docs/backlog.md", "CHANGELOG.md", "apps/web/README.md"]) == "auto-docs"


def test_ordinary_code_with_docs_is_auto_code() -> None:
    files = [
        "packages/core/src/reqgraph/checks/sch.py",
        "packages/core/tests/checks/test_sch.py",
        "docs/journal.md",
    ]
    assert cls(files) == "auto-code"


@pytest.mark.parametrize(
    "path",
    [
        "CLAUDE.md",
        ".claude/agents/README.md",
        "docs/prompts/task.md",
        "docs/adr/019-x.md",
        "evals/reqgraph_evals/archive.py",
        "evals/validity/analysis-plan.md",
        "packages/core/src/reqgraph/llm/roles.yaml",
        "packages/core/tests/cassettes/test_x.yaml",
        "supabase/migrations/20261224_x.sql",
        ".github/workflows/ci.yml",
        "uv.lock",
        "apps/web/package.json",
        "apps/api/Dockerfile",
        "examples/garage61/reqgraph.yaml",
    ],
)
def test_one_author_file_makes_the_whole_pr_author(path: str) -> None:
    assert cls(["docs/journal.md", "scripts/doctor.py", path]) == "author"


def test_a_path_missing_from_the_table_is_author() -> None:
    assert cls([".pre-commit-config.yaml"]) == "author"


def test_pr_174_would_be_author() -> None:
    files = [
        "evals/pyproject.toml",
        "evals/reqgraph_evals/archive.py",
        "evals/tests/test_archive.py",
        "uv.lock",
    ]
    assert cls(files) == "author"


@pytest.mark.parametrize(
    ("update_type", "prev", "deps", "expected"),
    [
        ("version-update:semver-patch", "3.3.7", "psycopg", "auto-deps"),
        ("version-update:semver-minor", "22.20.5", "@types/node", "auto-deps"),
        ("version-update:semver-minor", "0.13.5", "uv-build", "author"),
        ("version-update:semver-major", "2.121.0", "supabase", "author"),
        ("version-update:semver-patch", "2.7.23.11", "pm4py", "author"),
        ("", "", "", "author"),
    ],
)
def test_dependabot_by_update_type(update_type: str, prev: str, deps: str, expected: str) -> None:
    verdict = pr_class.classify(
        [".github/workflows/ci.yml", "uv.lock"], "dependabot[bot]", RULES, update_type, prev, [deps]
    )
    assert verdict.pr_class == expected


def test_author_class_needs_the_approval_line() -> None:
    blocked = pr_class.gate(pr_class.Verdict("author"), "no line", [], "success")
    assert blocked.blocked and "Approved-by-author" in blocked.blocked[0]
    assert not pr_class.gate(pr_class.Verdict("author"), APPROVED, [], "success").blocked


def test_red_main_stops_everything_but_fix_main() -> None:
    assert pr_class.gate(pr_class.Verdict("auto-docs"), "", [], "failure").blocked
    assert not pr_class.gate(pr_class.Verdict("auto-docs"), "", ["fix-main"], "failure").blocked
    assert not pr_class.gate(pr_class.Verdict("auto-docs"), "", [], "").blocked


def test_main_writes_the_summary_and_exits_1_when_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = tmp_path / "files.txt"
    files.write_text("CLAUDE.md\n", encoding="utf-8")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = ["--files", str(files), "--author", "Axx-Axvd", "--main-ci", "success"]
    assert pr_class.main(args) == 1
    assert "Класс PR: author" in summary.read_text(encoding="utf-8")
    body = tmp_path / "body.md"
    body.write_text(APPROVED, encoding="utf-8")
    assert pr_class.main(["--files", str(files), "--author", "x", "--body", str(body)]) == 0


def test_a_merge_pause_stops_everything_but_fix_main() -> None:
    paused = pr_class.gate(pr_class.Verdict("auto-docs"), "", [], "success", "dev-прогон")
    assert paused.blocked and "пауза" in paused.blocked[0]
    assert not pr_class.gate(
        pr_class.Verdict("auto-docs"), "", ["fix-main"], "success", "dev-прогон"
    ).blocked
