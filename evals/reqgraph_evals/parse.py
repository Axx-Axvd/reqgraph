"""R1-R3 (strategy 3.3, chapter 6 of the S6 results): the parse step alone, on kept dev transcripts.

The same 18 interviews (M1 of the shared dev run of 24.12 and M2 of T-322 «after», 3 dev scenarios
× 3 characters each) are parsed four ways, and only the parse is compared:

- P — the conveyor as it ran: the kept project of the interview (Analyst after every answer,
  Modeler, Standards, repair). Nothing is asked again; its parse cost comes from its events.
- A0 — one request with the strong prompt (the Analyst's and the Modeler's rules in one text) on
  the agents' model.
- A1 — A0, then the deterministic checks, then one repair request with their findings; the
  repaired answer is the result, whatever it is.
- S0 — A0 on a stronger model (R2), pinned without a ladder.

Every arm is scored by the same harness, judge and embeddings (metrics/harness.py). The protocol and
the decision rule are in evals/validity/parse-protocol.md, committed before the run. Test scenarios
are refused: this experiment is outside S6.
"""

import argparse
import asyncio
import csv
import json
import math
import re
import shutil
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from importlib.metadata import version
from pathlib import Path
from typing import Any, cast, get_args

from pydantic_ai.models import Model
from reqgraph.agents.analyst import AnalystDraft, to_patch
from reqgraph.agents.common import guarded
from reqgraph.agents.modeler import to_models
from reqgraph.agents.reviewer import explain
from reqgraph.agents.run import init_project
from reqgraph.checks.runner import run_checks
from reqgraph.checks.text import vague_dictionary
from reqgraph.dsl.readers import model_readers
from reqgraph.graph.errors import GraphError
from reqgraph.graph.nodes import ISO25010, InterviewTurn, NodeKind
from reqgraph.graph.patch import AddOp, GraphPatch, Op
from reqgraph.graph.store import FileStore
from reqgraph.graph.store.config import Area
from reqgraph.llm.config import load_roles
from reqgraph.llm.prompts import Prompt, read_prompt
from reqgraph.llm.router import CallStats, structured
from reqgraph.sim.stakeholder import Character

from reqgraph_evals import interview
from reqgraph_evals.interview import Row, models_of, upstreams_of
from reqgraph_evals.metrics import harness
from reqgraph_evals.metrics.recall import found_requirements
from reqgraph_evals.oneshot import OneShotDraft, transcript, with_ids
from reqgraph_evals.scenario import load_scenario

ROLE = "analyst"
ARMS = ("P", "A0", "A1", "S0")
SOURCES = ("M1", "M2")
STRONG = "polza/deepseek/deepseek-v4-pro"  # R2: the stronger model of the agents' family
# it reasons before answering: 60 s of roles.yaml cut it off (30.12), the key billed it anyway
STRONG_TIMEOUT_S = 900.0
# the conveyor's parse: every agent after the interview question; the interviewer and the
# simulator gather the transcript, which all arms share
CONVEYOR_ROLES = ("analyst", "modeler", "modeler_views", "standards", "reviewer")
# what A1 is told: the findings on what its answer can hold (no UC/C4 views, no SRS sections)
REPAIR_OWNERS = ("analyst", "modeler")
NOT_IN_ANSWER = ("SCH-004", "SCH-005")
MAX_PROBLEMS = 80
PARSE_FILE = "parse.json"
MAX_USD = 3.0  # a run over this needs a new protocol, not a flag


@dataclass(frozen=True)
class Source:
    """A kept interview: its method (M1, M2), scenario, character and project folder."""

    method: str
    scenario: str
    character: Character
    repeat: int
    folder: Path

    @property
    def key(self) -> str:
        return interview.case_key(self.scenario, self.character, self.repeat)


_CASE = re.compile(r"^(dev-\d+)-(cooperative|vague|contradictory)-r(\d+)$")


def sources(folders: Mapping[str, Path]) -> list[Source]:
    """The kept interviews of each method's folder (``<runs>/M1``), dev scenarios only."""
    found: list[Source] = []
    for method, folder in folders.items():
        for path in sorted(p for p in folder.iterdir() if p.is_dir()):
            match = _CASE.match(path.name)
            if match is None:
                raise ValueError(f"{path.name}: не dev-случай; test-сценарии вне S6 не открываем")
            scenario, character, repeat = match.groups()
            found.append(Source(method, scenario, cast("Character", character), int(repeat), path))
    return found


def method_name(arm: str, source: Source) -> str:
    return f"{arm}-{source.method}"


def inputs_of(arm: str, source: Source) -> harness.RunInputs:
    return harness.RunInputs(
        source.scenario,
        source.character,
        cast("harness.Method", method_name(arm, source)),
        source.repeat,
    )


# --- the conveyor as it ran -----------------------------------------------------------------


def events(folder: Path) -> list[dict[str, Any]]:
    path = folder / "reports" / "interview-events.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def conveyor_calls(folder: Path) -> list[dict[str, Any]]:
    return [
        e for e in events(folder) if e["type"] == "llm_call" and e.get("role") in CONVEYOR_ROLES
    ]


def conveyor(source: Source, out: Path) -> Row:
    """P: the kept project copied as it is; the row carries no cost of this run (nothing is asked),
    its parse cost goes to parse.json."""
    row = _row(source, "P")
    target = out / method_name("P", source) / source.key
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source.folder, target, ignore=shutil.ignore_patterns(".reqgraph"))
    calls = conveyor_calls(source.folder)
    if not calls:
        row.error = f"P: в {source.folder} нет событий вызовов LLM"
    row.models = models_of(calls)
    row.upstreams = upstreams_of(calls)
    hashes = {c["prompt"]: c["prompt_hash"] for c in calls if "prompt" in c}
    row.prompt_hashes = "; ".join(f"{k}={v}" for k, v in sorted(hashes.items()))
    graph = FileStore(target, readers=model_readers()).load().graph
    row.requirements = sum(len(graph.nodes_of(k)) for k in ("BR", "UR", "FR", "NFR", "CON"))
    row.turns = sum(t.role == "agent" for t in transcript(target))
    row.end = "conveyor"
    _write_parse(target, calls, row.error)
    return row


# --- one request ----------------------------------------------------------------------------


def strong_prompt() -> Prompt:
    return read_prompt("reqgraph_evals", "oneshot/strong")


def repair_prompt() -> Prompt:
    return read_prompt("reqgraph_evals", "oneshot/repair")


def vague_terms() -> list[str]:
    """The same list the Analyst's prompt names (agents/analyst.py)."""
    vocabulary = vague_dictionary()
    return sorted(vocabulary["ru_lemmas"] | vocabulary["phrases"])


def render_strong(brief: str, turns: Sequence[InterviewTurn]) -> str:
    return strong_prompt().render(
        brief=brief,
        turns=[{"id": t.id, "role": t.role, "text": t.text} for t in turns],
        vague_terms=vague_terms(),
        iso25010=get_args(ISO25010),
        areas=get_args(Area),
    )


@dataclass
class Built:
    """A project built from one answer: what went in, what the build dropped, the ids it issued."""

    folder: Path
    dropped: list[str]
    ids: dict[str, str]  # the answer's ref -> the id the program issued
    error: str = ""


def build(draft: OneShotDraft, source: Source, target: Path) -> Built:
    """The answer into a new project with the transcript of the source: the same code as B1
    (oneshot.py) — requirements first, then the models with the requirements' ids."""
    scenario = load_scenario(source.scenario)
    turns = transcript(source.folder)
    shutil.rmtree(target, ignore_errors=True)
    folder = init_project(
        target, name=scenario.info.title, brief=scenario.brief, project_id=source.scenario
    )
    store = FileStore(folder, readers=model_readers())
    project = store.load()
    ops: list[Op] = [
        AddOp(op="add", kind=NodeKind.TURN, tmp_id=f"t{i}", fields={"role": t.role, "text": t.text})
        for i, t in enumerate(turns)
    ]
    graph = project.graph.apply(GraphPatch(ops=ops), actor="agent").graph
    requirements = to_patch(
        AnalystDraft(actors=draft.actors, requirements=draft.requirements), graph
    )
    kept = guarded(requirements.patch, graph, "analyst", [], requirements.dropped)
    try:
        applied = graph.apply(kept.patch, actor="agent")
    except GraphError as exc:  # the answer does not build (a ref given twice): a failed case,
        # but its call is billed and its row must say so — the project keeps the transcript only
        store.save(replace(project, graph=graph))
        return Built(folder, list(kept.dropped), {}, f"сборка: {type(exc).__name__}: {exc}"[:300])
    graph = applied.graph
    ids = {ref: applied.id_map.get(tmp, tmp) for ref, tmp in requirements.refs.items()}
    models = to_models(with_ids(draft, ids), graph, project.files)
    kept_models = guarded(models.patch, graph, "modeler", [], models.dropped)
    error, files = "", models.files
    try:
        graph = graph.apply(kept_models.patch, actor="agent").graph
        ids |= models.ids
    except GraphError as exc:  # the models do not fit the graph: requirements only
        error, files = f"модели: {exc}"[:300], {}
    store.save(replace(project, graph=graph, files=project.files | files))
    return Built(folder, [*kept.dropped, *kept_models.dropped], ids, error)


async def ask(
    prompt: str,
    *,
    profile: str,
    model: Model | None,
    model_id: str | None,
) -> tuple[OneShotDraft | None, list[CallStats], str]:
    """One structured request; its calls, failed ones included (they are billed too)."""
    calls: list[CallStats] = []
    try:
        draft, stats = await structured(
            ROLE,
            prompt,
            OneShotDraft,
            profile=profile,
            model=model,
            model_id=None if model is not None else model_id,
            timeout_s=STRONG_TIMEOUT_S if model_id == STRONG else None,
            on_call=lambda s: calls.append(s) if s.outcome == "failed" else None,
        )
    except Exception as exc:  # a failed run is a result too (CLAUDE.md, honesty)
        return None, calls, f"{type(exc).__name__}: {exc}"[:300]
    return draft, [*calls, stats], ""


def with_issued_ids(raw: Mapping[str, Any], ids: Mapping[str, str]) -> dict[str, Any]:
    """The answer as the checks saw it: every ref replaced by the id the program issued, so the
    findings (which name ids) can be matched to it."""

    def swap(value: Any) -> Any:
        if isinstance(value, str):
            return ids.get(value, value)
        if isinstance(value, list):
            return [swap(v) for v in value]
        return value

    def compact(value: Any) -> Any:  # no empty fields: the answer is shown in full, keep it short
        if isinstance(value, dict):
            return {k: compact(v) for k, v in value.items() if v not in (None, "", [], {})}
        if isinstance(value, list):
            return [compact(v) for v in value]
        return value

    out: dict[str, Any] = {}
    for section, items in compact(dict(raw)).items():
        rows = []
        for item in items:
            changed = dict(item)
            for key in ("ref", "refines", "realizes", "actor"):
                if key in changed:
                    changed[key] = swap(changed[key])
            if "nodes" in changed:
                changed["nodes"] = [
                    {**n, "realizes": swap(n.get("realizes", []))} for n in changed["nodes"]
                ]
            rows.append(changed)
        out[section] = rows
    return out


async def problems(folder: Path) -> list[str]:
    """The findings A1 is told: errors and warnings of the Analyst's and the Modeler's checks,
    except the views a one-shot answer does not hold."""
    project = FileStore(folder, readers=model_readers()).load()
    report = await run_checks(project, offline=True)
    lines = [
        f"{f.check_id} ({', '.join(f.node_ids) or '—'}): {explain(f)}"
        for f in report.findings
        if f.severity in ("error", "warning")
        and f.owner in REPAIR_OWNERS
        and f.check_id not in NOT_IN_ANSWER
    ]
    if len(lines) > MAX_PROBLEMS:
        lines = [*lines[:MAX_PROBLEMS], f"и ещё {len(lines) - MAX_PROBLEMS} замечаний того же вида"]
    return lines


async def one_shot(
    arm: str,
    source: Source,
    out: Path,
    *,
    profile: str,
    model: Model | None = None,
) -> Row:
    """A0 or S0: the strong prompt on the transcript; the project goes to out/<arm>-<method>."""
    row = _row(source, arm)
    target = out / method_name(arm, source) / source.key
    scenario = load_scenario(source.scenario)
    turns = transcript(source.folder)
    prompt = strong_prompt()
    row.prompt_hashes = f"{prompt.name}={prompt.hash}"
    model_id = STRONG if arm == "S0" else None
    draft, calls, error = await ask(
        render_strong(scenario.brief, turns), profile=profile, model=model, model_id=model_id
    )
    _fill(row, calls)
    row.turns = sum(t.role == "agent" for t in turns)
    if draft is None:
        row.error = error
        _failed(source, target, calls, error)
        return row
    built = build(draft, source, target)
    row.error = built.error
    _finish(row, built, draft, calls)
    return row


async def repaired(
    source: Source,
    out: Path,
    *,
    profile: str,
    model: Model | None = None,
) -> Row:
    """A1: A0's answer of the same case, the checks on its project, one repair request with the
    findings; the repaired project is the result (no choice between the two)."""
    row = _row(source, "A1")
    target = out / method_name("A1", source) / source.key
    first = out / method_name("A0", source) / source.key
    record = _read_parse(first)
    if record is None or "raw" not in record:
        # A0's own error, so a provider failure of A0 runs A1 again too (harness._runs_again)
        before = (record or {}).get("error") or ""
        row.error = (
            before or f"A1 нужен ответ A0 того же случая: нет {first / 'reports' / PARSE_FILE}"
        )
        _failed(
            source,
            target,
            [],
            row.error,
            before_usd=float((record or {}).get("parse_usd", 0.0)),
        )
        return row
    scenario = load_scenario(source.scenario)
    turns = transcript(source.folder)
    found = await problems(first)
    found += [f"сборка отбросила из прошлого ответа: {d}" for d in record.get("dropped", [])]
    answer = json.dumps(with_issued_ids(record["raw"], record["ids"]), ensure_ascii=False)
    strong, repair = strong_prompt(), repair_prompt()
    text = (
        render_strong(scenario.brief, turns) + "\n\n" + repair.render(problems=found, answer=answer)
    )
    row.prompt_hashes = f"{strong.name}={strong.hash}; {repair.name}={repair.hash}"
    first_usd = float(record.get("parse_usd", 0.0))
    draft, calls, error = await ask(text, profile=profile, model=model, model_id=None)
    _fill(row, calls)
    row.turns = sum(t.role == "agent" for t in turns)
    if draft is None:
        row.error = error
        _failed(source, target, calls, error, before_usd=first_usd, problems=found)
        return row
    built = build(draft, source, target)
    row.error = built.error
    _finish(row, built, draft, calls, before_usd=first_usd, problems=found)
    return row


def _failed(
    source: Source,
    target: Path,
    calls: Sequence[CallStats],
    error: str,
    *,
    before_usd: float = 0.0,
    problems: Sequence[str] | None = None,
) -> None:
    """A request that failed: a project with the transcript and no answer, so the scoring runs
    (recall 0) and the row keeps the provider's error for the one restart (harness)."""
    build(OneShotDraft(), source, target)
    _write_parse(
        target, [asdict(c) for c in calls], error, before_usd=before_usd, problems=problems
    )


def _row(source: Source, arm: str) -> Row:
    cfg = load_roles()
    row = Row(
        source.scenario,
        source.character,
        source.repeat,
        interviewer=source.method,  # whose transcript is parsed
        method=method_name(arm, source),
        package_version=version("reqgraph"),
    )
    row.temperature = cfg.temperature(ROLE)
    row.seed = (cfg.defaults.seed or 0) + source.repeat  # as B1: the seed of the kept interview
    row.llm_seed = cfg.defaults.seed
    return row


def _fill(row: Row, calls: Sequence[CallStats]) -> None:
    stats = [asdict(s) for s in calls]
    row.llm_calls = len(calls)
    row.failed_calls = sum(s.outcome == "failed" for s in calls)
    row.fallback_calls = sum(s.fallback for s in calls)
    row.models = models_of(stats)
    row.upstreams = upstreams_of(stats)
    row.input_tokens = sum(s.input_tokens for s in calls)
    row.output_tokens = sum(s.output_tokens for s in calls)
    row.cost_usd = round(sum(s.cost_usd for s in calls), 6)
    row.latency_ms = sum(s.latency_ms for s in calls)


def _finish(
    row: Row,
    built: Built,
    draft: OneShotDraft,
    calls: Sequence[CallStats],
    *,
    before_usd: float = 0.0,
    problems: Sequence[str] | None = None,
) -> None:
    graph = FileStore(built.folder, readers=model_readers()).load().graph
    row.requirements = sum(len(graph.nodes_of(k)) for k in ("BR", "UR", "FR", "NFR", "CON"))
    row.end = "one-shot"
    _write_parse(
        built.folder,
        [asdict(s) for s in calls],
        row.error,
        raw=draft.model_dump(mode="json"),
        ids=built.ids,
        dropped=built.dropped,
        before_usd=before_usd,
        problems=problems,
    )


def _write_parse(
    folder: Path,
    calls: Sequence[Any],
    error: str,
    *,
    mkdir: bool = False,
    raw: Mapping[str, Any] | None = None,
    ids: Mapping[str, str] | None = None,
    dropped: Sequence[str] = (),
    before_usd: float = 0.0,
    problems: Sequence[str] | None = None,
) -> None:
    """reports/parse.json: the parse's own calls and cost (A1: with A0's first answer), the
    answer as it came, the ids issued for its refs, what the build dropped, A1's findings."""
    stats = [c if isinstance(c, Mapping) else asdict(c) for c in calls]
    record: dict[str, Any] = {
        "parse_usd": round(before_usd + sum(float(c.get("cost_usd", 0.0)) for c in stats), 6),
        "calls": [
            {k: c.get(k) for k in ("role", "provider", "model", "input_tokens", "output_tokens")}
            | {"cost_usd": c.get("cost_usd"), "outcome": c.get("outcome", "ok")}
            for c in stats
        ],
        "error": error,
        "dropped": list(dropped),
    }
    if raw is not None:
        record["raw"] = raw
    if ids is not None:
        record["ids"] = dict(ids)
    if problems is not None:
        record["problems"] = list(problems)
    reports = folder / "reports"
    if mkdir:
        reports.mkdir(parents=True, exist_ok=True)
    reports.mkdir(exist_ok=True)
    (reports / PARSE_FILE).write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _read_parse(folder: Path) -> dict[str, Any] | None:
    path = folder / "reports" / PARSE_FILE
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# --- the run --------------------------------------------------------------------------------


def task(
    found: Sequence[Source],
    out: Path,
    *,
    profile: str,
    models: Mapping[str, Model] | None = None,
) -> harness.Task:
    """The harness task: a case is an arm on one kept interview; its project goes to out."""
    by_key = {(s.method, s.key): s for s in found}

    async def run(inputs: harness.RunInputs) -> harness.RunOutput:
        arm, method = str(inputs.method).split("-", 1)
        source = by_key[(method, inputs.case)]
        chosen = (models or {}).get(arm)
        if arm == "P":
            row = conveyor(source, out)
        elif arm == "A1":
            row = await repaired(source, out, profile=profile, model=chosen)
        else:
            row = await one_shot(arm, source, out, profile=profile, model=chosen)
        return harness.RunOutput(row, out / method_name(arm, source) / source.key)

    return run


def cases(found: Sequence[Source], arms: Sequence[str] = ARMS) -> list[harness.RunInputs]:
    """Arms in the order of ARMS (A1 reads A0), each over every kept interview."""
    return [inputs_of(arm, s) for arm in ARMS if arm in arms for s in found]


async def run(
    found: Sequence[Source],
    out: Path,
    *,
    profile: str,
    arms: Sequence[str] = ARMS,
    max_usd: float,
    progress: Path,
    models: Mapping[str, Model] | None = None,
    judge_model: Model | None = None,
    embedder: Any = None,
) -> tuple[list[harness.Result], list[dict[str, Any]]]:
    if max_usd > MAX_USD:
        raise ValueError(f"--max-usd {max_usd} больше ${MAX_USD}: это уже другой протокол")
    return await harness.evaluate(
        cases(found, arms),
        task(found, out, profile=profile, models=models),
        profile=profile,
        judge_model=judge_model,
        embedder=embedder,
        max_usd=max_usd,
        progress=progress,
    )


# --- the decision rule (evals/validity/parse-protocol.md, section 4) ------------------------


SHARE_FLOOR = 0.02  # 2 p. p.: the smallest margin of «not worse» for shares (protocol 4.2)
LOWER_BETTER = ("ambiguity", "orphan_rate")
MAX_FAILED = 2  # more failed or reserve-answered cases of an arm than this: no verdict (4.4)


def failed(r: Mapping[str, Any]) -> bool:
    """A case that counts with the worst value (protocol 4.4): the request failed, or a reserve
    model of the ladder answered instead of the arm's model. «модели: …» is not a failure: the
    requirements were built, the models did not fit, the checks score what is there."""
    arm = str(r["method"]).split("-", 1)[0]
    error = str(r.get("error") or "")
    if error.startswith(harness.LIMIT_SPENT):
        return False
    if error and not error.startswith("модели:"):
        return True
    return arm != "P" and float(r.get("fallback_calls") or 0) > 0


def value(r: Mapping[str, Any], metric: str) -> float:
    if failed(r):
        return 1.0 if metric in LOWER_BETTER else 0.0
    v = r.get(metric)
    return float(v) if v not in (None, "") else 0.0


@dataclass(frozen=True)
class Diff:
    metric: str
    arm: str
    n: int
    mean: float  # arm − P, mean over the paired cases
    se: float
    halves: dict[str, float]  # the mean difference on the M1 and on the M2 transcripts
    scenarios: dict[str, float]  # the mean difference on each scenario (its 6 cases)

    @property
    def noise(self) -> float:
        return 2 * self.se

    def verdict(self) -> str:
        """R1/R2: worse, better or indistinguishable — beyond 2 SE, and strictly the same sign on
        both halves (M1, M2) and on every scenario: 18 cases are 3 scenarios, not 18 draws."""
        groups = [*self.halves.values(), *self.scenarios.values()]
        whole = len(self.halves) == len(SOURCES)
        if self.mean < -self.noise and whole and all(g < 0 for g in groups):
            return "хуже"
        if self.mean > self.noise and whole and all(g > 0 for g in groups):
            return "лучше"
        return "неразличимы"


def recall_one(matched: Mapping[str, str]) -> int:
    """Sensitivity (plan 4a): matches if a found node may count for one reference only — the
    largest such assignment (augmenting paths, Kuhn)."""
    options = {
        h: sorted({x.strip() for x in found.split(",") if x.strip()})
        for h, found in matched.items()
    }
    owner: dict[str, str] = {}

    def place(h: str, seen: set[str]) -> bool:
        for x in options[h]:
            if x in seen:
                continue
            seen.add(x)
            if x not in owner or place(owner[x], seen):
                owner[x] = h
                return True
        return False

    return sum(place(h, set()) for h in sorted(options))


def read_results(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def paired(rows: Sequence[Mapping[str, Any]], metric: str, arm: str) -> Diff | None:
    """arm − P on the cases both have; a failed case counts with the worst value (`value`)."""
    by: dict[tuple[str, str], dict[str, float]] = {}
    for r in rows:
        if str(r.get("error") or "").startswith(harness.LIMIT_SPENT):
            continue  # not run for the $ limit: no pair, not a zero (protocol, section 5)
        a, source = str(r["method"]).split("-", 1)
        key = (source, f"{r['scenario']}-{r['character']}-r{r['repeat']}")
        by.setdefault(key, {})[a] = value(r, metric)
    keyed = [(k, v[arm] - v["P"]) for k, v in sorted(by.items()) if arm in v and "P" in v]
    pairs = [(k[0], d) for k, d in keyed]
    if len(pairs) < 2:
        return None
    diffs = [d for _, d in pairs]
    by_scenario: dict[str, list[float]] = {}
    for (_, case), d in keyed:
        by_scenario.setdefault(case.split("-")[0] + "-" + case.split("-")[1], []).append(d)
    halves = {
        s: statistics.fmean([d for src, d in pairs if src == s])
        for s in SOURCES
        if any(src == s for src, _ in pairs)
    }
    se = statistics.stdev(diffs) / math.sqrt(len(diffs))
    scenarios = {k: statistics.fmean(v) for k, v in sorted(by_scenario.items())}
    return Diff(metric, arm, len(diffs), statistics.fmean(diffs), se, halves, scenarios)


COST_FIELDS = ["run", "parse_usd"]


def write_costs(costs: Mapping[str, float], path: Path) -> None:
    """The parse's own cost per case next to results.csv (CLAUDE.md: numbers only from reports)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(COST_FIELDS)
        writer.writerows([k, f"{v:.6f}"] for k, v in sorted(costs.items()))


def read_costs(path: Path) -> dict[str, float]:
    return {r["run"]: float(r["parse_usd"]) for r in read_results(path)}


def failures(rows: Sequence[Mapping[str, Any]], arm: str) -> int:
    return sum(failed(r) for r in rows if str(r["method"]).startswith(f"{arm}-"))


def parse_costs(out: Path) -> dict[str, float]:
    """Run name -> the parse's own dollars (parse.json), the judge left out."""
    costs: dict[str, float] = {}
    for path in out.glob(f"*-M*/*/reports/{PARSE_FILE}"):
        arm_method = path.parents[2].name
        case = path.parents[1].name
        match = _CASE.match(case)
        if match is None:
            continue
        scenario, character, repeat = match.groups()
        record = json.loads(path.read_text(encoding="utf-8"))
        costs[f"{scenario}-{character}-{arm_method}-r{repeat}"] = float(record["parse_usd"])
    return costs


def r3(rows: Sequence[Mapping[str, Any]], costs: Mapping[str, float]) -> tuple[bool, list[str]]:
    """R3: A1 not worse than the conveyor — recall beyond noise, ambiguity and soundness within
    max(2 SE, 2 p. p.), its parse at most half the conveyor's. Returns the verdict and why."""
    why: list[str] = []
    ok = True
    for metric, better in (("recall", 1), ("ambiguity", -1), ("soundness", 1)):
        d = paired(rows, metric, "A1")
        if d is None:
            return False, [f"{metric}: нет пар"]
        margin = d.noise if metric == "recall" else max(d.noise, SHARE_FLOOR)
        worse = d.mean * better < -margin
        ok &= not worse
        word = "хуже" if worse else "не хуже"
        why.append(f"{metric}: разница {d.mean:+.3f}, допуск {margin:.3f} — {word}")
    a1 = [v for k, v in costs.items() if "-A1-" in k]
    p = [v for k, v in costs.items() if "-P-" in k]
    if not a1 or not p:
        return False, [*why, "цена: нет данных"]
    cheap = statistics.fmean(a1) <= statistics.fmean(p) / 2
    ok &= cheap
    why.append(
        f"цена разбора: A1 ${statistics.fmean(a1):.4f}, P ${statistics.fmean(p):.4f} — "
        f"{'не больше половины' if cheap else 'больше половины'}"
    )
    return ok, why


METRICS = (
    "recall",
    "recall_partial",
    "recall_one",
    "ambiguity",
    "soundness",
    "validity",
    "orphan_rate",
    "trace_coverage",
    "requirements",
    "matched_shared",
)
R1_TEXT = {
    "хуже": "конвейер оправдан для полноты",
    "лучше": "пересмотреть архитектуру: разбор одним запросом полнее",
    "неразличимы": "неразличимы: решают форма и цена (R3)",
}


def with_recall_one(
    results: Sequence[Mapping[str, Any]], pairs: Sequence[Mapping[str, Any]], out: Path
) -> list[dict[str, Any]]:
    """Each result row with recall_one: the references outside the brief matched in full by told
    nodes (as `recall` counts them), when a found node may count for one reference only."""
    matched: dict[str, dict[str, set[str]]] = {}
    for p in pairs:
        if str(p["judge"]) in ("True", "true", "1") and p["level"] == "full":
            matched.setdefault(str(p["run"]), {}).setdefault(str(p["hidden_id"]), set()).add(
                str(p["found_id"])
            )
    rows = []
    for r in results:
        row = dict(r)
        hidden = int(float(r.get("hidden") or 0))
        row["recall_one"] = 0.0
        a, method = str(r["method"]).split("-", 1)
        key = interview.case_key(str(r["scenario"]), str(r["character"]), int(r["repeat"]))
        project = out / f"{a}-{method}" / key
        if hidden and (project / "reqgraph.yaml").is_file():
            brief = {
                h.id for h in load_scenario(str(r["scenario"])).hidden.requirements if h.in_brief
            }
            graph = FileStore(project, readers=model_readers()).load().graph
            told = {f.id for f in found_requirements(graph) if not f.assumption}
            found = {
                h: ", ".join(sorted(ids))
                for h, ids in matched.get(str(r["run"]), {}).items()
                if h not in brief and ids <= told
            }
            row["recall_one"] = round(recall_one(found) / hidden, 4)
        rows.append(row)
    return rows


def summary_markdown(
    rows: Sequence[Mapping[str, Any]], costs: Mapping[str, float], name: str
) -> str:
    lines = [
        f"# R1–R3: разбор против разбора · {name}",
        "",
        "Протокол и правило решения — evals/validity/parse-protocol.md (до запуска). "
        "P — конвейер как он прошёл, A0 — один запрос с сильным промптом, A1 — A0 + проверки + "
        f"один ремонт, S0 — A0 на {STRONG}. Пары — по одной стенограмме; "
        "упавший случай — худшее значение (протокол, 4.4).",
        "",
        "## Решение по правилу",
        "",
    ]
    for arm, label in (("A0", "R1"), ("S0", "R2")):
        d = paired(rows, "recall", arm)
        if d is None:
            lines.append(f"- **{label}** ({arm} − P, recall): нет пар")
            continue
        cases = sum(str(r["method"]).startswith("P-") for r in rows)
        halves = ", ".join(f"{s} {v:+.3f}" for s, v in {**d.halves, **d.scenarios}.items())
        bad = failures(rows, arm)
        if d.n < cases:
            lines.append(f"- **{label}** ({arm} − P, recall): без вывода — пар {d.n} из {cases}")
            continue
        if bad > MAX_FAILED:
            lines.append(
                f"- **{label}** ({arm} − P, recall): без вывода — упавших {bad} > {MAX_FAILED}"
            )
            continue
        verdict = d.verdict()
        one = paired(rows, "recall_one", arm)
        note = ""
        if verdict == "лучше" and (one is None or one.mean <= 0):
            verdict, note = "неразличимы", " (recall_one не подтвердил)"
        lines.append(
            f"- **{label}** ({arm} − P, recall): {d.mean:+.3f} ± {d.noise:.3f} (2 SE, n = {d.n}; "
            f"{halves}; упавших {bad}) — направление: **{R1_TEXT[verdict]}**{note}"
        )
    ok, why = r3(rows, costs)
    if (bad := max(failures(rows, "A0"), failures(rows, "A1"))) > MAX_FAILED:
        ok, why = False, [f"без вывода — упавших {bad} > {MAX_FAILED}"]
    lines.append(f"- **R3** (A1 против P): **{'да' if ok else 'нет'}** — " + "; ".join(why))
    lines += ["", "## Методы рядом (описательно)", ""]
    arms = [a for a in ARMS if any(str(r["method"]).startswith(f"{a}-") for r in rows)]
    lines.append("| Метрика | " + " | ".join(arms) + " |")
    lines.append("|---|" + "---|" * len(arms))
    for metric in METRICS:
        cells = []
        for arm in arms:
            values = [
                float(r[metric]) if r.get(metric) not in (None, "") else 0.0
                for r in rows
                if str(r["method"]).startswith(f"{arm}-")
            ]
            cells.append(f"{statistics.fmean(values):.3f}" if values else "—")
        lines.append(f"| {metric} | " + " | ".join(cells) + " |")
    cells = []
    for arm in arms:
        values = [v for k, v in costs.items() if f"-{arm}-M" in k]
        cells.append(f"${statistics.fmean(values):.4f}" if values else "—")
    lines.append("| цена разбора за случай | " + " | ".join(cells) + " |")
    lines += ["", "## Разности с P по метрикам (среднее ± 2 SE; M1 / M2)", ""]
    lines.append("| Метрика | " + " | ".join(a for a in arms if a != "P") + " |")
    lines.append("|---|" + "---|" * (len(arms) - 1))
    for metric in METRICS:
        cells = []
        for arm in (a for a in arms if a != "P"):
            d = paired(rows, metric, arm)
            if d is None:
                cells.append("—")
                continue
            halves = " / ".join(f"{v:+.3f}" for v in d.halves.values())
            cells.append(f"{d.mean:+.3f} ± {d.noise:.3f} ({halves})")
        lines.append(f"| {metric} | " + " | ".join(cells) + " |")
    errors = [r for r in rows if r.get("error")]
    lines += ["", f"Случаев с ошибкой: {len(errors)}."]
    lines += [f"- {r['run']}: {r['error']}" for r in errors]
    return "\n".join(lines) + "\n"


# --- the command line -----------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m reqgraph_evals.parse",
        description="R1–R3: разбор сохранённых dev-стенограмм против конвейера (вне S6)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="прогнать плечи и оценить (нужна сеть)")
    go.add_argument("--m1", type=Path, required=True, help="папка M1 общего dev-прогона 24.12")
    go.add_argument("--m2", type=Path, required=True, help="папка M2 замера T-322 «после»")
    go.add_argument("--out", type=Path, required=True, help="проекты плеч (вне репозитория)")
    go.add_argument("--profile", required=True)
    go.add_argument("--arms", default=",".join(ARMS))
    go.add_argument("--max-usd", type=float, required=True)
    go.add_argument("--name", default=f"{date.today().isoformat()}-parse")
    go.add_argument("--reports", type=Path, default=Path("evals/reports"))
    report = sub.add_parser("report", help="решение по правилу из сохранённых результатов")
    report.add_argument("--results", type=Path, required=True)
    report.add_argument("--pairs", type=Path, required=True)
    report.add_argument("--costs", type=Path, required=True)
    report.add_argument("--out", type=Path, required=True, help="проекты плеч, для recall_one")
    report.add_argument("--name", required=True)
    args = parser.parse_args(argv)
    if args.command == "run":
        arms = [a for a in args.arms.split(",") if a]
        unknown = sorted(set(arms) - set(ARMS))
        if unknown:
            parser.error(f"неизвестные плечи: {', '.join(unknown)}")
        found = sources({"M1": args.m1, "M2": args.m2})
        progress = args.reports / f"parse-{args.name}.progress.jsonl"
        results, pairs = asyncio.run(
            run(
                found,
                args.out,
                profile=args.profile,
                arms=arms,
                max_usd=args.max_usd,
                progress=progress,
            )
        )
        harness.write_results(results, args.reports / f"parse-{args.name}.csv")
        harness.write_pairs(pairs, args.reports / f"parse-{args.name}-pairs.csv")
        rows = with_recall_one([asdict(r) for r in results], pairs, args.out)
        costs = parse_costs(args.out)
        write_costs(costs, args.reports / f"parse-{args.name}-costs.csv")
        text = summary_markdown(rows, costs, args.name)
        (args.reports / f"parse-{args.name}.md").write_text(text, encoding="utf-8")
        spent = sum(r.cost_usd for r in results)
        print(f"плеч × случаев: {len(results)}, потрачено ${spent:.4f}")
        return 0
    rows = with_recall_one(read_results(args.results), read_results(args.pairs), args.out)
    text = summary_markdown(rows, read_costs(args.costs), args.name)
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
