"""The locks of the final matrix of S6 (T-602, author's decision 27.12): `matrix --final` opens
the test scenarios only when

1. the scenarios are named one by one and every one is a test scenario;
2. the seal of the test scenarios is whole (`test-scenarios.sha256`, the files are only hashed);
3. the analysis plan carries the author's approval line and is committed as it is on disk;
4. the launch uses the frozen profile and roles.yaml still holds it as frozen (T-601, author's
   decision 29.12): the models, their reserves and settings of that profile hash to
   `MODELS_FROZEN_SHA256`. Other profiles (the demo's, development's) may change; `rub_per_usd`
   is not part of it — `matrix` takes the rate at the start of a launch.

Without the flag `matrix` refuses test scenarios as before. Nothing here prints a scenario's text.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml
from reqgraph.llm.config import ROLES_YAML

from reqgraph_evals import scenario as scenario_files

PLAN = Path(__file__).resolve().parents[1] / "validity" / "analysis-plan.md"
# T-601 (29.12): the profile of S6 and the hash of its part of roles.yaml (`frozen_view`). A change
# is a new version: a new hash here and a journal entry with the reason before any result is seen.
MODELS_FROZEN_PROFILE = "polza"
MODELS_FROZEN_SHA256 = "c5161e659f12311b193b892746e92d3f5a3575cb99b48992fc8ed29ca99ace0a"
# the line the author's approval adds to the plan's head, e.g. «> **Утверждён автором 20.01.2027**»
APPROVED = re.compile(r"^> \*\*Утверждён автором (\d{2}\.\d{2}\.\d{4})\*\*", re.MULTILINE)


@dataclass(frozen=True)
class Stamp:
    """What a final launch writes next to its results: the seal, the plan and the commit."""

    seal_sha256: str
    plan_sha256: str
    plan_approved: str
    commit: str
    models_sha256: str = ""

    def line(self) -> str:
        return (
            f"Финальная матрица: печать test-сценариев sha256 `{self.seal_sha256}`, план анализа "
            f"sha256 `{self.plan_sha256}` (утверждён автором {self.plan_approved}), модели "
            f"sha256 `{self.models_sha256}`, коммит `{self.commit}`"
        )


def frozen_view(roles: dict[str, object], profile: str) -> dict[str, object]:
    """The part of roles.yaml a launch on `profile` depends on: its ladders, the providers and
    prices of their models, model settings, defaults, role settings, embeddings and run budget."""
    profiles = roles.get("profiles") or {}
    ladders = profiles.get(profile) if isinstance(profiles, dict) else None
    if not isinstance(ladders, dict):
        return {}
    ladder_models = {m for ladder in ladders.values() for m in ladder}
    providers = roles.get("providers") or {}
    prices = roles.get("prices") or {}
    settings = roles.get("model_settings") or {}
    embeddings = roles.get("embeddings") or {}
    assert isinstance(providers, dict) and isinstance(prices, dict)
    assert isinstance(settings, dict) and isinstance(embeddings, dict)
    embedding = embeddings.get(profile)
    models = sorted(ladder_models | ({embedding} if isinstance(embedding, str) else set()))
    used = sorted({m.split("/", 1)[0] for m in models})
    return {
        "profile": ladders,
        "providers": {p: providers.get(p) for p in used},
        "prices": {m: prices[m] for m in models if m in prices},
        "model_settings": {m: settings[m] for m in models if m in settings},
        "embedding": embedding,
        "defaults": roles.get("defaults"),
        "role_settings": roles.get("role_settings"),
        "budget": roles.get("budget"),
    }


def models_sha256(path: Path = ROLES_YAML, profile: str = MODELS_FROZEN_PROFILE) -> str:
    roles = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    view = frozen_view(roles, profile)
    text = json.dumps(view, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
    profile: str = MODELS_FROZEN_PROFILE,
    roles: Path = ROLES_YAML,
    frozen: str = MODELS_FROZEN_SHA256,
) -> list[str]:
    """Why the final matrix may not start; empty — it may."""
    found: list[str] = []
    if profile != MODELS_FROZEN_PROFILE:
        found.append(
            f"--profile: финальная матрица — на замороженном профиле {MODELS_FROZEN_PROFILE} "
            f"(T-601), а не {profile}"
        )
    elif models_sha256(roles, profile) != frozen:
        found.append(
            f"roles.yaml: профиль {profile} изменён после заморозки моделей (T-601); новая "
            "версия — новый хэш в final.py и запись в journal с причиной"
        )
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


def stamp(
    *, root: Path = scenario_files.SCENARIOS, plan: Path = PLAN, roles: Path = ROLES_YAML
) -> Stamp:
    approved = APPROVED.search(plan.read_text(encoding="utf-8"))
    return Stamp(
        seal_sha256=_sha256(root / scenario_files.MANIFEST),
        plan_sha256=_sha256(plan),
        plan_approved=approved.group(1) if approved else "",
        commit=head_commit(plan),
        models_sha256=models_sha256(roles),
    )
