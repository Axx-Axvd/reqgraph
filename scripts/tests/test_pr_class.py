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
        ("scripts/**", "scripts/tests/test_x.py", True),
        ("CLAUDE.md", "docs/CLAUDE.md", False),
    ],
)
def test_globs_keep_star_inside_one_directory(pattern: str, path: str, hit: bool) -> None:
    assert pr_class.matches(path, [pattern]) is hit


def test_documents_only_are_auto_docs() -> None:
    assert cls(["docs/setup/deploy.md", "CHANGELOG.md", "apps/web/README.md"]) == "auto-docs"


def test_ordinary_code_with_docs_is_auto_code() -> None:
    files = [
        "packages/core/src/reqgraph/checks/sch.py",
        "packages/core/tests/checks/test_sch.py",
        "docs/setup/deploy.md",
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
    assert cls(["docs/setup/deploy.md", "scripts/doctor.py", path]) == "author"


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


MANIFESTS = ["packages/core/pyproject.toml", "uv.lock"]


def dep(name: str, kind: str, prev: str) -> dict[str, str]:
    return {
        "dependencyName": name,
        "updateType": f"version-update:semver-{kind}",
        "prevVersion": prev,
    }


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ([dep("psycopg", "patch", "3.3.7")], "auto-deps"),
        ([dep("@types/node", "minor", "22.20.5")], "auto-deps"),
        ([dep("uv-build", "minor", "0.13.5")], "author"),
        ([dep("supabase", "major", "2.121.0")], "author"),
        ([dep("pm4py", "patch", "2.7.23.11")], "author"),
        ([dep("ruff", "patch", "0.17.8"), dep("x", "minor", "")], "author"),
        ([dep("httpx", "minor", "1.2.0"), dep("anyio", "minor", "0.9.1")], "author"),
        ([], "author"),
    ],
)
def test_dependabot_by_every_update(updates: list[dict[str, str]], expected: str) -> None:
    assert pr_class.classify(MANIFESTS, "dependabot[bot]", RULES, updates).pr_class == expected


def test_a_dependabot_actions_bump_edits_workflows_and_goes_to_the_author() -> None:
    updates = [dep("actions/checkout", "minor", "7.0.0")]
    verdict = pr_class.classify([".github/workflows/ci.yml"], "dependabot[bot]", RULES, updates)
    assert verdict.pr_class == "author"


def test_a_file_pushed_by_hand_into_a_dependabot_branch_goes_to_the_author() -> None:
    updates = [dep("psycopg", "patch", "3.3.7")]
    files = [*MANIFESTS, "scripts/doctor.py"]
    assert pr_class.classify(files, "dependabot[bot]", RULES, updates).pr_class == "author"


@pytest.mark.parametrize(
    "path",
    ["scripts/pr_class.py", "scripts/tests/test_pr_class.py", "docs/backlog.md", "docs/journal.md"],
)
def test_the_classifier_and_the_experiment_records_are_author(path: str) -> None:
    assert cls([path]) == "author"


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


def test_main_reads_dependabot_updates_from_json(tmp_path: Path) -> None:
    import json

    files = tmp_path / "files.txt"
    files.write_text("uv.lock\n", encoding="utf-8")
    updates = tmp_path / "updates.json"
    updates.write_text(json.dumps([dep("psycopg", "patch", "3.3.7")]), encoding="utf-8")
    args = ["--files", str(files), "--author", "dependabot[bot]", "--updates", str(updates)]
    assert pr_class.main(args) == 0
    updates.write_text("", encoding="utf-8")
    assert pr_class.main(args) == 1


# fetch-metadata leaves prevVersion and newVersion empty for a group update: the log of
# After PR #180 (group python-minor): the real fetch-metadata fields the classifier reads; the body
# has the PR's two «Updates» lines plus a made-up quoted line that must not count.
GROUP_180 = [
    {
        "dependencyName": "pydantic",
        "updateType": "version-update:semver-patch",
        "prevVersion": "",
        "newVersion": "",
        "dependencyGroup": "python-minor",
    },
    {
        "dependencyName": "uvicorn",
        "updateType": "version-update:semver-minor",
        "prevVersion": "",
        "newVersion": "",
        "dependencyGroup": "python-minor",
    },
]
BODY_180 = (
    "Bumps the python-minor group with 2 updates in the / directory: "
    "[pydantic](https://github.com/pydantic/pydantic) and "
    "[uvicorn](https://github.com/Kludex/uvicorn).\n\n"
    "Updates `pydantic` from 2.14.1 to 2.14.4\n"
    "<details>\n<summary>Release notes</summary>\n"
    "<blockquote>\n> Updates `uvicorn` from 1.0.0 to 1.1.0\n</blockquote>\n</details>\n\n"
    "Updates `uvicorn` from 0.54.0 to 0.58.0\n"
)


def group(*items: tuple[str, str]) -> list[dict[str, str]]:
    return [{**dep(name, kind, ""), "newVersion": ""} for name, kind in items]


def test_a_group_minor_of_a_stable_version_takes_the_version_from_the_body() -> None:
    updates = group(("pydantic", "minor"))
    body = "Updates `pydantic` from 2.14.1 to 2.15.0\n"
    verdict = pr_class.classify(MANIFESTS, "dependabot[bot]", RULES, updates, body)
    assert verdict.pr_class == "auto-deps"
    assert verdict.reasons == ["pydantic: minor"]


def test_a_body_with_windows_line_ends_is_read_too() -> None:
    body = "Bumps pydantic.\r\n\r\nUpdates `pydantic` from 2.14.1 to 2.15.0\r\n<details>\r\n"
    assert pr_class.body_versions(body) == {"pydantic": ("2.14.1", "2.15.0")}


def test_pr_180_stays_author_because_uvicorn_is_0x() -> None:
    verdict = pr_class.classify(MANIFESTS, "dependabot[bot]", RULES, GROUP_180, BODY_180)
    assert verdict.pr_class == "author"
    assert verdict.reasons == ["uvicorn: minor у версии 0.54.0 — по сути мажор"]


@pytest.mark.parametrize(
    "body",
    [
        "",
        "Updates `pydantic-core` from 2.14.1 to 2.15.0\n",  # another package
        "> Updates `pydantic` from 2.14.1 to 2.15.0\n",  # quoted release notes
        "See: Updates `pydantic` from 2.14.1 to 2.15.0\n",  # not at the start of a line
        # two different versions of one package: ambiguous
        "Updates `pydantic` from 2.14.1 to 2.15.0\nUpdates `pydantic` from 0.9.0 to 0.10.0\n",
    ],
)
def test_a_group_minor_without_a_clear_version_in_the_body_stays_author(body: str) -> None:
    verdict = pr_class.classify(
        MANIFESTS, "dependabot[bot]", RULES, group(("pydantic", "minor")), body
    )
    assert verdict.pr_class == "author"
    assert verdict.reasons == ["pydantic: minor, версия неизвестна"]


def test_the_body_does_not_loosen_the_other_rules() -> None:
    def run(files: list[str], name: str, kind: str, body: str) -> str:
        updates = group((name, kind))
        return pr_class.classify(files, "dependabot[bot]", RULES, updates, body).pr_class

    assert run(MANIFESTS, "pm4py", "minor", "Updates `pm4py` from 2.7.1 to 2.8.0\n") == "author"
    assert run(MANIFESTS, "httpx", "major", "Updates `httpx` from 1.2.0 to 2.0.0\n") == "author"
    assert run(MANIFESTS, "anyio", "minor", "Updates `anyio` from 0.9.1 to 0.10.0\n") == "author"
    assert run(MANIFESTS, "x", "", "Updates `x` from 1.0.0 to 1.1.0\n") == "author"
    workflow = [".github/workflows/ci.yml"]
    body = "Updates `actions/checkout` from 7.0.0 to 7.1.0\n"
    assert run(workflow, "actions/checkout", "minor", body) == "author"
    assert run([*MANIFESTS, "scripts/doctor.py"], "httpx", "minor", body) == "author"


def test_main_passes_the_body_to_the_dependabot_classifier(tmp_path: Path) -> None:
    import json

    files = tmp_path / "files.txt"
    files.write_text("uv.lock\n", encoding="utf-8")
    updates = tmp_path / "updates.json"
    updates.write_text(json.dumps(group(("pydantic", "minor"))), encoding="utf-8")
    body = tmp_path / "body.md"
    body.write_text("Updates `pydantic` from 2.14.1 to 2.15.0\n", encoding="utf-8")
    args = ["--files", str(files), "--author", "dependabot[bot]", "--updates", str(updates)]
    assert pr_class.main(args) == 1
    assert pr_class.main([*args, "--body", str(body)]) == 0


def test_a_body_that_changes_the_major_of_a_group_minor_goes_to_the_author() -> None:
    updates = [
        {
            "dependencyName": "pydantic",
            "updateType": "version-update:semver-minor",
            "prevVersion": "",
        }
    ]
    body = "Updates `pydantic` from 2.14.1 to 3.0.0\n"
    verdict = pr_class.classify(MANIFESTS, "dependabot[bot]", RULES, updates, body)
    assert verdict.pr_class == "author"


@pytest.mark.parametrize("prev", ["v0.5.0", "0"])
def test_a_v_prefix_or_a_bare_zero_still_counts_as_0x(prev: str) -> None:
    updates = [
        {"dependencyName": "x", "updateType": "version-update:semver-minor", "prevVersion": prev}
    ]
    assert pr_class.classify(MANIFESTS, "dependabot[bot]", RULES, updates).pr_class == "author"
