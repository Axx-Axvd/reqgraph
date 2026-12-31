"""The experiment harness on pydantic-evals (T-304, ADR-013): runs as cases, metrics as evaluators.

A case is a scenario × character × method (M2 — with the coverage tracker, M1 — without) × repeat.
The task runs the interview with the simulator (or reads a saved run), evaluators score it: recall
with embeddings and the judge, quality from the checks. One row per case goes to results.csv with
the whole record of the run (CLAUDE.md, honesty of the experiment); every judged pair goes to the
pairs file for the manual check of the judge (label.py, agreement.py).
"""

import csv
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal, cast

from pydantic_ai.embeddings import EmbeddingModel
from pydantic_ai.models import Model
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import Evaluator, EvaluatorContext
from reqgraph.agents.nodes import questionnaire
from reqgraph.graph.store import FileStore
from reqgraph.llm.embed import embed, embedding_model
from reqgraph.llm.router import CallStats, structured
from reqgraph.sim.stakeholder import Character

from reqgraph_evals import interview, oneshot
from reqgraph_evals.metrics.quality import quality
from reqgraph_evals.metrics.recall import (
    FLOOR,
    KS,
    TOP_K,
    Pair,
    Verdict,
    by_group,
    found_after,
    found_requirements,
    judge_prompt,
    recall,
    recall_at,
    shared_matches,
)
from reqgraph_evals.scenario import SCENARIOS, load_scenario

Method = Literal["M2", "M1", "B1", "B2", "B3", "A1", "A2", "A3", "HY"]
TRC = ("TRC-001", "TRC-002", "TRC-003", "TRC-004", "TRC-005", "TRC-006")


@dataclass(frozen=True)
class MethodOptions:
    """How a method of 09_eval differs from the others (T-405); the scenario, the character, the
    seed of the simulator, the model ladder and the budget are the same for all."""

    interviewer: Literal["coverage", "free", "questionnaire", "hybrid"]
    self_checks: bool = True  # False: agents apply their first answer (B2)
    max_iter: int | None = None  # None: the project's repair rounds; 0 — no repair
    reviewer: Literal["llm", "template"] = "llm"
    disabled: tuple[str, ...] = ()  # checks off in the run's project (A2)
    one_shot: bool = False  # B1: one request on the M1 interview of the same case


METHODS: dict[str, MethodOptions] = {
    "M2": MethodOptions("coverage"),
    "M1": MethodOptions("free"),
    "B1": MethodOptions("free", one_shot=True),
    "B2": MethodOptions("free", self_checks=False, max_iter=0),
    "B3": MethodOptions("questionnaire"),
    "A1": MethodOptions("coverage", max_iter=0),
    "A2": MethodOptions("coverage", disabled=TRC),
    "A3": MethodOptions("coverage", reviewer="template"),
    "HY": MethodOptions("hybrid"),  # T-802: the questionnaire of B3 first, then the tracker of M2
}
INTERVIEWER = {name: m.interviewer for name, m in METHODS.items()}


LIMIT_SPENT = "лимит $ запуска исчерпан"


@dataclass(frozen=True)
class RunInputs:
    scenario: str
    character: Character
    method: Method = "M2"
    repeat: int = 1
    it_level: int | None = 3  # T-316: the client's IT level, 0-3; None — the persona's own

    @property
    def name(self) -> str:
        suffix = interview.level_suffix(self.it_level)
        return f"{self.scenario}-{self.character}{suffix}-{self.method}-r{self.repeat}"

    @property
    def case(self) -> str:
        """The case of one interview: every method of the matrix runs it."""
        return interview.case_key(self.scenario, self.character, self.repeat, self.it_level)


@dataclass
class RunOutput:
    row: interview.Row
    project: Path


@dataclass
class Result:
    run: str
    scenario: str
    character: str
    method: str
    repeat: int
    models: str = ""
    temperature: float = 0.0
    sim_temperature: float = 0.0
    seed: int | None = None  # the simulator's seed (42 + repeat)
    llm_seed: int | None = None  # the seed sent to the models that accept one
    prompt_hashes: str = ""
    package_version: str = ""
    judge_model: str = ""
    embedding_model: str = ""
    # audit P1-4: how matching picked the judge's candidates (recall.TOP_K, recall.FLOOR)
    match_top_k: int | None = None
    match_floor: float | None = None
    upstreams: str = ""  # role=upstream×calls behind Polza.ai or OpenRouter, the judge included
    turns: int = 0
    end: str = ""
    recall: float = 0.0  # hidden requirements outside the brief, told by the client
    recall_partial: float = 0.0  # the same, partial matches (the topic without its numbers) too
    recall_all: float = 0.0  # the whole reference, the brief and assumptions included
    hidden: int = 0
    matched: int = 0
    # plan 4a: of `matched`, those that share a found node with another reference (T-605)
    matched_shared: int | None = None
    recall_per_10q: float = 0.0
    # T-612: recall had the interview stopped after k questions (the same k for every method)
    recall_k6: float | None = None
    recall_k12: float | None = None
    recall_k20: float | None = None
    recall_k30: float | None = None
    recall_k40: float | None = None
    # T-308: hidden requirements outside the brief by group; empty for an unlabelled reference
    hidden_typical: int | None = None
    hidden_unique: int | None = None
    matched_typical: int | None = None
    matched_unique: int | None = None
    recall_typical: float | None = None
    recall_unique: float | None = None
    requirements: int = 0
    # T-611: share of requirements, assumptions left out, derived from a client turn or the brief
    grounded: float | None = None
    assumptions: int | None = None  # requirements marked as the Analyst's assumption
    from_brief: int | None = None  # requirements, assumptions left out, derived from the brief only
    ambiguity: float = 0.0
    validity: float = 0.0
    soundness: float = 0.0
    trace_coverage: float = 0.0
    orphan_rate: float = 0.0
    errors: int = 0
    it_level: str = "3"  # T-316: the client's IT level, 0-3 or «persona»
    not_understood: int = 0  # answers «I do not understand» (T-316)
    question_retries: int = 0  # narrow questions of M2 asked again (T-321)
    attempt: int = 1  # how many times the case ran (a provider failure is run once more)
    llm_calls: int = 0  # the run and the judge
    fallback_calls: int = 0  # answered by a reserve model, the judge included (ADR-017)
    failed_calls: int = 0  # gave up after retries; billed tokens are in the cost
    llm_failed: int = 0  # Analyst passes skipped because every model failed
    stops: str = ""  # reason@node of early stops (budget@analyst)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    # the rate the roubles of cost_usd were counted by and its source (`ЦБ 2027-01-24`), T-602
    rub_per_usd: float | None = None
    rate_source: str = ""
    minutes: float = 0.0
    error: str = ""
    # scored again from the kept project after the scoring itself failed (author 24.12): the same
    # interview, the judge and the embeddings asked anew
    rescored: bool = False


RESULT_FIELDS = [f.name for f in fields(Result)]
PAIR_FIELDS = ["run", "hidden_id", "hidden", "found_id", "found", "similarity", "judge", "level"]


@dataclass
class Collected:
    """What the evaluators gather besides scores: judged pairs and the judge's calls."""

    pairs: list[dict[str, Any]] = field(default_factory=list)
    judge_calls: dict[str, list[CallStats]] = field(default_factory=dict)
    embedding_model: str = ""


@dataclass
class RecallEvaluator(Evaluator[RunInputs, RunOutput, None]):
    collected: Collected
    profile: str = "free"
    judge_model: Model | None = None
    embedder: EmbeddingModel | None = None
    root: Path = SCENARIOS
    final: bool = False  # test scenarios: only the final matrix of S6 (final.py)

    async def evaluate(self, ctx: EvaluatorContext[RunInputs, RunOutput, None]) -> dict[str, float]:
        scenario = load_scenario(ctx.inputs.scenario, self.root, final=self.final)
        graph = FileStore(ctx.output.project).load().graph
        calls = self.collected.judge_calls.setdefault(ctx.inputs.name, [])
        model, model_id = (
            (self.embedder, self.embedder.model_name)
            if self.embedder is not None
            else embedding_model(self.profile)
        )
        self.collected.embedding_model = model_id

        async def vectors(texts: Sequence[str]) -> list[list[float]]:
            return await embed(texts, model=model, model_id=model_id)

        async def judge(reference: str, candidates: list[str]) -> Verdict:
            prompt = judge_prompt().render(reference=reference, candidates=candidates)
            verdict, stats = await structured(
                "judge",
                prompt,
                Verdict,
                profile=self.profile,
                model=self.judge_model,
                on_call=lambda s: calls.append(s) if s.outcome == "failed" else None,
            )
            calls.append(stats)
            return verdict

        result = await recall(
            scenario.hidden.requirements,
            found_requirements(graph),
            embed=vectors,
            judge=judge,
            top_k=TOP_K,
            floor=FLOOR,
        )
        self.collected.pairs += [_pair(ctx.inputs.name, p) for p in result.pairs]
        at = found_after(graph)
        return {
            **{
                f"recall_k{k}": round(recall_at(result.matched, at, result.hidden, k), 4)
                for k in KS
            },
            "recall": round(result.recall, 4),
            "recall_partial": round(result.recall_partial, 4),
            "recall_all": round(result.recall_all, 4),
            "hidden": result.hidden,
            "matched": len(result.matched),
            "matched_shared": shared_matches(result.matched),
            "match_top_k": TOP_K,
            "match_floor": FLOOR,
            **by_group(scenario.hidden.requirements, result.matched),
        }


@dataclass
class QualityEvaluator(Evaluator[RunInputs, RunOutput, None]):
    async def evaluate(self, ctx: EvaluatorContext[RunInputs, RunOutput, None]) -> dict[str, float]:
        q = await quality(ctx.output.project)  # grounded and assumptions too (T-611)
        return {k: v for k, v in q.to_dict().items() if k in RESULT_FIELDS and v is not None}


def _pair(run: str, pair: Pair) -> dict[str, Any]:
    return {"run": run, **asdict(pair)}


Task = Callable[[RunInputs], Any]


def run_task(
    *,
    profile: str = "free",
    max_turns: int = 30,
    runs: Path,
    dialogs: Path | None = None,
    models: Mapping[str, Model] | None = None,
    sim_model: Model | None = None,
    root: Path = SCENARIOS,
    final: bool = False,
) -> Task:
    """The task of a case: the interview with the simulator, the project kept for the metrics."""

    async def task(inputs: RunInputs) -> RunOutput:
        options = METHODS[inputs.method]
        case = inputs.case
        if options.one_shot:
            row = await oneshot.run_one_shot(
                inputs.scenario,
                inputs.character,
                inputs.repeat,
                source=runs / "M1" / case,
                profile=profile,
                models=models,
                root=root,
                keep=runs / inputs.method,
                it_level=inputs.it_level,
                final=final,
            )
            return RunOutput(row, runs / inputs.method / case)
        questions = len(questionnaire()) if options.interviewer == "questionnaire" else max_turns
        row = await interview.run_interview(
            inputs.scenario,
            inputs.character,
            inputs.repeat,
            profile=profile,
            interviewer=options.interviewer,
            max_turns=questions,
            max_iter=options.max_iter,
            method=inputs.method,
            self_checks=options.self_checks,
            reviewer=options.reviewer,
            disabled=options.disabled,
            models=models,
            sim_model=sim_model,
            root=root,
            dialogs=None if dialogs is None else dialogs / inputs.method,  # a case per method
            keep=runs / inputs.method,
            it_level=inputs.it_level,
            final=final,
        )
        return RunOutput(row, runs / inputs.method / case)

    return task


def saved_task(rows: Mapping[str, interview.Row], runs: Path) -> Task:
    """The task of a case from a saved run: the interview CSV row and the kept project folder."""

    async def task(inputs: RunInputs) -> RunOutput:
        key = inputs.case
        return RunOutput(rows[key], runs / key)

    return task


async def evaluate(
    cases: Sequence[RunInputs],
    task: Task,
    *,
    profile: str = "free",
    judge_model: Model | None = None,
    embedder: EmbeddingModel | None = None,
    root: Path = SCENARIOS,
    max_usd: float | None = None,
    progress: Path | None = None,
    final: bool = False,
) -> tuple[list[Result], list[dict[str, Any]]]:
    """Run (or read) every case, score it, return the rows of results.csv and the judged pairs.

    max_usd — the dollars of the whole run (T-406): runs, the simulator and the judge. A case that
    would start once they are spent is not run; it is a row with the reason. The case that is
    running when the limit is passed runs to its end.

    progress — a JSON Lines file: every case is written to it as soon as it is scored, and a case
    already in it is not run again, except one not started for the limit and a first provider
    failure (`_runs_again`): the provider's failure gets one restart, a second one stays."""
    saved = _read_progress(progress)
    order = list(METHODS)  # M1 before B1: the one-shot reads the M1 interview of its case
    rank = {m: i for i, m in enumerate(order)}
    # a method outside the matrix (M2-human, T-306; older saved runs) goes after the matrix
    ordered = sorted(cases, key=lambda c: rank.get(c.method, len(order)))
    results: list[Result] = []
    pairs: list[dict[str, Any]] = []
    for inputs in ordered:
        before = saved.get(inputs.name)
        if before is not None and not _runs_again(before[0]):
            result, case_pairs = before
        elif max_usd is not None and (usd := sum(r.cost_usd for r in results)) >= max_usd:
            result = Result(
                inputs.name,
                inputs.scenario,
                inputs.character,
                inputs.method,
                inputs.repeat,
                error=f"{LIMIT_SPENT}: потрачено ${usd:.4f} из ${max_usd:.4f}",
            )
            case_pairs = []
        else:
            result, case_pairs = await _evaluate_one(
                inputs,
                task,
                profile=profile,
                judge_model=judge_model,
                embedder=embedder,
                root=root,
                final=final,
            )
            if before is not None:
                result.attempt = before[0].attempt + 1
            if progress is not None:
                _write_progress(progress, result, case_pairs)
        results.append(result)
        pairs += case_pairs
    return results, pairs


async def _evaluate_one(
    inputs: RunInputs,
    task: Task,
    *,
    profile: str,
    judge_model: Model | None,
    embedder: EmbeddingModel | None,
    root: Path,
    final: bool = False,
) -> tuple[Result, list[dict[str, Any]]]:
    """One case through pydantic-evals: the run (or the saved one) and its scores."""
    collected = Collected()
    dataset: Dataset[RunInputs, RunOutput, None] = Dataset(
        name="reqgraph",
        cases=[Case(name=inputs.name, inputs=inputs)],
        evaluators=[
            RecallEvaluator(collected, profile, judge_model, embedder, root, final),
            QualityEvaluator(),
        ],
    )
    report = await dataset.evaluate(task, max_concurrency=1, progress=False)
    if report.failures:
        failure = report.failures[0]
        error = failure.error_message[:300]
        result = Result(
            inputs.name,
            inputs.scenario,
            inputs.character,
            inputs.method,
            inputs.repeat,
            error=error,
        )
        return result, []
    case = report.cases[0]
    scores = {k: v.value for k, v in case.scores.items()}
    result = _result(case.inputs, case.output.row, scores, collected, case.name)
    if case.evaluator_failures:  # an evaluator that failed is a result too
        result.error = "; ".join(f.error_message[:150] for f in case.evaluator_failures)
    return result, collected.pairs


# Exceptions of a provider, not of a method: the run is restarted once (analysis plan, author 24.12)
PROVIDER_ERRORS = (
    "ModelHTTPError",
    "ModelAPIError",
    # pydantic-ai's categories of a provider's error (Polza.ai embeddings 503 on 24.12)
    "ModelRateLimitError",
    "ModelQuotaExceededError",
    "ModelUnavailableError",
    "ModelOverloadedError",
    "ModelServerError",
    "ModelConnectionError",
    "ModelRequestTimeout",
    "FallbackExceptionGroup",
    "APIConnectionError",
    "APITimeoutError",
    "TimeoutError",
    "ConnectionError",
)


def provider_failure(error: str) -> bool:
    """The run's error came from the provider (HTTP, connection, timeout), not from the method."""
    return error.split(":", 1)[0].strip() in PROVIDER_ERRORS


def _runs_again(saved: Result) -> bool:
    """A saved case runs again on --resume: one not started for the $ limit, or the first provider
    failure. A method's failure and a second provider failure stay: they are results (0 in the
    analysis)."""
    if not saved.error:
        return False
    if saved.error.startswith(LIMIT_SPENT):
        return True
    return provider_failure(saved.error) and saved.attempt < 2


async def rescore(
    progress: Path,
    runs: Path,
    *,
    match: str,
    profile: str = "free",
    judge_model: Model | None = None,
    embedder: EmbeddingModel | None = None,
    root: Path = SCENARIOS,
    final: bool = False,
) -> list[Result]:
    """Score again the saved cases whose scoring failed with an error containing ``match`` (the
    embedding model's name, 24.12): the interview ran to its end and its project is kept in
    ``runs/<method>/<case>``, so only the metrics are asked again — no new interview. The new
    result is appended to ``progress`` (the last line of a case wins) and returned."""
    done: list[Result] = []
    for before, _ in _read_progress(progress).values():
        if match not in before.error or not before.turns:
            continue
        level = None if before.it_level == "persona" else int(before.it_level or 3)
        inputs = RunInputs(
            before.scenario,
            cast("Character", before.character),
            cast("Method", before.method),
            before.repeat,
            level,
        )
        project = runs / before.method / inputs.case
        if not project.is_dir():
            continue
        names = {f.name for f in fields(interview.Row)}
        row = interview.Row(
            **{k: v for k, v in asdict(before).items() if k in names and k != "error"}
        )
        row.latency_ms = round(before.minutes * 60000)
        row.prompt_hashes = "; ".join(
            h for h in before.prompt_hashes.split("; ") if not h.startswith("judge/")
        )
        task = saved_task({inputs.case: row}, runs / before.method)
        result, pairs = await _evaluate_one(
            inputs,
            task,
            profile=profile,
            judge_model=judge_model,
            embedder=embedder,
            root=root,
            final=final,
        )
        result.attempt, result.rescored = before.attempt, True
        _write_progress(progress, result, pairs)
        done.append(result)
    return done


def _read_progress(path: Path | None) -> dict[str, tuple[Result, list[dict[str, Any]]]]:
    if path is None or not path.is_file():
        return {}
    saved = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            data = json.loads(line)
            result = Result(**data["result"])
            saved[result.run] = (result, data["pairs"])
    return saved


def _write_progress(path: Path, result: Result, pairs: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"result": asdict(result), "pairs": list(pairs)}, ensure_ascii=False)
    with path.open("a", encoding="utf-8") as out:
        out.write(line + "\n")


def _result(
    inputs: RunInputs,
    row: interview.Row,
    scores: Mapping[str, Any],
    collected: Collected,
    name: str,
) -> Result:
    judge = collected.judge_calls.get(name, [])
    result = Result(
        name,
        inputs.scenario,
        inputs.character,
        inputs.method,
        inputs.repeat,
        models=row.models,
        temperature=row.temperature,
        sim_temperature=row.sim_temperature,
        seed=row.seed,
        llm_seed=row.llm_seed,
        prompt_hashes=_with_judge_prompt(row.prompt_hashes, bool(judge)),
        package_version=row.package_version or version("reqgraph"),
        judge_model=interview.models_of([asdict(s) for s in judge]).removeprefix("judge="),
        embedding_model=collected.embedding_model,
        upstreams="; ".join(
            filter(None, [row.upstreams, interview.upstreams_of([asdict(s) for s in judge])])
        ),
        turns=row.turns,
        end=row.end,
        it_level=row.it_level,
        not_understood=row.not_understood,
        question_retries=row.question_retries,
        llm_calls=row.llm_calls + len(judge),
        fallback_calls=row.fallback_calls + sum(s.fallback for s in judge),
        failed_calls=row.failed_calls + sum(s.outcome == "failed" for s in judge),
        llm_failed=row.llm_failed,
        stops=row.stops,
        input_tokens=row.input_tokens + sum(s.input_tokens for s in judge),
        output_tokens=row.output_tokens + sum(s.output_tokens for s in judge),
        cost_usd=round(row.cost_usd + sum(s.cost_usd for s in judge), 6),
        minutes=round((row.latency_ms + sum(s.latency_ms for s in judge)) / 60000, 2),
        error=row.error,
    )
    for key, value in scores.items():
        if key in RESULT_FIELDS:
            setattr(result, key, value)
    result.requirements = int(result.requirements)
    if result.match_top_k is not None:
        result.match_top_k = int(result.match_top_k)
    result.hidden, result.matched, result.errors = (
        int(result.hidden),
        int(result.matched),
        int(result.errors),
    )
    for key in (
        "hidden_typical",
        "hidden_unique",
        "matched_typical",
        "matched_unique",
        "matched_shared",
        "assumptions",
        "from_brief",
    ):
        if (value := getattr(result, key)) is not None:
            setattr(result, key, int(value))
    if row.turns:
        result.recall_per_10q = round(result.matched / row.turns * 10, 3)
    return result


def _with_judge_prompt(hashes: str, judged: bool) -> str:
    """The run's prompt hashes and, if the judge was asked, its template (audit P1-4)."""
    if not judged:
        return hashes
    prompt = judge_prompt()
    return "; ".join(filter(None, [hashes, f"{prompt.name}={prompt.hash}"]))


def write_results(results: Sequence[Result], path: Path) -> None:
    _write(path, RESULT_FIELDS, [asdict(r) for r in results])


def write_pairs(pairs: Sequence[dict[str, Any]], path: Path) -> None:
    _write(path, PAIR_FIELDS, pairs)


def _write(path: Path, names: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(names), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_interview_rows(path: Path) -> dict[str, interview.Row]:
    """Rows of a reqgraph-evals interview CSV, keyed like the kept project folders."""
    rows: dict[str, interview.Row] = {}
    types = {f.name: f.type for f in fields(interview.Row)}
    with path.open(encoding="utf-8") as fh:
        for raw in csv.DictReader(fh):
            data: dict[str, Any] = {}
            for name, value in raw.items():
                kind = str(types[name])
                if "int" in kind and "None" not in kind:
                    data[name] = int(value or 0)
                elif "float" in kind:
                    data[name] = float(value or 0)
                elif "None" in kind:
                    data[name] = int(value) if value else None
                else:
                    data[name] = value
            row = interview.Row(**data)
            level = None if row.it_level == "persona" else int(row.it_level or 3)
            rows[interview.case_key(row.scenario, row.character, row.repeat, level)] = row
    return rows


def _group(share: float | None, matched: int | None, hidden: int | None) -> str:
    return "—" if share is None else f"{share:.0%} ({matched}/{hidden})"


def summary_markdown(results: Sequence[Result]) -> str:
    lines = [
        "# Метрики прогонов (T-304)",
        "",
        "recall — доля скрытых требований вне брифа, которые рассказал заказчик и система нашла "
        "полностью (сопоставление: эмбеддинги → судья); с частичными — вместе с найденными "
        "частично (тема без чисел или главного условия); recall_all — по всему эталону, с брифом "
        "и допущениями, только полные. Типовых и уникальных — recall по группам эталона (T-308, "
        "правило — evals/scenarios/README.md); «—» — эталон не размечен.",
        "",
        "| Прогон | Вопросов | recall | с частичными | recall_all | типовых | уникальных "
        "| на 10 вопросов "
        "| Требований | Обоснованных | Неоднозначных | Validity | Soundness | Trace | Сироты "
        "| Ошибок "
        "| Вызовов LLM | $ | Минут | Ошибка |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.run} | {r.turns} | {r.recall:.0%} ({r.matched}/{r.hidden}) "
            f"| {r.recall_partial:.0%} | {r.recall_all:.0%} "
            f"| {_group(r.recall_typical, r.matched_typical, r.hidden_typical)} "
            f"| {_group(r.recall_unique, r.matched_unique, r.hidden_unique)} "
            f"| {r.recall_per_10q} | {r.requirements} | {_share(r.grounded)} "
            f"| {r.ambiguity:.0%} | {r.validity:.0%} "
            f"| {r.soundness:.0%} | {r.trace_coverage:.0%} | {r.orphan_rate:.0%} | {r.errors} "
            f"| {r.llm_calls} | {r.cost_usd:.4f} | {r.minutes} | {r.error} |"
        )
    return "\n".join([*lines, "", *methods_markdown(results)]) + "\n"


def _share(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _mean_share(values: Sequence[float | None]) -> str:
    """Mean of a share the older runs have not (T-611): «—» when no run has it."""
    known = [v for v in values if v is not None]
    return _share(_mean(known)) if known else "—"


def methods_markdown(results: Sequence[Result]) -> list[str]:
    """Means of every method over its runs without an error, money and time over all of them,
    and bar charts (Mermaid, GitHub draws them), methods in the order of METHODS (T-406)."""
    levels = sorted({r.it_level for r in results})

    def label(r: Result) -> str:  # several IT levels (T-316): a row per method and level
        return r.method if len(levels) == 1 else f"{r.method} · ИТ {r.it_level}"

    present = {(r.method, r.it_level): r for r in results}
    order = [label(present[m, lvl]) for m in METHODS for lvl in levels if (m, lvl) in present]
    lines = [
        "## Сводка по методам",
        "",
        "Средние — по прогонам без ошибки; $ и минуты — по всем прогонам метода.",
        "",
        *_failed_note(results, order, label),
        "| Метод | Прогонов | без ошибки | recall | с частичными | Требований | Обоснованных "
        "| Ошибок проверок | $ | Минут |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    recalls: dict[str, int] = {}
    money: dict[str, float] = {}
    for method in order:
        runs = [r for r in results if label(r) == method]
        clean = [r for r in runs if not r.error]
        money[method] = sum(r.cost_usd for r in runs)
        minutes = round(sum(r.minutes for r in runs), 2)
        if clean:
            recalls[method] = round(_mean([r.recall for r in clean]) * 100)
            means = (
                f"{_mean([r.recall for r in clean]):.0%} "
                f"| {_mean([r.recall_partial for r in clean]):.0%} "
                f"| {_mean([r.requirements for r in clean]):.1f} "
                f"| {_mean_share([r.grounded for r in clean])} "
                f"| {_mean([r.errors for r in clean]):.1f}"
            )
        else:
            means = "— | — | — | — | —"
        lines.append(
            f"| {method} | {len(runs)} | {len(clean)} | {means} | {money[method]:.4f} | {minutes} |"
        )
    if recalls:
        lines += _bars("recall по методам, %", "recall, %", recalls, 100)
    lines += _by_questions(results, order, label)
    spent = {m: usd for m, usd in money.items() if usd > 0}
    if spent:
        top = max(spent.values())
        lines += _bars("$ по методам", "$", {m: round(v, 4) for m, v in spent.items()}, top)
    return lines


def _failed_note(
    results: Sequence[Result], order: Sequence[str], label: Callable[[Result], str]
) -> list[str]:
    """A warning when some runs failed (audit P2-1): the means above leave them out, so a method
    that fails more often looks better than it is; the comparison itself goes by T-614."""
    failed = []
    for method in order:
        runs = [r for r in results if label(r) == method]
        if bad := sum(bool(r.error) for r in runs):
            failed.append(f"{method} — {bad} из {len(runs)}")
    if not failed:
        return []
    return [
        f"> Упавшие прогоны не входят в средние: {', '.join(failed)}. Сравнивать методы — по "
        "`reqgraph-evals stats compare` с правилом учёта упавших из плана анализа (T-614), "
        "а не по этой таблице.",
        "",
    ]


def _by_questions(
    results: Sequence[Result], order: Sequence[str], label: Callable[[Result], str]
) -> list[str]:
    """recall after k questions per method (T-612): methods compared at the same number of
    questions; k beyond a run's own length keeps its final recall."""
    rows: list[str] = []
    at12: dict[str, int] = {}
    for method in order:
        clean = [r for r in results if label(r) == method and not r.error]
        values = [[getattr(r, f"recall_k{k}") for r in clean] for k in KS]
        if not clean or any(v is None for vs in values for v in vs):
            continue  # runs scored before T-612 have no recall_k*
        means = [_mean([float(v) for v in vs]) for vs in values]
        rows.append(f"| {method} | " + " | ".join(f"{m:.0%}" for m in means) + " |")
        at12[method] = round(means[KS.index(12)] * 100)
    if not rows:
        return []
    head = " | ".join(f"после {k}" for k in KS)
    lines = [
        "",
        "## recall после k вопросов",
        "",
        "Сравнение методов при одинаковом числе вопросов (T-612): требование засчитывается на шаге "
        "k, если оно выведено из первых k ответов заказчика.",
        "",
        f"| Метод | {head} |",
        "|---" * (len(KS) + 1) + "|",
        *rows,
    ]
    return lines + _bars("recall после 12 вопросов, %", "recall, %", at12, 100)


def _bars(title: str, axis: str, values: Mapping[str, float], top: float) -> list[str]:
    names = ", ".join(f'"{m}"' for m in values)
    bars = ", ".join(str(v) for v in values.values())
    return [
        "",
        "```mermaid",
        "xychart-beta",
        f'    title "{title}"',
        f"    x-axis [{names}]",
        f'    y-axis "{axis}" 0 --> {top}',
        f"    bar [{bars}]",
        "```",
    ]
