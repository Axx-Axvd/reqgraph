"""The locks of the final matrix of S6 (T-602, author's decision 27.12): `matrix --final` opens
the test scenarios only when

1. the scenarios are named one by one and every one is a test scenario;
2. the seal of the test scenarios is whole (`test-scenarios.sha256`, the files are only hashed);
3. the analysis plan carries the author's approval line and is committed as it is on disk.

Without the flag `matrix` refuses test scenarios as before. Nothing here prints a scenario's text.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from reqgraph_evals import scenario as scenario_files

PLAN = Path(__file__).resolve().parents[1] / "validity" / "analysis-plan.md"
# the line the author's approval adds to the plan's head, e.g. «> **Утверждён автором 20.01.2027**»
APPROVED = re.compile(r"^> \*\*Утверждён автором (\d{2}\.\d{2}\.\d{4})\*\*", re.MULTILINE)


@dataclass(frozen=True)
class Stamp:
    """What a final launch writes next to its results: the seal, the plan and the commit."""

    seal_sha256: str
    plan_sha256: str
    plan_approved: str
    commit: str

    def line(self) -> str:
        return (
            f"Финальная матрица: печать test-сценариев sha256 `{self.seal_sha256}`, план анализа "
            f"sha256 `{self.plan_sha256}` (утверждён автором {self.plan_approved}), "
            f"коммит `{self.commit}`"
        )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def git_clean(path: Path) -> bool:
    """The file is tracked and has no uncommitted change (git status prints nothing for it)."""
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", path.name],
            cwd=path.parent,
            capture_output=True,
            check=False,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", path.name],
            cwd=path.parent,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return tracked.returncode == 0 and status.returncode == 0 and not status.stdout.strip()


def head_commit(path: Path) -> str:
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=path.parent, capture_output=True, text=True
        )
    except OSError:
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def problems(
    scenarios: Sequence[str] | None,
    *,
    root: Path = scenario_files.SCENARIOS,
    plan: Path = PLAN,
    committed: Callable[[Path], bool] = git_clean,
) -> list[str]:
    """Why the final matrix may not start; empty — it may."""
    found: list[str] = []
    if not scenarios:
        found.append("--scenarios: в финальной матрице test-сценарии перечисляются явно")
    else:
        known = set(scenario_files.scenario_ids(root, "test"))
        not_test = [s for s in scenarios if not s.startswith("test")]
        if not_test:
            found.append(
                f"--scenarios: в финальной матрице только test-сценарии: {', '.join(not_test)}"
            )
        unknown = [s for s in scenarios if s.startswith("test") and s not in known]
        if unknown:
            found.append(f"--scenarios: нет таких test-сценариев: {', '.join(unknown)}")
    manifest = root / scenario_files.MANIFEST
    if not manifest.is_file() or not manifest.read_text(encoding="utf-8").strip():
        found.append(f"нет печати test-сценариев: {manifest.name}")
    elif broken := scenario_files.seal_broken(root):
        found.append(f"печать test-сценариев нарушена: {len(broken)} строк не совпадают")
    if not plan.is_file():
        found.append(f"нет плана анализа: {plan}")
    else:
        if APPROVED.search(plan.read_text(encoding="utf-8")) is None:
            found.append(
                "план анализа не утверждён: нет строки «> **Утверждён автором ДД.ММ.ГГГГ**»"
            )
        if not committed(plan):
            found.append("план анализа не закоммичен как есть: в git другая версия или его нет")
    return found


def stamp(*, root: Path = scenario_files.SCENARIOS, plan: Path = PLAN) -> Stamp:
    approved = APPROVED.search(plan.read_text(encoding="utf-8"))
    return Stamp(
        seal_sha256=_sha256(root / scenario_files.MANIFEST),
        plan_sha256=_sha256(plan),
        plan_approved=approved.group(1) if approved else "",
        commit=head_commit(plan),
    )
