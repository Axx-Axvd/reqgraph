"""T-806: the vague client — the Analyst that updates what was told in general words (R1) against
the Analyst of S6 (R0), both replayed on kept dev interviews.

The questions and answers of a kept interview are asked again in the same order
(interviewer="script", no model asks, no simulator answers), so both arms read the same words and
only the Analyst differs: R1 sees its assumptions marked and the rule of analyst/refine.md. The
pipeline after the interview (Modeler, Standards, checks, repair) is the one of S6. Both arms are
scored by the same harness, judge and embeddings. The protocol and the decision rule are in
evals/validity/refine-protocol.md, committed before the run; the rule is counted by `decide`.
Test scenarios are refused: this experiment is outside S6.

    uv run python -m reqgraph_evals.refine run --source hy=<папка M2> ... --out <папка> \\
      --profile polza --max-usd 2.6
    uv run python -m reqgraph_evals.refine report --results <results.csv> --name <имя>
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
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from importlib.metadata import version
from pathlib import Path
from typing import Any, cast

from pydantic_ai.models import Model
from reqgraph.agents.interview import EVENTS, interview_project
from reqgraph.agents.prompts import load_prompt
from reqgraph.agents.run import init_project
from reqgraph.llm.config import load_roles
from reqgraph.sim.stakeholder import Character

from reqgraph_evals import interview
from reqgraph_evals.interview import Row, models_of, upstreams_of
from reqgraph_evals.metrics import harness
from reqgraph_evals.metrics.harness import LIMIT_SPENT
from reqgraph_evals.scenario import load_scenario

ARMS = ("R0", "R1")  # R0 — the Analyst of S6, R1 — with analyst/refine.md (T-806)
PRIMARY = "recall"
DESCRIPTIVE = ("recall_partial", "recall_k12", "ambiguity", "soundness", "validity", "assumptions")
WORST = {"ambiguity": 1.0}  # a failed run: recall 0, ambiguity 1 (analysis plan of S6)
MAX_FAILED = 1  # failed replays in an arm above this: no conclusion
VAGUE_PAIRS = 9  # 3 kept runs × 3 dev scenarios, the vague client
GUARD_PAIRS = 6  # 3 dev scenarios × cooperative and contradictory, one kept run
GUARD_RECALL = -0.05  # R1 − R0 of recall on the guard cases, not below
GUARD_AMBIGUITY = 0.05  # R1 − R0 of ambiguity on all cases, not above
MAX_USD = 2.7  # ≈ 400 ₽ by the key (protocol, section 7); over this — a new protocol

_CASE = re.compile(r"^(dev-\d+)-(cooperative|vague|contradictory)-r(\d+)$")
_LABEL = re.compile(r"^[a-z0-9]+$")


@dataclass(frozen=True)
class Source:
    """A kept interview: the run it comes from (label), scenario, character, repeat, folder."""

    label: str
    scenario: str
    character: Character
    repeat: int
    folder: Path

    @property
    def key(self) -> str:
        return interview.case_key(self.scenario, self.character, self.repeat)


def sources(folders: Mapping[str, Path], characters: Mapping[str, Sequence[str]]) -> list[Source]:
    """The kept interviews of each run's method folder, only the characters named for the run;
    dev scenarios only."""
    found: list[Source] = []
    for label, folder in folders.items():
        if not _LABEL.fullmatch(label):
            raise ValueError(f"{label}: метка прогона — латинские буквы и цифры")
        for path in sorted(p for p in folder.iterdir() if p.is_dir()):
            match = _CASE.match(path.name)
            if match is None:
                raise ValueError(f"{path.name}: не dev-случай; test-сценарии вне S6 не открываем")
            scenario, character, repeat = match.groups()
            if character in characters.get(label, ()):
                found.append(
                    Source(label, scenario, cast("Character", character), int(repeat), path)
                )
    return found


def method_name(arm: str, source: Source) -> str:
    return f"{arm}-{source.label}"


def inputs_of(arm: str, source: Source) -> harness.RunInputs:
    return harness.RunInputs(
        source.scenario,
        source.character,
        cast("harness.Method", method_name(arm, source)),
        source.repeat,
    )


def cases(found: Sequence[Source]) -> list[harness.RunInputs]:
    """R0 and R1 of every kept interview side by side: a drift of the provider hits both arms."""
    return [inputs_of(arm, s) for s in found for arm in ARMS]


# --- the replay -----------------------------------------------------------------------------


def script_of(folder: Path) -> list[tuple[str, str]]:
    """The (question, answer) pairs of a kept interview in order; the brief turns before the first
    question are left out (intake writes them again from brief.md)."""
    path = folder / "interview" / "transcript.jsonl"
    turns = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    pairs: list[tuple[str, str]] = []
    question: str | None = None
    for turn in turns:
        if turn["role"] == "agent":
            question = turn["text"]
        elif question is not None:
            pairs.append((question, turn["text"]))
            question = None
    return pairs


def _events(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _fill(row: Row, events: Sequence[dict[str, Any]], refine: bool) -> None:
    calls = [e for e in events if e["type"] == "llm_call"]
    row.llm_calls = len(calls)
    row.models = models_of(calls)
    row.upstreams = upstreams_of(calls)
    row.fallback_calls = sum(bool(c.get("fallback")) for c in calls)
    row.failed_calls = sum(c.get("outcome") == "failed" for c in calls)
    row.llm_failed = sum(e["type"] == "llm_failed" for e in events)
    row.stops = ", ".join(
        f"{e.get('reason', '')}@{e.get('node', '')}" for e in events if e["type"] == "stop"
    )
    hashes = {c["prompt"]: c["prompt_hash"] for c in calls if "prompt" in c}
    if refine:  # appended to analyst/extract, so the calls record only the extract's hash
        rule = load_prompt("analyst/refine")
        hashes[rule.name] = rule.hash
    row.prompt_hashes = "; ".join(f"{k}={v}" for k, v in sorted(hashes.items()))
    row.input_tokens = sum(c["input_tokens"] for c in calls)
    row.output_tokens = sum(c["output_tokens"] for c in calls)
    row.cost_usd = round(sum(c["cost_usd"] for c in calls), 6)
    row.latency_ms = sum(c["latency_ms"] for c in calls)
    ends = [e["reason"] for e in events if e["type"] == "interview_end"]
    row.end = ends[-1] if ends else ""
    row.turns = sum(e["type"] == "answer" for e in events)


async def replay(
    arm: str,
    source: Source,
    out: Path,
    *,
    profile: str,
    models: Mapping[str, Model] | None = None,
) -> Row:
    """One kept interview asked again with the Analyst of the arm; the project goes to
    <out>/<arm>-<label>/<case> for the scoring."""
    scenario = load_scenario(source.scenario)  # dev only: a test one raises SealedScenario
    cfg = load_roles()
    row = Row(
        source.scenario,
        source.character,
        source.repeat,
        interviewer="script",
        method=method_name(arm, source),
        package_version=version("reqgraph"),
    )
    row.temperature = cfg.temperature("analyst")
    row.seed = (cfg.defaults.seed or 0) + source.repeat  # the seed of the kept interview
    row.llm_seed = cfg.defaults.seed
    pairs = script_of(source.folder)
    answers = [a for _, a in pairs]

    async def answer(question: str, number: int) -> str:
        return answers[number - 1]

    brief = (source.folder / "brief.md").read_text(encoding="utf-8")
    target = out / method_name(arm, source) / source.key
    with tempfile.TemporaryDirectory() as tmp:
        project = init_project(
            Path(tmp) / source.scenario,
            name=scenario.info.title,
            brief=brief,
            project_id=source.scenario,
        )
        try:
            await interview_project(
                project,
                answer,
                profile=profile,
                interviewer="script",
                script=tuple(q for q, _ in pairs),
                refine=arm == "R1",
                max_turns=len(pairs),
                offline=True,
                models=models,
            )
        except Exception as exc:  # a failed run is a result too (CLAUDE.md, honesty)
            row.error = f"{type(exc).__name__}: {exc}"[:300]
        _fill(row, _events(project / "reports" / EVENTS), arm == "R1")
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(project, target, ignore=shutil.ignore_patterns(".reqgraph"))
    return row


def task(
    found: Sequence[Source], out: Path, *, profile: str, models: Mapping[str, Model] | None = None
) -> harness.Task:
    by_key = {(method_name(arm, s), s.key): s for s in found for arm in ARMS}

    async def run(inputs: harness.RunInputs) -> harness.RunOutput:
        method = str(inputs.method)
        source = by_key[(method, inputs.case)]
        row = await replay(method.split("-", 1)[0], source, out, profile=profile, models=models)
        return harness.RunOutput(row, out / method / source.key)

    return run


async def run(
    found: Sequence[Source],
    out: Path,
    *,
    profile: str,
    max_usd: float,
    progress: Path,
    models: Mapping[str, Model] | None = None,
    judge_model: Model | None = None,
    embedder: Any = None,
) -> tuple[list[harness.Result], list[dict[str, Any]]]:
    if max_usd > MAX_USD:
        raise ValueError(f"--max-usd {max_usd} больше ${MAX_USD}: это уже другой протокол")
    return await harness.evaluate(
        cases(found),
        task(found, out, profile=profile, models=models),
        profile=profile,
        judge_model=judge_model,
        embedder=embedder,
        max_usd=max_usd,
        progress=progress,
    )


# --- the decision rule ----------------------------------------------------------------------


def value(row: Mapping[str, Any], metric: str) -> float:
    if row.get("error"):
        return WORST.get(metric, 0.0)
    text = row.get(metric)
    if text is None or text == "":  # a finished run without the metric is broken data
        raise ValueError(f"{row.get('run')}: нет значения {metric}")
    return float(text)


Key = tuple[str, str, str, str]  # label, scenario, character, repeat


def by_arm(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[Key, Mapping[str, Any]]]:
    found: dict[str, dict[Key, Mapping[str, Any]]] = {arm: {} for arm in ARMS}
    for row in rows:
        if str(row.get("error") or "").startswith(LIMIT_SPENT):
            continue  # not started for the run's $ limit: not a pair (protocol, section 5)
        arm, _, label = str(row["method"]).partition("-")
        if arm in found:
            key = (label, str(row["scenario"]), str(row["character"]), str(row["repeat"]))
            found[arm][key] = row  # a re-run replaces the first attempt
    return found


@dataclass
class Diff:
    metric: str
    n: int
    mean_r0: float
    mean_r1: float
    mean: float
    noise: float  # two standard errors of the mean difference
    by_scenario: dict[str, float]


def diff(
    arms: Mapping[str, Mapping[Key, Mapping[str, Any]]], metric: str, characters: Sequence[str]
) -> Diff:
    keys = sorted(k for k in set(arms["R0"]) & set(arms["R1"]) if k[2] in characters)
    d = [value(arms["R1"][k], metric) - value(arms["R0"][k], metric) for k in keys]
    n = len(d)
    groups: dict[str, list[float]] = {}
    for k, x in zip(keys, d, strict=True):
        groups.setdefault(k[1], []).append(x)
    return Diff(
        metric,
        n,
        statistics.fmean(value(arms["R0"][k], metric) for k in keys) if n else 0.0,
        statistics.fmean(value(arms["R1"][k], metric) for k in keys) if n else 0.0,
        statistics.fmean(d) if n else 0.0,
        2 * statistics.stdev(d) / math.sqrt(n) if n > 1 else 0.0,
        {s: statistics.fmean(v) for s, v in sorted(groups.items())},
    )


VAGUE = ("vague",)
GUARD = ("cooperative", "contradictory")
ALL = ("vague", *GUARD)


def failed(arm: Mapping[Key, Mapping[str, Any]]) -> list[str]:
    return [str(r["run"]) for r in arm.values() if r.get("error")]


def decide(rows: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    """The outcome of the rule (section 5 of the protocol) and why."""
    arms = by_arm(rows)
    vague = diff(arms, PRIMARY, VAGUE)
    guard = diff(arms, PRIMARY, GUARD)
    if vague.n < VAGUE_PAIRS or guard.n < GUARD_PAIRS:
        return (
            "нет вывода",
            f"пар: расплывчатый {vague.n} из {VAGUE_PAIRS}, прочие {guard.n} из {GUARD_PAIRS}",
        )
    for arm in ARMS:
        if len(failed(arms[arm])) > MAX_FAILED:
            return (
                "нет вывода",
                f"у {arm} упало {len(failed(arms[arm]))} прогона (можно {MAX_FAILED})",
            )
    signs = list(vague.by_scenario.values())
    if vague.mean < -vague.noise and all(x < 0 for x in signs):
        return "хуже", "у расплывчатого среднее меньше минус шума и меньше нуля в каждом сценарии"
    if not (vague.mean > vague.noise and all(x > 0 for x in signs)):
        return (
            "неразличимы",
            "у расплывчатого разность в пределах шума или знак не один во всех сценариях",
        )
    if guard.mean < GUARD_RECALL:
        return (
            "не принимается",
            f"у прочих характеров recall упал на {pp(-guard.mean)[1:]} п. п. (можно 5)",
        )
    ambiguity = diff(arms, "ambiguity", ALL)
    if ambiguity.mean > GUARD_AMBIGUITY:
        return (
            "не принимается",
            f"неоднозначность выросла на {pp(ambiguity.mean)[1:]} п. п. (можно 5)",
        )
    return (
        "лучше",
        "у расплывчатого среднее больше шума и больше нуля в каждом сценарии, охрана выполнена",
    )


MEANING = {
    "лучше": "правило уточнения — кандидат в Analyst продукта; в main оно идёт выключенным, "
    "включение и проверка на живых интервью — отдельным решением автора; выводы S6 не меняются",
    "хуже": "правило мешает Analyst; Analyst S6 остаётся",
    "неразличимы": "выигрыша на этих данных нет; Analyst S6 остаётся (правило проще не добавлять)",
    "не принимается": "расплывчатому правило помогает, но вредит остальным; Analyst S6 остаётся",
    "нет вывода": "замер не отвечает на вопрос; повтор — только новым решением автора",
}


def pp(x: float) -> str:
    return f"{x * 100:+.1f}".replace(".", ",")


def pct(x: float) -> str:
    return f"{x * 100:.1f}%".replace(".", ",")


def mean_cost(arm: Mapping[Key, Mapping[str, Any]]) -> float:
    costs = [float(r.get("cost_usd") or 0) for r in arm.values()]
    return statistics.fmean(costs) if costs else 0.0


def summary_markdown(name: str, rows: Sequence[Mapping[str, Any]]) -> str:
    arms = by_arm(rows)
    outcome, why = decide(rows)
    lines = [
        f"# T-806: Analyst, который уточняет сказанное в общих словах, — {name}",
        "",
        "Правило записано до запуска (`evals/validity/refine-protocol.md`), считает код "
        "(`reqgraph_evals.refine`). Повтор сохранённых dev-интервью: вопросы и ответы те же, "
        "меняется только Analyst. Dev — направление, не вывод.",
        "",
        f"**Итог: {outcome}** — {why}. Что это значит: {MEANING[outcome]}.",
        "",
        f"Упали: R0 {len(failed(arms['R0']))}, R1 {len(failed(arms['R1']))}.",
        "",
        "| Метрика | Случаи | Пар | R0 | R1 | R1 − R0, п. п. | шум (2 SE), п. п. | по сценариям |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for metric in (PRIMARY, *DESCRIPTIVE):
        for label, chars in (("расплывчатый", VAGUE), ("прочие", GUARD)):
            x = diff(arms, metric, chars)
            scale = 1.0 if metric != "assumptions" else 0.01  # a count, shown as is
            head = f"**{metric}** (решает)" if metric == PRIMARY and chars == VAGUE else metric
            scen = ", ".join(f"{k} {pp(v * scale)}" for k, v in x.by_scenario.items())
            if metric == "assumptions":
                cells = f"{x.mean_r0:.1f} | {x.mean_r1:.1f} | {x.mean:+.1f} | ±{x.noise:.1f}"
            else:
                cells = f"{pct(x.mean_r0)} | {pct(x.mean_r1)} | {pp(x.mean)} | ±{pp(x.noise)[1:]}"
            lines.append(f"| {head} | {label} | {x.n} | {cells} | {scen} |")
    lines += [
        "",
        f"Цена повтора по results.csv: R0 ${mean_cost(arms['R0']):.4f}, "
        f"R1 ${mean_cost(arms['R1']):.4f}.",
        "",
    ]
    return "\n".join(lines)


def read_results(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _source_arg(text: str) -> tuple[str, Path, list[str]]:
    """label=folder[:characters] — characters comma-separated, all three by default; a folder
    with a drive letter (C:\\…) keeps its colon."""
    label, _, rest = text.partition("=")
    folder, sep, chars = rest.rpartition(":")
    names = chars.split(",")
    if not sep or not all(c in interview.CHARACTERS for c in names):
        return label, Path(rest), list(interview.CHARACTERS)
    return label, Path(folder), names


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m reqgraph_evals.refine",
        description="T-806: Analyst с уточнением против Analyst S6 на сохранённых dev-интервью",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="повторить интервью обоими плечами и оценить (нужна сеть)")
    go.add_argument(
        "--source",
        action="append",
        required=True,
        help="метка=папка M2 сохранённого прогона[:характеры через запятую]",
    )
    go.add_argument("--out", type=Path, required=True, help="проекты плеч (вне репозитория)")
    go.add_argument("--profile", required=True)
    go.add_argument("--max-usd", type=float, required=True)
    go.add_argument("--name", default=f"{date.today().isoformat()}-refine")
    go.add_argument("--reports", type=Path, default=Path("evals/reports"))
    report = sub.add_parser("report", help="решение по правилу из сохранённых результатов")
    report.add_argument("--results", type=Path, required=True)
    report.add_argument("--name", required=True)
    args = parser.parse_args(argv)
    if args.command == "report":
        print(summary_markdown(args.name, read_results(args.results)), end="")
        return 0
    parsed = [_source_arg(s) for s in args.source]
    found = sources({lb: f for lb, f, _ in parsed}, {lb: c for lb, _, c in parsed})
    progress = args.reports / f"refine-{args.name}.progress.jsonl"
    results, pairs = asyncio.run(
        run(found, args.out, profile=args.profile, max_usd=args.max_usd, progress=progress)
    )
    harness.write_results(results, args.reports / f"refine-{args.name}.csv")
    harness.write_pairs(pairs, args.reports / "labels" / f"pairs-refine-{args.name}.csv")
    text = summary_markdown(args.name, [asdict(r) for r in results])
    (args.reports / f"refine-{args.name}.md").write_text(text, encoding="utf-8")
    print(f"повторов: {len(results)}, потрачено ${sum(r.cost_usd for r in results):.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
