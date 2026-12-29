"""Classify a pull request for auto-merge and gate it (CLAUDE.md, «Кто мержит»).

The class comes from the changed paths and the PR author, never from the PR author's own say:

- ``auto-docs`` and ``auto-code`` merge on green CI (code also after the qa-reviewer verdict);
- ``auto-deps`` is a Dependabot PR where every update is a patch or a minor (a 0.x minor counts
  as major) and only manifests and lock files change;
- ``author`` needs the author's decision: a line ``Approved-by-author: <link>`` in the PR body.

The rules live in ``.github/pr-class.yml``. The gate also fails while the last finished ``ci``
run on main is red or an open issue with the ``merge-pause`` label exists (an experiment run is
going), unless the PR has the ``fix-main`` label. Run in CI by
``.github/workflows/pr-class.yml``:

    uv run --no-project --with pyyaml python scripts/pr_class.py --files changed.txt \
        --author <login> [--updates updates.json] [--body body.md] [--labels a,b] \
        [--main-ci success] [--paused <issue title>] [--rules pr-class.yml]

Prints the verdict in Russian (also to $GITHUB_STEP_SUMMARY when set). Exit code 1 when blocked.
"""

from __future__ import annotations

import argparse
import json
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
# A Dependabot group PR: fetch-metadata leaves prevVersion empty, the body has one such line per
# package. Only at the start of a line, so quoted release notes («> Updates …») do not count.
BODY_UPDATE = re.compile(r"^Updates `([^`]+)` from (\S+) to (\S+?)\.?[ \t\r]*$", re.MULTILINE)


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
    updates: list[dict[str, Any]] | None = None,
    body: str = "",
) -> Verdict:
    if author == DEPENDABOT:
        return _classify_dependabot(files, rules, updates or [], body)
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


def body_versions(body: str) -> dict[str, tuple[str, str]]:
    """(previous, new) version of each package from the lines ``Updates `<name>` from <prev> to
    <new>`` of a Dependabot PR body, without a leading ``v``. A package named with two different
    pairs is left out: the classifier then knows nothing about it and sends the PR to the author.

    Trust: anyone with write access can edit the body of a Dependabot PR (pr-class re-runs on
    ``edited``). Such a person can already add an Approved-by-author line, so this gives no new
    power; the major-part check in ``_classify_dependabot`` still stops a crude forgery."""
    seen: dict[str, set[tuple[str, str]]] = {}
    for name, prev, new in BODY_UPDATE.findall(body):
        seen.setdefault(name, set()).add((prev.removeprefix("v"), new.removeprefix("v")))
    return {name: pairs.pop() for name, pairs in seen.items() if len(pairs) == 1}


def _major(version: str) -> str:
    return version.split(".", 1)[0]


def _classify_dependabot(
    files: list[str], rules: dict[str, Any], updates: list[dict[str, Any]], body: str = ""
) -> Verdict:
    """Every update must be a patch or a minor (not of a 0.x version), and every changed file a
    manifest or a lock file: a bump of a GitHub Action edits .github/workflows and goes to the
    author, and so does anything pushed into a Dependabot branch by hand. For a group update
    fetch-metadata gives no prevVersion; it is then taken from the PR body (``body_versions``)."""
    conf = rules.get("dependabot", {})
    other = [f for f in files if not matches(f, conf.get("files", []))]
    if other:
        return Verdict("author", [f"Dependabot меняет не только манифесты: {f}" for f in other[:5]])
    if not updates:
        return Verdict("author", ["Dependabot: нет данных об обновлениях"])
    held = set(conf.get("author_dependencies", []))
    from_body = body_versions(body)
    reasons: list[str] = []
    for u in updates:
        name = str(u.get("dependencyName", "?"))
        kind = str(u.get("updateType") or "")
        prev = str(u.get("prevVersion") or "").removeprefix("v")
        if not prev and name in from_body:
            prev, new = from_body[name]
            if kind.endswith("semver-minor") and _major(prev) != _major(new):
                return Verdict("author", [f"{name}: minor, но {prev} → {new} меняет мажор"])
        if name in held:
            return Verdict("author", [f"{name}: зависимость только с решением автора"])
        if kind.endswith("semver-patch"):
            reasons.append(f"{name}: patch")
        elif kind.endswith("semver-minor") and prev and _major(prev) != "0":
            reasons.append(f"{name}: minor")
        elif kind.endswith("semver-minor"):
            why = f"minor у версии {prev} — по сути мажор" if prev else "minor, версия неизвестна"
            return Verdict("author", [f"{name}: {why}"])
        else:
            return Verdict("author", [f"{name}: {kind or 'тип обновления неизвестен'}"])
    return Verdict("auto-deps", reasons[:5])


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
    p.add_argument(
        "--updates", type=Path, help="Dependabot updates: fetch-metadata updated-dependencies-json"
    )
    p.add_argument("--body", type=Path, help="PR body")
    p.add_argument("--labels", default="")
    p.add_argument("--main-ci", default="")
    p.add_argument("--paused", default="", help="title of the open merge-pause issue, if any")
    p.add_argument("--rules", type=Path, default=RULES)
    a = p.parse_args(argv)

    rules = yaml.safe_load(a.rules.read_text(encoding="utf-8"))
    files = [f.strip() for f in a.files.read_text(encoding="utf-8").splitlines() if f.strip()]
    body = a.body.read_text(encoding="utf-8") if a.body and a.body.exists() else ""
    updates: list[dict[str, Any]] = []
    if a.updates and a.updates.exists() and a.updates.read_text(encoding="utf-8").strip():
        updates = json.loads(a.updates.read_text(encoding="utf-8"))
    verdict = classify(files, a.author, rules, updates, body)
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
