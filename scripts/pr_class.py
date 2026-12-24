"""Classify a pull request for auto-merge and gate it (CLAUDE.md, «Кто мержит»).

The class comes from the changed paths and the PR author, never from the PR author's own say:

- ``auto-docs`` and ``auto-code`` merge on green CI (code also after the qa-reviewer verdict);
- ``auto-deps`` is a Dependabot patch or minor update (a 0.x minor counts as major);
- ``author`` needs the author's decision: a line ``Approved-by-author: <link>`` in the PR body.

The rules live in ``.github/pr-class.yml``. The gate also fails while the last finished ``ci``
run on main is red or an open issue with the ``merge-pause`` label exists (an experiment run is
going), unless the PR has the ``fix-main`` label. Run in CI by
``.github/workflows/pr-class.yml``:

    uv run --no-project --with pyyaml python scripts/pr_class.py --files changed.txt \
        --author <login> [--update-type version-update:semver-minor] [--prev-version 1.2.3] \
        [--dependencies a,b] [--body body.md] [--labels a,b] [--main-ci success]

Prints the verdict in Russian (also to $GITHUB_STEP_SUMMARY when set). Exit code 1 when blocked.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

RULES = Path(__file__).resolve().parent.parent / ".github" / "pr-class.yml"
DEPENDABOT = "dependabot[bot]"
APPROVAL = re.compile(r"^Approved-by-author:\s*https://\S+", re.MULTILINE)
GREEN_MAIN = {"success", ""}  # "" — no finished run yet


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """``*`` stays inside one directory, ``**/`` spans any directories (or none)."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + r"\Z")


def matches(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


@dataclass
class Verdict:
    pr_class: str
    reasons: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)


def classify(
    files: list[str],
    author: str,
    rules: dict[str, Any],
    update_type: str = "",
    prev_version: str = "",
    dependencies: list[str] | None = None,
) -> Verdict:
    if author == DEPENDABOT:
        return _classify_dependabot(rules, update_type, prev_version, dependencies or [])
    author_files = [f for f in files if matches(f, rules["author"])]
    unknown = [
        f
        for f in files
        if f not in author_files and not matches(f, rules["docs"]) and not matches(f, rules["code"])
    ]
    if author_files or unknown:
        reasons = [f"решение автора: {f}" for f in author_files[:5]]
        reasons += [f"нет в таблице классов: {f}" for f in unknown[:5]]
        return Verdict("author", reasons)
    code = [f for f in files if not matches(f, rules["docs"])]
    if code:
        return Verdict("auto-code", [f"код: {f}" for f in code[:5]])
    return Verdict("auto-docs", ["только документы"])


def _classify_dependabot(
    rules: dict[str, Any], update_type: str, prev_version: str, dependencies: list[str]
) -> Verdict:
    listed = set(rules.get("dependabot", {}).get("author_dependencies", []))
    held = sorted(listed.intersection(dependencies))
    if held:
        return Verdict("author", [f"зависимость только с решением автора: {', '.join(held)}"])
    if update_type.endswith("semver-patch"):
        return Verdict("auto-deps", ["Dependabot, patch"])
    if update_type.endswith("semver-minor"):
        if prev_version.startswith("0."):
            return Verdict("author", [f"Dependabot, minor у версии {prev_version} — по сути мажор"])
        return Verdict("auto-deps", ["Dependabot, minor"])
    return Verdict("author", [f"Dependabot, {update_type or 'тип обновления неизвестен'}"])


def gate(verdict: Verdict, body: str, labels: list[str], main_ci: str, paused: str = "") -> Verdict:
    if paused and "fix-main" not in labels:
        verdict.blocked.append(f"пауза слияний: {paused}")
    if main_ci not in GREEN_MAIN and "fix-main" not in labels:
        verdict.blocked.append(
            f"main красный (последний ci: {main_ci}): сливается только PR с меткой fix-main"
        )
    if verdict.pr_class == "author" and not APPROVAL.search(body):
        verdict.blocked.append(
            "класс author: в описании PR нет строки "
            "«Approved-by-author: <ссылка на решение автора>»"
        )
    return verdict


def report(verdict: Verdict) -> str:
    head = "заблокирован" if verdict.blocked else "можно сливать после ci"
    lines = [f"### Класс PR: {verdict.pr_class} — {head}", ""]
    lines += [f"- {r}" for r in verdict.reasons]
    lines += [f"- **стоп:** {b}" for b in verdict.blocked]
    return "\n".join(lines) + "\n"


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--files", type=Path, required=True, help="changed paths, one per line")
    p.add_argument("--author", required=True)
    p.add_argument("--update-type", default="")
    p.add_argument("--prev-version", default="")
    p.add_argument("--dependencies", default="", help="comma-separated dependency names")
    p.add_argument("--body", type=Path, help="PR body")
    p.add_argument("--labels", default="")
    p.add_argument("--main-ci", default="")
    p.add_argument("--paused", default="", help="title of the open merge-pause issue, if any")
    p.add_argument("--rules", type=Path, default=RULES)
    a = p.parse_args(argv)

    rules = yaml.safe_load(a.rules.read_text(encoding="utf-8"))
    files = [f.strip() for f in a.files.read_text(encoding="utf-8").splitlines() if f.strip()]
    body = a.body.read_text(encoding="utf-8") if a.body and a.body.exists() else ""
    verdict = classify(files, a.author, rules, a.update_type, a.prev_version, _csv(a.dependencies))
    verdict = gate(verdict, body, _csv(a.labels), a.main_ci, a.paused)
    text = report(verdict)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text)
    return 1 if verdict.blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
