"""Command line: ``reqgraph-evals probe | rescore | analyst | modeler | uml | standards | repair |
scenarios | interview | metrics | matrix | budget | grounded | blind | judge-check | label |
agreement | human | pure | simvalid | page | expert``."""

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast

import typer

from reqgraph_evals import analyst, interview, modeler, probe, repair, standards, uml
from reqgraph_evals import scenario as scenario_files

if TYPE_CHECKING:
    from reqgraph.sim.stakeholder import Character

    from reqgraph_evals import cbr
    from reqgraph_evals import human as human_session
    from reqgraph_evals.metrics import harness

app = typer.Typer(name="reqgraph-evals", no_args_is_help=True, add_completion=False)
REPORTS = Path(__file__).resolve().parent.parent / "reports"


@app.callback()
def main() -> None:
    """reqgraph evaluation tools."""


MAX_USD = 5.0  # dollars of one matrix run without --allow-over-5 (T-406)


@app.command("probe")
def probe_cmd(
    models: Annotated[str, typer.Option(help="модели через запятую: провайдер/модель")],
    repeat: Annotated[int, typer.Option(min=1, help="сколько раз прогнать все задачи")] = 1,
    judge: Annotated[
        bool, typer.Option(help="LLM-судья для блока rewrite (отдельная колонка)")
    ] = False,
    concurrency: Annotated[int, typer.Option(min=1, help="параллельных задач на модель")] = 1,
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Прогнать 20 задач probe на моделях и сохранить CSV и сводку в Markdown."""
    dataset = probe.build_dataset(judge=judge)
    rows: list[probe.Row] = []
    for model_id in [m.strip() for m in models.split(",") if m.strip()]:
        typer.echo(f"probe: {model_id} x{repeat}")
        rows += asyncio.run(probe.run_model(model_id, repeat, dataset, concurrency))
    stem = f"probe-{date.today().isoformat()}{'-' + tag if tag else ''}"
    probe.write_csv(rows, out / f"{stem}.csv")
    summary = probe.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md")


@app.command("rescore")
def rescore_cmd(
    report: Annotated[Path, typer.Argument(help="CSV отчёта probe", exists=True, dir_okay=False)],
) -> None:
    """Пересчитать оценки по сохранённым ответам (модели не вызываются); перезаписать CSV и MD."""
    rows = probe.rescore(probe.read_csv(report))
    probe.write_csv(rows, report)
    summary = probe.summary_markdown(rows)
    report.with_suffix(".md").write_text(summary, encoding="utf-8")
    typer.echo(summary)


@app.command("analyst")
def analyst_cmd(
    scenarios: Annotated[str, typer.Option(help="сценарии через запятую")] = ",".join(analyst.DEV),
    repeat: Annotated[int, typer.Option(min=1, help="сколько раз прогнать каждый")] = 1,
    profile: Annotated[str, typer.Option(help="профиль llm/roles.yaml")] = "free",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
    brief: Annotated[
        bool, typer.Option(help="считать найденные факты брифа (судья, T-311)")
    ] = True,
    save: Annotated[
        bool, typer.Option("--save-runs", help="требования каждого прогона в evals/runs/ (T-311)")
    ] = False,
) -> None:
    """Прогнать Analyst на dev-брифах (T-202): валидность патча, доля нарушений ISO-001/003,
    факты брифа и разброс ФТ по повторам (T-311)."""
    rows: list[analyst.Row] = []
    stem = f"analyst-{date.today().isoformat()}-{profile}{'-' + tag if tag else ''}"
    runs = Path(__file__).resolve().parent.parent / "runs" / stem if save else None
    for scenario in [s.strip() for s in scenarios.split(",") if s.strip()]:
        for index in range(1, repeat + 1):
            typer.echo(f"analyst: {scenario} #{index}")
            rows.append(
                asyncio.run(
                    analyst.run_scenario(
                        scenario, index, profile=profile, brief_recall=brief, save=runs
                    )
                )
            )
    analyst.write_csv(rows, out / f"{stem}.csv")
    summary = analyst.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md")


@app.command("modeler")
def modeler_cmd(
    scenarios: Annotated[str, typer.Option(help="сценарии через запятую")] = ",".join(analyst.DEV),
    repeat: Annotated[int, typer.Option(min=1, help="сколько раз прогнать каждый")] = 1,
    profile: Annotated[str, typer.Option(help="профиль llm/roles.yaml")] = "free",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Прогнать Analyst → Modeler на dev-брифах (T-203): SCH-002 и доля процессов без SND-001."""
    rows: list[modeler.Row] = []
    for scenario in [s.strip() for s in scenarios.split(",") if s.strip()]:
        for index in range(1, repeat + 1):
            typer.echo(f"modeler: {scenario} #{index}")
            rows.append(asyncio.run(modeler.run_scenario(scenario, index, profile=profile)))
    stem = f"modeler-{date.today().isoformat()}-{profile}{'-' + tag if tag else ''}"
    modeler.write_csv(rows, out / f"{stem}.csv")
    summary = modeler.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md")


@app.command("uml")
def uml_cmd(
    scenarios: Annotated[str, typer.Option(help="сценарии через запятую")] = ",".join(analyst.DEV),
    repeat: Annotated[int, typer.Option(min=1, help="сколько раз прогнать каждый")] = 1,
    profile: Annotated[str, typer.Option(help="профиль llm/roles.yaml")] = "free",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Прогнать Analyst → Modeler на dev-брифах (T-207): сценарии использования и C4 через Kroki."""
    rows: list[uml.Row] = []
    for scenario in [s.strip() for s in scenarios.split(",") if s.strip()]:
        for index in range(1, repeat + 1):
            typer.echo(f"uml: {scenario} #{index}")
            rows.append(asyncio.run(uml.run_scenario(scenario, index, profile=profile)))
    stem = f"modeler-uml-{date.today().isoformat()}-{profile}{'-' + tag if tag else ''}"
    uml.write_csv(rows, out / f"{stem}.csv")
    summary = uml.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md")


@app.command("standards")
def standards_cmd(
    scenarios: Annotated[str, typer.Option(help="сценарии через запятую")] = ",".join(analyst.DEV),
    repeat: Annotated[int, typer.Option(min=1, help="сколько раз прогнать каждый")] = 1,
    profile: Annotated[str, typer.Option(help="профиль llm/roles.yaml")] = "free",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Прогнать Analyst → Modeler → Standards на dev-брифах (T-204): заполненность разделов SRS."""
    rows: list[standards.Row] = []
    for scenario in [s.strip() for s in scenarios.split(",") if s.strip()]:
        for index in range(1, repeat + 1):
            typer.echo(f"standards: {scenario} #{index}")
            rows.append(asyncio.run(standards.run_scenario(scenario, index, profile=profile)))
    stem = f"standards-{date.today().isoformat()}-{profile}{'-' + tag if tag else ''}"
    standards.write_csv(rows, out / f"{stem}.csv")
    summary = standards.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md")


@app.command("repair")
def repair_cmd(
    scenarios: Annotated[str, typer.Option(help="сценарии через запятую")] = ",".join(analyst.DEV),
    repeat: Annotated[int, typer.Option(min=1, help="сколько раз прогнать каждый")] = 1,
    profile: Annotated[str, typer.Option(help="профиль llm/roles.yaml")] = "free",
    reviewer: Annotated[
        str, typer.Option(help="llm или template (абляция «без Reviewer»)")
    ] = "llm",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Весь конвейер с циклом ремонта на dev-брифах (T-205): сходится или needs_human."""
    if reviewer not in ("llm", "template"):
        raise typer.BadParameter("reviewer: llm или template")
    rows: list[repair.Row] = []
    for scenario in [s.strip() for s in scenarios.split(",") if s.strip()]:
        for index in range(1, repeat + 1):
            typer.echo(f"repair: {scenario} #{index}")
            mode: Literal["llm", "template"] = "llm" if reviewer == "llm" else "template"
            rows.append(
                asyncio.run(repair.run_scenario(scenario, index, profile=profile, reviewer=mode))
            )
    stem = f"repair-{date.today().isoformat()}-{profile}-{reviewer}{'-' + tag if tag else ''}"
    repair.write_csv(rows, out / f"{stem}.csv")
    summary = repair.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md")


@app.command("scenarios")
def scenarios_cmd(
    seal: Annotated[
        bool, typer.Option(help="переписать печать test-сценариев (после проверки автором)")
    ] = False,
) -> None:
    """Проверить 15 сценариев: формат, размер, области, долю в брифе и печать test-сценариев.

    Тексты test-сценариев не печатаются: только id, размер и найденные проблемы."""
    bad = 0
    for scenario_id in scenario_files.scenario_ids():
        item = scenario_files.load_scenario(scenario_id, final=True)  # only checked, not printed
        found = scenario_files.problems(item)
        hidden = item.hidden.requirements
        share = sum(r.in_brief for r in hidden) / len(hidden)
        typer.echo(
            f"{scenario_id}: {item.info.size}, требований {len(hidden)}, в брифе {share:.0%}"
            + ("" if found else " — ок")
        )
        for problem in found:
            typer.echo(f"  {problem}")
        bad += bool(found)
    if seal:
        path = scenario_files.SCENARIOS / scenario_files.MANIFEST
        path.write_text(scenario_files.manifest(), encoding="utf-8", newline="\n")
        typer.echo(f"печать обновлена: {path}")
    broken = scenario_files.seal_broken()
    if broken:
        typer.echo("печать test-сценариев нарушена (файлы менялись после печати):")
        for line in broken:
            typer.echo(f"  {line.split('  ', 1)[-1]}")
    raise typer.Exit(1 if bad or broken else 0)


@app.command("interview")
def interview_cmd(
    scenarios: Annotated[str, typer.Option(help="сценарии через запятую")] = ",".join(analyst.DEV),
    characters: Annotated[
        str, typer.Option(help="характеры: cooperative, vague, contradictory")
    ] = ",".join(interview.CHARACTERS),
    repeat: Annotated[int, typer.Option(min=1, help="повторов на сценарий и характер")] = 1,
    repeat_from: Annotated[
        int, typer.Option(min=1, help="номер первого повтора: свой seed симулятора (T-609)")
    ] = 1,
    profile: Annotated[str, typer.Option(help="профиль моделей roles.yaml")] = "free",
    interviewer: Annotated[str, typer.Option(help="coverage (M2) или free (M1)")] = "coverage",
    max_turns: Annotated[int, typer.Option(min=1, help="вопросов не больше")] = 30,
    it_level: Annotated[
        str, typer.Option(help="понимание ИТ у заказчика (T-316): 0-3 или persona")
    ] = "3",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Интервью «интервьюер ↔ симулятор заказчика» на dev-сценариях (T-302): CSV, сводка и
    диалоги для ручной проверки; проекты прогонов — в evals/runs/<дата>/interview/."""
    if interviewer not in ("coverage", "free"):
        raise typer.BadParameter("interviewer: coverage или free")
    picked = [c.strip() for c in characters.split(",") if c.strip()]
    if unknown := [c for c in picked if c not in interview.CHARACTERS]:
        raise typer.BadParameter(f"нет характера: {', '.join(unknown)}")
    stem = f"interview-{date.today().isoformat()}-{profile}-{interviewer}{'-' + tag if tag else ''}"
    keep = REPORTS.parent / "runs" / date.today().isoformat() / "interview"
    rows: list[interview.Row] = []
    for scenario_id in [s.strip() for s in scenarios.split(",") if s.strip()]:
        for character in picked:
            for index in range(repeat_from, repeat_from + repeat):
                typer.echo(f"interview: {scenario_id} {character} #{index}")
                rows.append(
                    asyncio.run(
                        interview.run_interview(
                            scenario_id,
                            character,  # type: ignore[arg-type]
                            index,
                            profile=profile,
                            interviewer="coverage" if interviewer == "coverage" else "free",
                            max_turns=max_turns,
                            dialogs=out / "dialogs" / stem,
                            keep=keep,
                            it_level=_it_levels(it_level)[0],
                        )
                    )
                )
    interview.write_csv(rows, out / f"{stem}.csv")
    summary = interview.summary_markdown(rows)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md, dialogs/{stem}/")


def _metrics_out(
    results: list["harness.Result"], pairs: list[dict[str, object]], out: Path, stem: str
) -> None:
    from reqgraph_evals.metrics import harness

    harness.write_results(results, out / f"{stem}.csv")
    harness.write_pairs(pairs, out / "labels" / f"pairs-{stem}.csv")
    summary = harness.summary_markdown(results)
    (out / f"{stem}.md").write_text(summary, encoding="utf-8")
    typer.echo(summary)
    typer.echo(f"-> {out / stem}.csv, {stem}.md, labels/pairs-{stem}.csv")


@app.command("metrics")
def metrics_cmd(
    interviews: Annotated[
        Path,
        typer.Argument(help="CSV отчёта reqgraph-evals interview", exists=True, dir_okay=False),
    ],
    runs: Annotated[
        Path, typer.Option(help="папка проектов этих прогонов (runs/<дата>/interview)")
    ],
    profile: Annotated[str, typer.Option(help="профиль: судья и эмбеддинги")] = "free",
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
) -> None:
    """Посчитать метрики (recall, ambiguity, validity, soundness, trace) по сохранённым прогонам
    интервью: results-*.csv и пары для ручной проверки судьи (labels/pairs-*.csv)."""
    from reqgraph_evals.metrics import harness

    rows = harness.read_interview_rows(interviews)
    cases = [
        harness.RunInputs(
            r.scenario,
            cast("Character", r.character),
            r.method or ("M2" if r.interviewer == "coverage" else "M1"),  # type: ignore[arg-type]
            r.repeat,
        )
        for r in rows.values()
    ]
    results, pairs = asyncio.run(
        harness.evaluate(cases, harness.saved_task(rows, runs), profile=profile)
    )
    stem = f"results-{date.today().isoformat()}-{profile}{'-' + tag if tag else ''}"
    _metrics_out(results, pairs, out, stem)


def _it_levels(text: str) -> list[int | None]:
    """--it-level: 0-3 or «persona» (the persona's own levels, by area) — T-316."""
    levels: list[int | None] = []
    for part in (p.strip() for p in text.split(",") if p.strip()):
        if part == "persona":
            levels.append(None)
        elif part in {"0", "1", "2", "3"}:
            levels.append(int(part))
        else:
            typer.echo(f"--it-level: {part} — нужно 0, 1, 2, 3 или persona", err=True)
            raise typer.Exit(2)
    return levels or [3]


@app.command("matrix")
def matrix_cmd(
    scenarios: Annotated[
        str | None,
        typer.Option(help="сценарии через запятую (по умолчанию dev; с --final — только явно)"),
    ] = None,
    characters: Annotated[str, typer.Option(help="характеры через запятую")] = ",".join(
        interview.CHARACTERS
    ),
    methods: Annotated[
        str,
        typer.Option(
            help="M2 (с покрытием), M1 (без), B1 one-shot, B2 без проверок, B3 анкета, "
            "A1-A3 абляции M2 (T-405), HY гибрид: анкета, потом трекер (T-802)"
        ),
    ] = "M2",
    repeat: Annotated[int, typer.Option(min=1, help="повторов")] = 1,
    it_level: Annotated[
        str,
        typer.Option(
            help="понимание ИТ у заказчика (T-316): 0-3 через запятую, persona — уровни персоны; "
            "3 — как до T-316"
        ),
    ] = "3",
    profile: Annotated[
        str | None,
        typer.Option(
            help="профиль моделей roles.yaml — обязателен: без него матрица тихо ушла бы на "
            "другие модели (решение автора 24.12)"
        ),
    ] = None,
    max_turns: Annotated[int, typer.Option(min=1, help="вопросов не больше")] = 30,
    out: Annotated[Path, typer.Option(help="папка отчётов")] = REPORTS,
    tag: Annotated[str, typer.Option(help="суффикс имени файла")] = "",
    max_usd: Annotated[
        float, typer.Option(min=0, help="лимит $ на весь запуск: прогоны, симулятор и судья")
    ] = 1.0,
    allow_over_5: Annotated[
        bool, typer.Option("--allow-over-5", help="разрешить лимит больше $5 (потолок $20 в месяц)")
    ] = False,
    resume: Annotated[
        Path | None,
        typer.Option(
            help="продолжить остановленный запуск: его файл reports/results-*.progress.jsonl; "
            "готовые случаи не запускаются заново (те же сценарии, методы и параметры)",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    final: Annotated[
        bool,
        typer.Option(
            "--final",
            help="финальная матрица S6 на test (T-602): только если test-сценарии перечислены "
            "явно, печать цела и план анализа утверждён и закоммичен",
        ),
    ] = False,
    rub_per_usd: Annotated[
        str | None,
        typer.Option(
            "--rub-per-usd",
            help="курс рубля для счёта Polza.ai: cbr — курс ЦБ на сегодня с www.cbr.ru (по "
            "умолчанию с --final), roles — из roles.yaml (по умолчанию без --final), число — курс "
            "ЦБ вручную с --rate-date; roles.yaml не меняется, курс — в results.csv и .md",
        ),
    ] = None,
    rate_date: Annotated[
        str | None, typer.Option(help="день курса ГГГГ-ММ-ДД (для курса вручную или cbr на дату)")
    ] = None,
    root: Annotated[Path, typer.Option(hidden=True)] = scenario_files.SCENARIOS,
    plan: Annotated[Path | None, typer.Option(hidden=True)] = None,
) -> None:
    """Прогнать интервью с симулятором и сразу посчитать метрики (pydantic-evals): results-*.csv.
    Новые прогоны не начинаются, когда потрачен --max-usd: каждый пропущенный — строка с причиной.
    Test-сценарии — только с --final (финальная матрица S6, решение автора 27.12): отчёты в
    reports/final/, проекты в runs/final/, в .md — sha256 печати и плана анализа."""
    from reqgraph_evals import final as final_locks
    from reqgraph_evals.metrics import harness

    if profile is None:
        typer.echo("--profile: укажите профиль моделей (free, cheap, …) явно", err=True)
        raise typer.Exit(2)
    names = [s.strip() for s in (scenarios or "").split(",") if s.strip()]
    stamp = None
    if final:
        plan_path = plan or final_locks.PLAN
        found = final_locks.problems(names, root=root, plan=plan_path, profile=profile)
        if found:
            typer.echo("--final: финальная матрица не запускается:", err=True)
            for problem in found:
                typer.echo(f"  {problem}", err=True)
            raise typer.Exit(2)
        stamp = final_locks.stamp(root=root, plan=plan_path)
        typer.echo(stamp.line())
        if out == REPORTS:
            out = REPORTS / "final"
    else:
        names = names or list(analyst.DEV)
        if any(s.startswith("test") for s in names):
            typer.echo(
                "--scenarios: test-сценарии — только в финальной матрице (S6): флаг --final",
                err=True,
            )
            raise typer.Exit(2)
    if max_usd > MAX_USD and not allow_over_5:
        typer.echo(
            f"--max-usd {max_usd}: больше ${MAX_USD:g} за запуск — только с --allow-over-5 "
            "(потолок $20 в месяц, CLAUDE.md)",
            err=True,
        )
        raise typer.Exit(2)
    unknown = [m for m in methods.split(",") if m.strip() and m.strip() not in harness.METHODS]
    if unknown:
        typer.echo(f"--methods: нет методов {', '.join(unknown)}", err=True)
        raise typer.Exit(2)
    if "HY" in [m.strip() for m in methods.split(",")] and any(
        not s.startswith("dev-") for s in names
    ):
        typer.echo("HY (T-802) — только на dev-сценариях: test закрыты после S6", err=True)
        raise typer.Exit(2)

    levels = _it_levels(it_level)
    cases = [
        harness.RunInputs(s, c.strip(), m.strip(), r, lvl)  # type: ignore[arg-type]
        for s in names
        for c in characters.split(",")
        if c.strip()
        for lvl in levels
        for m in methods.split(",")
        if m.strip()
        for r in range(1, repeat + 1)
    ]
    suffix = "-final" if final else ""
    stem = f"results-{date.today().isoformat()}-{profile}{suffix}{'-' + tag if tag else ''}"
    if resume is not None:
        stem = resume.name.removesuffix(".progress.jsonl")
    progress = (resume.parent if resume is not None else out) / f"{stem}.progress.jsonl"
    rate = _launch_rate(rub_per_usd, rate_date, final=final, progress=progress, resume=resume)
    typer.echo(rate.line(max_usd))
    # B1 reads the M1 runs of the same launch; the final matrix keeps its projects apart
    runs = REPORTS.parent / "runs" / ("final" if final else "matrix") / stem
    task = harness.run_task(
        profile=profile,
        max_turns=max_turns,
        runs=runs,
        dialogs=out / "dialogs" / stem,
        root=root,
        final=final,
    )
    results, pairs = asyncio.run(
        harness.evaluate(
            cases,
            task,
            profile=profile,
            max_usd=max_usd,
            progress=progress,
            root=root,
            final=final,
        )
    )
    for result in results:
        result.rub_per_usd, result.rate_source = rate.rub_per_usd, rate.label()
    _metrics_out(results, pairs, out, stem)
    report = out / f"{stem}.md"
    tail = [rate.line(max_usd)] + ([stamp.line()] if stamp is not None else [])
    report.write_text(
        report.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + "\n\n".join(tail) + "\n",
        encoding="utf-8",
    )
    skipped = sum(r.error.startswith(harness.LIMIT_SPENT) for r in results)
    spent = sum(r.cost_usd for r in results)
    typer.echo(f"потрачено ${spent:.4f} из ${max_usd:g}; не начато из-за лимита: {skipped}")


def _launch_rate(
    choice: str | None, on: str | None, *, final: bool, progress: Path, resume: Path | None
) -> "cbr.Rate":
    """The launch's rouble rate (T-602): a launch that goes on with saved cases (--resume, or the
    same name on the same day) keeps the rate it started with."""
    from reqgraph.llm.config import load_roles

    from reqgraph_evals import cbr

    kept = cbr.sidecar(progress)
    if kept.is_file() and (resume is not None or progress.is_file()):
        rate = cbr.load(kept)
        if choice is not None or on is not None:
            typer.echo(f"курс продолжаемого запуска — из {kept.name}, --rub-per-usd не учитывается")
    else:
        try:
            day = date.fromisoformat(on) if on else None
            rate = cbr.launch_rate(
                choice, day=day, final=final, roles_rate=load_roles().rub_per_usd
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        cbr.save(rate, kept)
    cbr.apply(rate)
    return rate


@app.command("groups")
def groups_cmd(
    scenarios: Annotated[
        str, typer.Argument(help="сценарии через запятую; test — все test-сценарии")
    ] = "test",
    check: Annotated[
        bool,
        typer.Option(help="вторая разметка: выборка уже размеченных, метки скрыты, затем каппа"),
    ] = False,
    share: Annotated[float, typer.Option(min=0.01, max=1.0, help="доля для --check")] = 0.2,
    out: Annotated[Path, typer.Option(help="папка отчётов (для --check)")] = REPORTS,
    root: Annotated[Path, typer.Option(hidden=True)] = scenario_files.SCENARIOS,
) -> None:
    """Разметка скрытых требований: t — типовое, u — уникальное (T-308, правило — README
    сценариев); ответ сразу записывается в hidden.yaml, q — закончить, потом можно продолжить."""
    from reqgraph_evals import groups

    ids = (
        scenario_files.scenario_ids(split="test")
        if scenarios == "test"
        else [s.strip() for s in scenarios.split(",") if s.strip()]
    )
    if check:
        result = groups.check_groups(ids, input, out=out, share=share, root=root, echo=typer.echo)
        typer.echo(
            f"проверено {result['checked']}: совпадение {result['agreement']:.0%}, "
            f"каппа {result['kappa']} -> {groups.check_path(out)}"
        )
        return
    done = groups.label_groups(ids, input, root=root, echo=typer.echo)
    typer.echo(f"размечено: типовых {done['typical']}, уникальных {done['unique']}")
    left = sum(
        r.group is None
        for i in ids
        for r in scenario_files.load_scenario(i, root, final=True).hidden.requirements
    )
    if left:
        typer.echo(f"осталось без метки: {left} — продолжить той же командой")
    elif any(i.startswith("test") for i in ids):
        typer.echo("всё размечено: uv run reqgraph-evals scenarios --seal, затем коммит")


@app.command("label")
def label_cmd(
    pairs: Annotated[Path, typer.Argument(help="labels/pairs-*.csv", exists=True, dir_okay=False)],
    share: Annotated[
        float, typer.Option(min=0.01, max=1.0, help="доля эталонов для разметки")
    ] = 0.2,
    seed: Annotated[int, typer.Option(help="seed выборки")] = 42,
) -> None:
    """Ручная разметка случайных 20% эталонов со всеми кандидатами: f — полностью, p — частично,
    n — нет; q — закончить и сохранить."""
    from reqgraph_evals.metrics import label

    done = label.label(pairs, input, share=share, seed=seed, echo=typer.echo)
    typer.echo(f"размечено эталонов: {done} -> {label.human_path(pairs)}")


@app.command("agreement")
def agreement_cmd(
    pairs: Annotated[Path, typer.Argument(help="labels/pairs-*.csv", exists=True, dir_okay=False)],
) -> None:
    """Согласие судьи с ручной разметкой по эталонам: каппа Коэна «найдено полностью или нет»
    (порог 0.8), «найдено хоть как-то» и по трём уровням."""
    from reqgraph_evals.metrics import label

    try:
        result = label.compare(pairs)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    verdict = "да" if result["kappa"] >= 0.8 else "нет"
    text = (
        f"# Согласие судьи с ручной разметкой\n\nЭталонов: {result['references']}. "
        f"«Найдено полностью или нет» (это считает recall): каппа Коэна {result['kappa']}, доля "
        f"совпадений {result['agreement']}; полностью у судьи {result['judge_full']}, у человека "
        f"{result['human_full']}. «Найдено хоть как-то»: каппа {result['kappa_found']}. "
        f"Три уровня: каппа {result['kappa_3']}, доля совпадений {result['agreement_3']}; "
        f"частично у судьи {result['judge_partial']}, у человека {result['human_partial']}. "
        f"Порог T-304 (каппа «полностью» ≥ 0.8) выполнен: {verdict}.\n"
    )
    (pairs.parent / f"agreement-{pairs.stem.removeprefix('pairs-')}.md").write_text(
        text, encoding="utf-8"
    )
    typer.echo(text)


@app.command("rate")
def rate_cmd(
    on: Annotated[
        str | None, typer.Option("--date", help="дата курса ГГГГ-ММ-ДД; без неё — сегодняшний")
    ] = None,
    rate: Annotated[
        float | None,
        typer.Option(min=0.0001, help="курс вручную, если www.cbr.ru закрыт (нужна --date)"),
    ] = None,
    write: Annotated[bool, typer.Option(help="записать курс в roles.yaml (rub_per_usd)")] = False,
) -> None:
    """Курс доллара ЦБ РФ для rub_per_usd в roles.yaml: ставится перед матрицей, по нему
    рублёвый счёт Polza.ai переводится в доллары (--max-usd, cost_usd в results-*.csv)."""
    from reqgraph.llm.config import ROLES_YAML

    from reqgraph_evals import cbr

    day = date.fromisoformat(on) if on else None
    if rate is not None:
        if day is None:
            typer.echo("--rate: укажите и --date — день, на который ЦБ установил курс", err=True)
            raise typer.Exit(2)
        value = rate
    else:
        value, day = cbr.fetch_usd(day)
    typer.echo(f"курс ЦБ на {day.isoformat()}: {value:g} ₽ за $1")
    if write:
        old = cbr.write_rate(ROLES_YAML, value, day)
        typer.echo(f"{ROLES_YAML}: {old} -> rub_per_usd: {value:g}")


@app.command("grounded")
def grounded_cmd(
    name: Annotated[str, typer.Argument(help="имя отчёта results-… без .csv в evals/reports")],
    runs: Annotated[
        Path | None,
        typer.Option(
            help="папка проектов запуска (<метод>/<случай>); по умолчанию evals/runs/matrix/<имя>",
            file_okay=False,
        ),
    ] = None,
) -> None:
    """Обоснованность требований (T-611) по проектам уже прогнанной матрицы, без сети и LLM:
    доля требований (кроме допущений) с derived_from на реплику заказчика или бриф. Пишет
    grounded-<имя>.csv и .md рядом с отчётом."""
    from reqgraph_evals.metrics import grounded, harness

    results = REPORTS / f"{name}.csv"
    folder = runs or REPORTS.parent / "runs" / "matrix" / name
    if not results.is_file() or not folder.is_dir():
        typer.echo(f"нет файла или папки: {results if not results.is_file() else folder}", err=True)
        raise typer.Exit(2)
    rows, skipped = grounded.rescore(results, folder)
    stem = name.removeprefix("results-")
    grounded.write_csv(rows, REPORTS / f"grounded-{stem}.csv")
    text = grounded.markdown(name, rows, skipped, list(harness.METHODS))
    (REPORTS / f"grounded-{stem}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


@app.command("budget")
def budget_cmd(
    name: Annotated[str, typer.Argument(help="имя отчёта results-… без .csv в evals/reports")],
    exact: Annotated[
        bool,
        typer.Option(
            "--exact",
            help="точные recall_k* из results.csv (прогоны после T-612): разброс, парные "
            "разности при k=12 и 30, график SVG",
        ),
    ] = False,
) -> None:
    """recall после k вопросов (T-612) по уже прогнанной матрице, без новых интервью: оценка по
    сохранённым диалогам и парам судьи; пишет budget-<имя>.csv и .md рядом с отчётом. С --exact —
    по колонкам recall_k* самого results.csv, плюс budget-<имя>.svg."""
    from reqgraph_evals.metrics import budget

    if exact:
        _budget_exact(name)
        return
    try:
        rows = budget.estimate(name, reports=REPORTS)
    except FileNotFoundError as exc:
        typer.echo(f"нет файла: {exc.filename}", err=True)
        raise typer.Exit(2) from None
    stem = name.removeprefix("results-")
    budget.write(rows, REPORTS / f"budget-{stem}.csv")
    text = budget.markdown(rows)
    (REPORTS / f"budget-{stem}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


def _budget_exact(name: str) -> None:
    import csv

    from reqgraph_evals.metrics import budget

    try:
        rows = budget.exact(name, reports=REPORTS)
    except FileNotFoundError as exc:
        typer.echo(f"нет файла: {exc.filename}", err=True)
        raise typer.Exit(2) from None
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    shared: dict[str, dict[str, object]] = {}
    pairs = REPORTS / "labels" / f"pairs-{name}.csv"
    if pairs.exists():
        in_brief: dict[str, set[str]] = {}
        for scenario in {r["scenario"] for r in rows}:
            if scenario.startswith("test"):
                continue  # a test reference stays sealed: no shared-node table for it
            hidden = scenario_files.load_scenario(scenario).hidden.requirements
            ids = {h.id for h in hidden if h.in_brief}
            in_brief.update({r["run"]: ids for r in rows if r["scenario"] == scenario})
        with pairs.open(encoding="utf-8") as fh:
            found = list(csv.DictReader(fh))
        matched = {r["run"]: r["matched"] for r in rows if r["run"] in in_brief}
        shared = budget.shared_matches(found, in_brief=in_brief, matched=matched)
    stem = name.removeprefix("results-")
    budget.exact_csv(rows, REPORTS / f"budget-{stem}.csv", shared=shared)
    (REPORTS / f"budget-{stem}.svg").write_text(budget.exact_chart(rows), encoding="utf-8")
    text = budget.exact_markdown(
        name, rows, shared=shared, failed=budget.failed(name, reports=REPORTS)
    )
    (REPORTS / f"budget-{stem}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


blind_app = typer.Typer(
    no_args_is_help=True,
    help="Верен ли процесс разговору (T-613): слепой пакет для двух оценщиков и их согласие.",
)
app.add_typer(blind_app, name="blind")
VALIDITY = REPORTS.parent / "validity" / "models"


@blind_app.command("build")
def blind_build_cmd(
    runs: Annotated[
        Path,
        typer.Option(
            help="папка прогонов матрицы: <метод>/<случай>/", exists=True, file_okay=False
        ),
    ],
    per_method: Annotated[int, typer.Option(help="процессов от метода")] = 15,
) -> None:
    """Собрать package.md, package.html (страница для оценщика, без сети) и ratings-template.csv в
    evals/validity/models; ключ и число пустых процессов по методам — в .key.csv и .sample.json
    рядом (в .gitignore, не открывать до конца оценки)."""
    from reqgraph_evals import blind

    items = blind.build(runs, VALIDITY, VALIDITY / ".key.csv", per_method=per_method)
    typer.echo(f"процессов в пакете: {len(items)} → {VALIDITY / 'package.md'}, package.html")
    if len(items) < 2 * per_method:
        typer.echo(f"меньше {2 * per_method}: процессов с шагами не хватило", err=True)


@blind_app.command("check")
def blind_check_cmd(
    ratings: Annotated[Path, typer.Argument(help="ratings-<имя>.csv оценщика", exists=True)],
    template: Annotated[
        Path, typer.Option(help="шаблон пакета: коды процессов", exists=True, dir_okay=False)
    ] = VALIDITY / "ratings-template.csv",
) -> None:
    """Проверить свой файл перед сдачей: все коды пакета, оценки 0, 1, 2 или н/п. Пустая клетка
    считается н/п — команда перечисляет такие клетки. Чужой файл и ключ не открываются."""
    from reqgraph_evals import blind

    try:
        marks = blind.read_ratings(ratings, blind.template_codes(template))
    except blind.RatingsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    empty = blind.blanks(ratings)
    untouched = blind.unrated(marks)
    typer.echo(f"{ratings.name}: процессов {len(marks)}, формат верен.")
    if untouched:
        typer.echo(f"Не оценены совсем (все пункты пусты или н/п): {', '.join(untouched)}")
    if empty:
        typer.echo(f"Пустые клетки (считаются н/п): {len(empty)} — {', '.join(empty[:20])}")


def _agreement_text(r: dict[str, Any]) -> str:
    per = ", ".join(f"{c} {v}" for c, v in r["by_criterion"].items())
    dropped = ", ".join(r["dropped"]) or "нет"
    return (
        f"Процессов: {r['processes']}, пар оценок: {r['pairs']}. Каппа Коэна {r['kappa']} "
        f"(95% интервал {r['low']}–{r['high']}). По пунктам: {per}. Исключены пункты (каппа "
        f"ниже 0,2): {dropped}. Мера годится для H2 и H3 (нижняя граница ≥ 0,4): "
        f"{'да' if r['usable'] else 'нет'}.\n\nДополнительно, вне правила решения: линейно "
        f"взвешенная каппа {r['weighted_kappa']}; пар «н/п против оценки» (в каппу не входят) — "
        + ", ".join(f"{c} {v}" for c, v in r["applicability"].items())
        + ".\n"
    )


@blind_app.command("agree")
def blind_agree_cmd(
    first: Annotated[Path, typer.Argument(help="ratings первого оценщика", exists=True)],
    second: Annotated[Path, typer.Argument(help="ratings второго оценщика", exists=True)],
    template: Annotated[
        Path, typer.Option(help="шаблон пакета: коды процессов", exists=True, dir_okay=False)
    ] = VALIDITY / "ratings-template.csv",
    out: Annotated[Path, typer.Option(help="папка отчёта")] = REPORTS,
) -> None:
    """Каппа Коэна двух оценщиков с 95% интервалом бутстрепа и по пунктам; правило — в протоколе.
    Ключ не открывается: это шаг до раскрытия методов."""
    from reqgraph_evals import blind

    try:
        r = blind.agree(first, second, codes=blind.template_codes(template))
    except blind.RatingsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    text = "# Согласие оценщиков процессов (T-613)\n\n" + _agreement_text(r)
    (out / f"models-validity-{date.today().isoformat()}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


@blind_app.command("compare")
def blind_compare_cmd(
    first: Annotated[Path, typer.Argument(help="ratings первого оценщика", exists=True)],
    second: Annotated[Path, typer.Argument(help="ratings второго оценщика", exists=True)],
    key: Annotated[
        Path, typer.Option(help="ключ пакета «код → метод»", exists=True, dir_okay=False)
    ] = VALIDITY / ".key.csv",
    template: Annotated[
        Path, typer.Option(help="шаблон пакета: коды процессов", exists=True, dir_okay=False)
    ] = VALIDITY / "ratings-template.csv",
    out: Annotated[Path, typer.Option(help="папка отчёта")] = REPORTS,
) -> None:
    """После сдачи обеих оценок: согласие и разница средних M1 − B2 с 95% интервалом бутстрепа
    по прогонам (протокол, «Что считаем», п. 3; до 2 процессов из прогона зависимы), отдельно —
    по пункту «ничего не выдумано» для H3. Открывает ключ — до сдачи обеих оценок не запускать.
    Тест и поправка — по плану анализа T-614."""
    from reqgraph_evals import blind

    try:
        r = blind.agree(first, second, codes=blind.template_codes(template))
    except blind.RatingsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    methods_of = blind.read_key(key)

    def line(title: str, c: dict[str, Any]) -> str:
        return (
            f"{title}: M1 — {c['n']['M1']} процессов из {c['runs']['M1']} прогонов, среднее "
            f"{c['mean']['M1']}; B2 — {c['n']['B2']} из {c['runs']['B2']}, {c['mean']['B2']}. "
            f"Разница M1 − B2: {c['difference']} (95% интервал бутстрепа по прогонам "
            f"{c['low']}–{c['high']}).\n"
        )

    text = (
        "# Согласие оценщиков и сравнение методов по процессам (T-613)\n\n"
        + _agreement_text(r)
        + "\n"
        + line("Мера процесса (H2)", blind.compare(r["scores"], methods_of))
    )
    if "invented" in r["dropped"]:
        text += "Пункт «ничего не выдумано» (H3) исключён: каппа ниже 0,2.\n"
    elif r["criterion_scores"].get("invented"):
        invented = blind.compare(r["criterion_scores"]["invented"], methods_of)
        text += line("Пункт «ничего не выдумано» (H3)", invented)
    text += (
        "Мера годится — разница идёт в H2 и H3.\n"
        if r["usable"]
        else "Мера не годится — H2 и H3 только по проверкам, с ограничением в тексте.\n"
    )
    (out / f"models-validity-{date.today().isoformat()}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


judge_app = typer.Typer(
    no_args_is_help=True,
    help="Проверка судьи (T-608): слепой пакет для двух разметчиков, согласие и правило решения.",
)
app.add_typer(judge_app, name="judge-check")
JUDGE = REPORTS.parent / "validity" / "judge"
JUDGE_FULL = REPORTS.parent / "validity" / "judge-full"


@judge_app.command("build")
def judge_build_cmd(
    pairs: Annotated[
        Path, typer.Option(help="пары судьи сохранённой dev-матрицы", exists=True, dir_okay=False)
    ] = REPORTS / "labels" / "pairs-results-2026-11-05-cheap-dev-v1-cheap.csv",
    per_method: Annotated[int, typer.Option(min=1, help="эталонов от метода")] = 40,
) -> None:
    """Собрать package.md, package.json и labels-template.csv в evals/validity/judge; ключ — в
    .key.csv рядом (в .gitignore, не открывать до конца разметки). Без сети и без LLM."""
    from reqgraph_evals import judgecheck

    keys = judgecheck.build(pairs, JUDGE, JUDGE / ".key.csv", per_method=per_method)
    typer.echo(f"эталонов в пакете: {len(keys)} -> {JUDGE / 'package.md'}")


@judge_app.command("full-build")
def judge_full_build_cmd(
    pairs: Annotated[Path, typer.Option(help="пары судьи этих прогонов", exists=True)],
    runs: Annotated[
        Path,
        typer.Option(help="проекты прогонов: <метод>/<случай>/", exists=True, file_okay=False),
    ],
    per_method: Annotated[int, typer.Option(min=1, help="эталонов от метода")] = 8,
) -> None:
    """Пакет «совпадение во всём списке»: эталон и все требования итогового графа, в
    evals/validity/judge-full; ключ — в .key.csv рядом. Нужны сохранённые проекты прогонов."""
    from reqgraph.graph.store import FileStore

    from reqgraph_evals import judgecheck
    from reqgraph_evals.metrics.recall import found_requirements

    def hidden(scenario: str) -> list[tuple[str, str]]:
        sc = scenario_files.load_scenario(scenario)  # a test scenario raises: it stays sealed
        return [(h.id, h.statement) for h in sc.hidden.requirements]

    def found(project: Path) -> list[tuple[str, str]]:
        return [(f.id, f.text) for f in found_requirements(FileStore(project).load().graph)]

    keys = judgecheck.build_full(
        pairs,
        runs,
        JUDGE_FULL,
        JUDGE_FULL / ".key.csv",
        hidden=hidden,
        found=found,
        per_method=per_method,
    )
    typer.echo(f"эталонов в пакете: {len(keys)} -> {JUDGE_FULL / 'package.md'}")


@judge_app.command("label")
def judge_label_cmd(
    rater: Annotated[str, typer.Option(help="имя разметчика латиницей: файл labels-<имя>.csv")],
    package: Annotated[
        Path, typer.Argument(help="папка пакета", exists=True, file_okay=False)
    ] = JUDGE,
) -> None:
    """Разметка в терминале: f — полностью, p — частично, n — нет, затем комментарий (в полном
    списке — сначала номера совпавших требований); q — закончить, ответы сохраняются сразу."""
    from reqgraph_evals import judgecheck

    out = package / f"labels-{rater}.csv"
    done = judgecheck.label(package, out, input, echo=typer.echo)
    typer.echo(f"размечено: {done} -> {out}")


@judge_app.command("agree")
def judge_agree_cmd(
    first: Annotated[Path, typer.Argument(help="labels первого разметчика", exists=True)],
    second: Annotated[Path, typer.Argument(help="labels второго разметчика", exists=True)],
    consensus: Annotated[
        Path | None, typer.Option(help="общее решение после обсуждения (consensus.csv)")
    ] = None,
    full_labels: Annotated[
        Path | None, typer.Option(help="общее решение по полному списку (judge-full)")
    ] = None,
) -> None:
    """Без --consensus: согласие людей и consensus.csv для обсуждения расхождений. С ним: судья
    против людей, по методам и характерам, правило решения; отчёт в reports/judge-validity-*.md."""
    from reqgraph_evals import judgecheck

    key = first.parent / ".key.csv"
    try:
        result = judgecheck.agree(first, second, key, consensus)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if consensus is None:
        target = first.parent / "consensus.csv"
        if target.exists():
            typer.echo(f"{target} уже есть, не перезаписываю", err=True)
        else:
            judgecheck.consensus_template(
                judgecheck.read_labels(first), judgecheck.read_labels(second), target
            )
            typer.echo(f"расхождения для обсуждения -> {target}")
    found = None
    if full_labels is not None:
        found = judgecheck.outside(full_labels, full_labels.parent / ".key.csv")
    text = judgecheck.report(result, found)
    if consensus is not None:
        out = REPORTS / f"judge-validity-{date.today().isoformat()}.md"
        out.write_text(text, encoding="utf-8")
        (out.with_suffix(".json")).write_text(
            json.dumps({"agree": result, "outside": found}, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
    typer.echo(text)


@app.command("matrix-rescore")
def matrix_rescore_cmd(
    progress: Annotated[
        Path,
        typer.Argument(
            help="файл запуска reports/results-*.progress.jsonl", exists=True, dir_okay=False
        ),
    ],
    match: Annotated[
        str, typer.Option(help="часть текста ошибки подсчёта, например имя модели эмбеддингов")
    ],
    profile: Annotated[str | None, typer.Option(help="профиль: судья и эмбеддинги")] = None,
    final: Annotated[
        bool, typer.Option("--final", help="запуск финальной матрицы (те же замки, что у matrix)")
    ] = False,
) -> None:
    """Пересчитать метрики случаев, где интервью прошло, а подсчёт упал (решение автора 24.12):
    судья и эмбеддинги — заново по сохранённому проекту, без нового интервью. Строка случая
    дописывается в progress (rescored = true), results-*.csv, .md и пары пишутся заново из него."""
    from reqgraph_evals import final as final_locks
    from reqgraph_evals.metrics import harness

    if profile is None:
        typer.echo("--profile: укажите профиль моделей (free, cheap, …) явно", err=True)
        raise typer.Exit(2)
    stem = progress.name.removesuffix(".progress.jsonl")
    if final:
        test = sorted({r.scenario for r, _ in harness._read_progress(progress).values()})
        found = final_locks.problems(test, profile=profile)
        if found:
            typer.echo("--final: пересчёт не запускается:", err=True)
            for problem in found:
                typer.echo(f"  {problem}", err=True)
            raise typer.Exit(2)
    runs = REPORTS.parent / "runs" / ("final" if final else "matrix") / stem
    done = asyncio.run(harness.rescore(progress, runs, match=match, profile=profile, final=final))
    saved = harness._read_progress(progress)
    results = [r for r, _ in saved.values()]
    pairs = [p for _, case_pairs in saved.values() for p in case_pairs]
    _metrics_out(results, pairs, progress.parent, stem)
    left = sum(match in r.error for r in results)
    typer.echo(f"пересчитано: {len(done)}; с той же ошибкой осталось: {left}")


@app.command("archive")
def archive_cmd(
    name: Annotated[str, typer.Argument(help="имя запуска: results-… без .csv")],
    to: Annotated[
        Path, typer.Option(help="куда положить архив: папка вне контейнера (общая папка проекта)")
    ],
) -> None:
    """Сохранить проекты прогонов запуска (evals/runs/matrix/<имя>) архивом zip вне репозитория и
    дописать его sha256 в results-<имя>.md: процессы и графы нужны после разметки (T-608, T-613)."""
    from reqgraph_evals import archive

    source = REPORTS.parent / "runs" / "matrix" / name
    if not source.is_dir():
        typer.echo(f"нет проектов прогонов: {source}", err=True)
        raise typer.Exit(2)
    path, digest = archive.pack(source, to)
    report = REPORTS / f"{name}.md"
    if report.is_file():
        archive.note(report, path.name, digest)
    typer.echo(f"{path} sha256 {digest}")


stats_app = typer.Typer(
    no_args_is_help=True,
    help="Статистика сравнения методов (T-614): тест по сценариям, размер эффекта, Холм, мощность.",
)
app.add_typer(stats_app, name="stats")
ResultFiles = Annotated[
    list[Path], typer.Argument(help="results-*.csv одной матрицы", exists=True, dir_okay=False)
]


def _tests(items: list[str]) -> list[tuple[str, str, str, str]]:
    plan = []
    for item in items:
        parts = item.split(":")
        if len(parts) != 4 or not all(parts):
            typer.echo(f"--test {item}: нужно гипотеза:метрика:a:b, например H1:recall_k12:M2:B3")
            raise typer.Exit(2)
        plan.append((parts[0], parts[1], parts[2], parts[3]))
    return plan


@stats_app.command("compare")
def stats_compare_cmd(
    results: ResultFiles,
    test: Annotated[
        list[str], typer.Option(help="гипотеза:метрика:a:b, можно несколько; Холм — по всем")
    ],
    alternative: Annotated[
        str, typer.Option(help="two-sided, greater (a > b) или less — по плану анализа")
    ] = "two-sided",
    name: Annotated[str, typer.Option(help="имя отчёта: stats-<имя>.csv и .md")] = "",
    failed: Annotated[
        str,
        typer.Option(
            help="упавшие после начала интервью: zero — метрика 0 (основное правило плана), "
            "drop — без них (проверка устойчивости)"
        ),
    ] = "zero",
    with_fallback: Annotated[
        bool,
        typer.Option(help="--no-with-fallback — без прогонов с запасной моделью (ADR-017)"),
    ] = True,
) -> None:
    """Сравнить методы по сценариям: Wilcoxon по средним сценария, разница с интервалом, Холм.
    Какие прогоны входят — по плану анализа (evals/validity/analysis-plan.md, раздел 4)."""
    from reqgraph_evals.metrics import stats

    if alternative not in ("two-sided", "greater", "less"):
        typer.echo("--alternative: two-sided, greater или less", err=True)
        raise typer.Exit(2)
    if failed not in ("zero", "drop"):
        typer.echo("--failed: zero или drop", err=True)
        raise typer.Exit(2)
    chosen = stats.select(results, failed=failed, fallback=with_fallback)  # type: ignore[arg-type]
    try:
        out = stats.compare(chosen.rows, _tests(test), alternative=alternative)  # type: ignore[arg-type]
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    text = stats.markdown(out) + stats.selection_markdown(chosen, failed=failed)
    if name:
        stats.write(stats.as_rows(out), REPORTS / f"stats-{name}.csv")
        (REPORTS / f"stats-{name}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


@stats_app.command("correct")
def stats_correct_cmd(
    results: ResultFiles,
    test: Annotated[
        list[str],
        typer.Option(help="гипотеза:метрика:a:b, можно несколько, например H1a:recall_k12:M2:B3"),
    ],
    key: Annotated[
        Path,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="ключ проверки судьи T-608 (code, method, judge); лежит вне git",
        ),
    ],
    labels: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="разметка автора (code, level)")
    ] = Path("evals/validity/judge/labels-alexey.csv"),
    name: Annotated[str, typer.Option(help="имя отчёта: correction-<имя>.csv и .md")] = "",
    failed: Annotated[str, typer.Option(help="zero (план, раздел 4) или drop")] = "zero",
) -> None:
    """recall с поправкой Рогана — Гладена на ошибку судьи (протокол T-608, решение автора 27.12):
    сырая разница, с общими Se и Sp и с Se и Sp каждого метода, интервалы бутстрепа."""
    from reqgraph_evals.metrics import correction, stats

    if failed not in ("zero", "drop"):
        typer.echo("--failed: zero или drop", err=True)
        raise typer.Exit(2)
    chosen = stats.select(results, failed=failed)  # type: ignore[arg-type]
    items = correction.read_labels(labels, key)
    out = []
    try:
        for hypothesis, metric, a, b in _tests(test):
            out.append((hypothesis, correction.compare(chosen.rows, items, metric, a, b)))
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    text = correction.markdown(
        out, items, source=", ".join(p.name for p in results), labels=labels.as_posix()
    ) + stats.selection_markdown(chosen, failed=failed)
    if name:
        stats.write(
            [{"hypothesis": h, **stats.as_rows([c])[0]} for h, c in out],
            REPORTS / f"correction-{name}.csv",
        )
        (REPORTS / f"correction-{name}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


@stats_app.command("power")
def stats_power_cmd(
    results: ResultFiles,
    metric: Annotated[str, typer.Option(help="колонка results-*.csv")] = "recall",
    a: Annotated[str, typer.Option(help="метод a")] = "M2",
    b: Annotated[str, typer.Option(help="метод b")] = "B3",
    scenarios: Annotated[int, typer.Option(min=6, help="сценариев в матрице")] = 12,
    runs: Annotated[int, typer.Option(min=1, help="пар прогонов a и b на сценарий")] = 3,
    alpha: Annotated[float, typer.Option(help="уровень значимости одного теста")] = 0.05,
    alternative: Annotated[str, typer.Option(help="two-sided, greater или less")] = "two-sided",
    name: Annotated[str, typer.Option(help="имя отчёта: power-<имя>.md")] = "",
) -> None:
    """Мощность до матрицы: разброс по dev-прогонам и наименьшая обнаружимая разница при 80%."""
    from reqgraph_evals.metrics import stats

    if alternative not in ("two-sided", "greater", "less"):
        typer.echo("--alternative: two-sided, greater или less", err=True)
        raise typer.Exit(2)
    alt = cast("stats.Alternative", alternative)
    sp = stats.spread(stats.read_rows(results), metric, a, b)
    if sp.scenarios < 2:  # a budget summary or a wrong column: no difference to speak of
        typer.echo(
            f"нет сценариев, где у {a} и {b} есть {metric} (нужно хотя бы 2): "
            f"{sp.scenarios}; нужен results-*.csv матрицы",
            err=True,
        )
        raise typer.Exit(2)
    lines = [
        f"# Мощность: {metric}, {a} − {b} (T-614)",
        "",
        f"Источник: {', '.join(p.name for p in results)}. Сценариев с обоими методами: "
        f"{sp.scenarios}, пар прогонов (тот же сценарий, характер, уровень ИТ, повтор) на "
        f"сценарий в среднем {sp.cells_per_scenario:.1f}.",
        f"Разброс разницы методов в одной паре sigma = {sp.sigma:.3f}; разброс разницы "
        f"между сценариями сверх шума tau = {sp.tau:.3f} (наблюдаемое sd разницы "
        f"{sp.observed_gap_sd:.3f}; по {sp.scenarios} сценариям — грубая оценка).",
        "",
        f"Матрица: {scenarios} сценариев × {runs} пар прогонов, Wilcoxon по средним сценария, "
        f"alpha = {alpha}, {alternative}. Наименьшая разница с мощностью 80%:",
        "",
        "| tau | наименьшая разница |",  # «осторожно»: 2 × tau или sd разницы, что больше
        "|---|---|",
    ]
    wide = max(2 * sp.tau, sp.observed_gap_sd)  # with 3 dev scenarios tau can come out as 0
    for label, tau in (("0", 0.0), ("оценка", sp.tau), ("осторожно", wide)):
        mde = stats.min_detectable(
            sigma=sp.sigma,
            tau=tau,
            scenarios=scenarios,
            runs=runs,
            alpha=alpha,
            alternative=alt,
        )
        lines.append(
            f"| {label} ({tau:.3f}) | {'не достигается до 0.5' if mde is None else f'{mde:.2f}'} |"
        )
    text = "\n".join(lines) + "\n"
    if name:
        (REPORTS / f"power-{name}.md").write_text(text, encoding="utf-8")
    typer.echo(text)


@stats_app.command("report")
def stats_report_cmd(
    results: ResultFiles,
    name: Annotated[str, typer.Option(help="имя отчёта: s6-<имя>.json, .md и два .svg")],
    judge: Annotated[
        Path | None,
        typer.Option(
            exists=True, dir_okay=False, help="отчёт проверки судьи T-608 (judge-validity-*.json)"
        ),
    ] = None,
    correction: Annotated[
        Path | None,
        typer.Option(
            exists=True, dir_okay=False, help="correction-*.csv из `stats correct` (раздел 4б)"
        ),
    ] = None,
    grounded: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="grounded-*.csv из `grounded` для прогонов, посчитанных до T-611",
        ),
    ] = None,
    budget: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="budget-*.csv из `budget … --exact`: засчёт узла нескольким эталонам (4а)",
        ),
    ] = None,
    retracts: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="sim-retract-*.csv из `stats retracts`: отрицания симулятора по методам",
        ),
    ] = None,
    pilot: Annotated[
        list[Path] | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="пилот T-306: results с человеком, затем с симулятором (дважды)",
        ),
    ] = None,
    expert: Annotated[
        Path | None,
        typer.Option(exists=True, dir_okay=False, help="форма специалиста T-607 (expert-*.csv)"),
    ] = None,
    web: Annotated[
        Path | None,
        typer.Option(
            dir_okay=False,
            help="копия JSON для страницы /eval, например apps/web/src/data/eval.json",
        ),
    ] = None,
) -> None:
    """Отчёт S6 (T-605): сравнения H1–H3 с Холмом по плану анализа, проверки устойчивости,
    таблица методов, recall после k, уровни ИТ, абляции и графики; dev-матрица помечается dev."""
    import csv
    import json

    from reqgraph_evals.metrics import report

    extra = None
    if correction:
        with correction.open(encoding="utf-8") as fh:
            extra = list(csv.DictReader(fh))
    sources = None
    if grounded:
        with grounded.open(encoding="utf-8") as fh:
            sources = list(csv.DictReader(fh))
    from reqgraph_evals.metrics import context

    if pilot and len(pilot) != 2:
        typer.echo("--pilot: два файла — с человеком, затем с симулятором", err=True)
        raise typer.Exit(2)
    named = (
        ("judge", judge),
        ("correction", correction),
        ("grounded", grounded),
        ("budget", budget),
        ("retracts", retracts),
        ("expert", expert),
    )
    inputs: dict[str, str | list[str]] = {k: v.as_posix() for k, v in named if v}
    if pilot:
        inputs["pilot"] = [p.as_posix() for p in pilot]
    data = report.build(
        results,
        judge=json.loads(judge.read_text(encoding="utf-8")) if judge else None,
        correction=extra,
        inputs=inputs,
        grounded=sources,
        context={
            "shared": context.shared_summary(budget) if budget else None,
            "retracts": context.retract_summary(retracts) if retracts else None,
            "pilot": context.pilot(*pilot) if pilot else None,
            "expert": context.expert_summary(expert) if expert else None,
        },
    )
    report.write(data, name=name, out=REPORTS, web=web)
    typer.echo(report.markdown(data, name=name))


@stats_app.command("retracts")
def stats_retracts_cmd(
    runs: Annotated[
        Path,
        typer.Argument(
            exists=True, file_okay=False, help="папка проектов запуска: <метод>/<случай>/"
        ),
    ],
    name: Annotated[str, typer.Option(help="имя файла: sim-retract-<имя>.csv")],
) -> None:
    """Реплики симулятора, отрицающие сказанное раньше, по сохранённым диалогам (T-605, T-607):
    тот же список выражений, что у приложения В SRS; без LLM."""
    from reqgraph_evals.metrics import context

    rows = context.retracts(runs)
    if not rows:
        typer.echo(f"{runs}: нет файлов <метод>/<случай>/interview/transcript.jsonl", err=True)
        raise typer.Exit(2)
    path = REPORTS / f"sim-retract-{name}.csv"
    context.write_retracts(rows, path)
    back = sum(int(r["retract_turns"]) > 0 for r in rows)
    typer.echo(f"{path}: прогонов {len(rows)}, с отрицанием своих слов {back}")


pure_app = typer.Typer(
    no_args_is_help=True,
    help="Свой подсчёт на наборе PURE (T-308): доля типовых требований в настоящих документах.",
)
app.add_typer(pure_app, name="pure")
PureFolder = Annotated[
    Path, typer.Argument(help="папка с документами PURE", exists=True, file_okay=False)
]
PureLabels = Annotated[Path, typer.Argument(help="CSV меток", exists=True, dir_okay=False)]


@pure_app.command("sample")
def pure_sample_cmd(
    folder: PureFolder,
    docs: Annotated[str, typer.Option(help="документы через запятую, имя без расширения")],
    out: Annotated[Path, typer.Option(help="CSV для разметки")],
    n: Annotated[int, typer.Option(min=1, help="требований из документа")] = 15,
    seed: Annotated[int, typer.Option(help="seed выборки")] = 42,
) -> None:
    """Случайные требования каждого документа в CSV без их текста."""
    from reqgraph_evals import pure

    names = [d.strip() for d in docs.split(",") if d.strip()]
    found = pure.texts(folder, names)
    for name, reqs in found.items():
        typer.echo(f"{name}: найдено требований {len(reqs)}")
    rows = pure.write_sample(found, n=n, seed=seed, out=out)
    typer.echo(f"в выборке {len(rows)} -> {out}")


@pure_app.command("show")
def pure_show_cmd(labels: PureLabels, folder: PureFolder) -> None:
    """Тексты требований выборки — только в терминал, для разметки."""
    from reqgraph_evals import pure

    rows = pure.read_labels(labels)
    found = pure.texts(folder, sorted({r["doc"] for r in rows}))
    for r in rows:
        text = found[r["doc"]][int(r["pos"]) - 1].text
        typer.echo(f"{r['doc']} #{r['pos']} [{r['section']}] {text}")


@pure_app.command("report")
def pure_report_cmd(
    labels: PureLabels,
    out: Annotated[Path | None, typer.Option(help="отчёт Markdown")] = None,
) -> None:
    """Доля типовых: всего с интервалом Уилсона, по документам и по видам требований."""
    from reqgraph_evals import pure

    text = pure.report_markdown(pure.report(labels))
    if out is not None:
        out.write_text(text, encoding="utf-8")
    typer.echo(text)


@pure_app.command("check")
def pure_check_cmd(
    labels: PureLabels,
    folder: PureFolder,
    share: Annotated[float, typer.Option(min=0.01, max=1.0, help="доля для второй разметки")] = 0.2,
) -> None:
    """Вторая разметка части меток (первые скрыты), затем совпадение и каппа Коэна."""
    from reqgraph_evals import pure

    rows = pure.read_labels(labels)
    found = pure.texts(folder, sorted({r["doc"] for r in rows}))

    def text_of(key: tuple[str, int]) -> str:
        return found[key[0]][key[1] - 1].text

    result = pure.check(labels, text_of, input, share=share, echo=typer.echo)
    typer.echo(
        f"проверено {result['checked']}: совпадение {result['agreement']:.0%}, "
        f"каппа {result['kappa']} -> {pure.check_path(labels)}"
    )


human_app = typer.Typer(
    no_args_is_help=True,
    help="Пилот «человек вместо симулятора» (T-306): один ход за вызов, ответ — в JSON.",
)
app.add_typer(human_app, name="human")


def _human_state(session: "human_session.Session") -> None:
    pending = session.pending
    typer.echo(
        json.dumps(
            {
                "session": str(session.folder),
                "status": session.status,
                "turn": pending.turn if pending else None,
                "question": pending.question if pending else None,
                "area": pending.area if pending else None,
                "csv": str(session.csv) if session.status == "done" else None,
                "dialog": str(session.dialog) if session.status == "done" else None,
            },
            ensure_ascii=False,
        )
    )


@human_app.command("card")
def human_card_cmd(scenario: Annotated[str, typer.Argument(help="dev-сценарий")]) -> None:
    """Карточка для человека: персона, бриф, правила ответа, скрытые требования по областям."""
    from reqgraph_evals import human as human_session

    typer.echo(json.dumps(human_session.card(scenario), ensure_ascii=False, indent=2))


@human_app.command("start")
def human_start_cmd(
    scenario: Annotated[str, typer.Argument(help="dev-сценарий")],
    max_turns: Annotated[int, typer.Option(min=1, help="вопросов не больше")] = 30,
    profile: Annotated[str, typer.Option(help="профиль моделей roles.yaml")] = "free",
) -> None:
    """Новая сессия: проект из брифа сценария и первый вопрос интервьюера."""
    from reqgraph_evals import human as human_session

    if scenario.strip().startswith("test"):
        typer.echo("test-сценарии — только в финальной матрице (S6)", err=True)
        raise typer.Exit(2)
    _human_state(asyncio.run(human_session.start(scenario, max_turns=max_turns, profile=profile)))


@human_app.command("answer")
def human_answer_cmd(
    session: Annotated[Path, typer.Argument(help="папка сессии", exists=True, file_okay=False)],
    text_file: Annotated[
        Path, typer.Option(help="ответ человека, UTF-8, как написан", exists=True, dir_okay=False)
    ],
    told: Annotated[str, typer.Option(help="отметки: H-013,H-014 (необязательно)")] = "",
) -> None:
    """Ответ на текущий вопрос; печатает следующий вопрос или итог интервью."""
    from reqgraph_evals import human as human_session

    text = text_file.read_text(encoding="utf-8")
    try:
        state = asyncio.run(human_session.answer(session, text, told.split(",")))
    except (human_session.UnknownMark, ValueError, RuntimeError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    _human_state(state)


@human_app.command("finish")
def human_finish_cmd(
    session: Annotated[Path, typer.Argument(help="папка сессии", exists=True, file_okay=False)],
) -> None:
    """Закончить интервью: агенты, проверки, строка CSV и диалог, как у симулятора."""
    from reqgraph_evals import human as human_session

    _human_state(asyncio.run(human_session.finish(session)))


@human_app.command("status")
def human_status_cmd(
    session: Annotated[Path, typer.Argument(help="папка сессии", exists=True, file_okay=False)],
) -> None:
    """Текущий вопрос сессии (после паузы или перезапуска)."""
    from reqgraph_evals import human as human_session

    _human_state(human_session.load(session))


@human_app.command("page")
def human_page_cmd(
    session: Annotated[Path, typer.Argument(help="папка сессии", exists=True, file_okay=False)],
    out: Annotated[Path, typer.Option(help="папка для JSON-документов страницы")],
    turn_file: Annotated[
        Path | None,
        typer.Option(help="документ хода со страницы: ответ, отметки или конец интервью"),
    ] = None,
) -> None:
    """Мост к странице пилота: применить ход со страницы (если дан) и записать документы для неё
    в out/<коллекция>/<id>.json — их сессия кладёт в данные артефакта без правок."""
    from reqgraph_evals import human as human_session

    state = human_session.load(session)
    if turn_file is not None:
        doc = json.loads(turn_file.read_text(encoding="utf-8"))
        doc = doc.get("data", doc)  # a document saved by ArtifactData keeps its body in data
        try:
            state = asyncio.run(human_session.from_page(session, doc))
        except (human_session.UnknownMark, ValueError, RuntimeError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from None
    for path, body in human_session.page_docs(state).items():
        target = out / f"{path}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    _human_state(state)


simvalid_app = typer.Typer(
    no_args_is_help=True,
    help="Похож ли симулятор на человека (T-609): сравнение сессий с людьми и симулятора.",
)
app.add_typer(simvalid_app, name="simvalid")
SIMVALID = REPORTS.parent / "validity" / "simulator"


@simvalid_app.command("report")
def simvalid_report_cmd(
    sessions: Annotated[
        Path, typer.Argument(help="sessions.csv: сессии и пути к их прогонам", exists=True)
    ] = SIMVALID / "sessions.csv",
    tag: Annotated[str, typer.Option(help="суффикс имени отчёта")] = "",
) -> None:
    """recall и признаки ответов людей и трёх характеров, самый близкий характер и итог правила
    решения: evals/reports/simulator-validity-<дата>.md и .json."""
    from reqgraph_evals import simvalid

    try:
        text, result = simvalid.run(sessions)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    stem = f"simulator-validity-{date.today().isoformat()}{'-' + tag if tag else ''}"
    (REPORTS / f"{stem}.md").write_text(text, encoding="utf-8")
    (REPORTS / f"{stem}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    typer.echo(text)
    typer.echo(f"-> {REPORTS / stem}.md, .json")


@simvalid_app.command("replay")
def simvalid_replay_cmd(
    turns: Annotated[Path, typer.Argument(help="ходы человека: .human/human.jsonl", exists=True)],
    scenario: Annotated[str, typer.Option(help="dev-сценарий сессии")],
    out: Annotated[Path, typer.Option(help="папка для <сценарий>-<характер>-replay.jsonl")],
    profile: Annotated[str, typer.Option(help="профиль моделей roles.yaml")] = "free",
    it_level: Annotated[str, typer.Option(help="понимание ИТ: 0-3 или persona")] = "3",
) -> None:
    """Симулятор отвечает на те же вопросы, что получил человек, всеми тремя характерами
    (парное сравнение ответов; нужна сеть)."""
    from reqgraph_evals import simvalid

    if scenario.strip().startswith("test"):
        typer.echo("test-сценарии — только в финальной матрице (S6)", err=True)
        raise typer.Exit(2)
    paths = asyncio.run(
        simvalid.replay(
            simvalid.read_turns(turns),
            scenario,
            out,
            profile=profile,
            it_level=_it_levels(it_level)[0],
        )
    )
    scen = scenario_files.load_scenario(scenario)
    known = simvalid.card_numbers(scen)
    result = simvalid.paired(
        simvalid.read_turns(turns), {c: simvalid.read_turns(p) for c, p in paths.items()}, known
    )
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@simvalid_app.command("sheet")
def simvalid_sheet_cmd(
    sessions: Annotated[Path, typer.Argument(help="sessions.csv", exists=True)] = SIMVALID
    / "sessions.csv",
) -> None:
    """Слепой лист для ручной отметки «факт не из карточки»: ответы людей и симулятора вперемешку
    (extra-sheet.csv); кто ответил — в .key-extra.csv (в .gitignore, не открывать до конца)."""
    from reqgraph_evals import simvalid

    rows = simvalid.read_sessions(sessions)
    items = simvalid.sheet(
        rows, sessions.parent, SIMVALID / "extra-sheet.csv", SIMVALID / ".key-extra.csv"
    )
    typer.echo(f"ответов в листе: {len(items)} -> {SIMVALID / 'extra-sheet.csv'}")


@simvalid_app.command("extra")
def simvalid_extra_cmd(
    marks: Annotated[Path, typer.Argument(help="лист с отметками extra", exists=True)],
    key: Annotated[Path, typer.Option(help="ключ листа", exists=True)] = SIMVALID
    / ".key-extra.csv",
) -> None:
    """Доля ответов с фактом не из карточки — у людей и у каждого характера, по ручным отметкам."""
    from reqgraph_evals import simvalid

    typer.echo(json.dumps(simvalid.extra_facts(marks, key), ensure_ascii=False, indent=2))


page_app = typer.Typer(
    no_args_is_help=True,
    help="Страницы ручной разметки вместо терминала: одна карточка за раз, ответы сохраняются "
    "сами, файл — тот же CSV, что читают команды подсчёта.",
)
app.add_typer(page_app, name="page")


def _write_page(out: Path, text: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    typer.echo(f"страница -> {out}")


@page_app.command("judge")
def page_judge_cmd(
    package: Annotated[
        Path, typer.Argument(help="папка пакета judge-check: judge или judge-full", file_okay=False)
    ],
    out: Annotated[
        Path | None, typer.Option(help="файл страницы; по умолчанию page.html в пакете")
    ] = None,
) -> None:
    """T-608: пакет судьи как страница; файл ответов — labels-<имя>.csv для judge-check agree."""
    from reqgraph_evals import labelpage

    _write_page(out or package / "page.html", labelpage.judge_page(package))


@page_app.command("extra")
def page_extra_cmd(
    sheet: Annotated[Path, typer.Argument(help="extra-sheet.csv", exists=True)] = SIMVALID
    / "extra-sheet.csv",
    out: Annotated[Path, typer.Option(help="файл страницы")] = SIMVALID / "extra-page.html",
) -> None:
    """T-609: слепой лист лишних фактов как страница; файл — extra-<имя>.csv для simvalid extra."""
    from reqgraph_evals import labelpage

    _write_page(out, labelpage.extra_page(sheet))


@page_app.command("groups")
def page_groups_cmd(
    out: Annotated[Path, typer.Option(help="файл страницы (не в репозиторий для test)")],
    scenarios: Annotated[
        str, typer.Argument(help="сценарии через запятую; test — все test-сценарии")
    ] = "test",
    root: Annotated[Path, typer.Option(hidden=True)] = scenario_files.SCENARIOS,
) -> None:
    """T-308: «типовое / уникальное» для требований без метки. Для test страницу собирает только
    задача labelling-pages в GitHub Actions: тексты видит один автор."""
    from reqgraph_evals import labelpage

    ids = (
        scenario_files.scenario_ids(split="test")
        if scenarios == "test"
        else [s.strip() for s in scenarios.split(",") if s.strip()]
    )
    _write_page(out, labelpage.groups_page(ids, root=root))


@page_app.command("groups-apply")
def page_groups_apply_cmd(
    answers: Annotated[Path, typer.Argument(help="groups-<имя>.csv со страницы", exists=True)],
    root: Annotated[Path, typer.Option(hidden=True)] = scenario_files.SCENARIOS,
) -> None:
    """Записать ответы страницы в hidden.yaml; печатает только числа, тексты не показывает."""
    from reqgraph_evals import labelpage

    done = labelpage.apply_groups(answers, root=root)
    typer.echo(f"записано: типовых {done['typical']}, уникальных {done['unique']}")


expert_app = typer.Typer(
    no_args_is_help=True,
    help="Экспертная верификация на одном примере (T-607): пакет и форма для специалиста по "
    "требованиям, сводка его ответов.",
)
app.add_typer(expert_app, name="expert")
EXPERT = REPORTS.parent / "validity" / "expert"


@expert_app.command("build")
def expert_build_cmd(
    project: Annotated[
        Path,
        typer.Argument(help="сохранённый проект прогона: <метод>/<случай>/", file_okay=False),
    ],
    case: Annotated[
        str, typer.Option(help="имя случая для ключа страницы")
    ] = "M2-dev-01-cooperative-r1",
    out: Annotated[Path, typer.Option(help="папка пакета")] = EXPERT,
    offline: Annotated[bool, typer.Option(help="схемы только из кэша Kroki")] = False,
) -> None:
    """Собрать page.html (документы, бриф и интервью, форма; работает без сети и по публичной
    ссылке), README.txt и package.zip для специалиста. Модели не вызываются."""
    from reqgraph_evals import expert

    if not (project / "reqgraph.yaml").is_file():
        typer.echo(f"нет проекта: {project}/reqgraph.yaml", err=True)
        raise typer.Exit(2)
    for path in expert.build(project, out, case=case, offline=offline):
        typer.echo(f"записано: {path}")


@expert_app.command("summary")
def expert_summary_cmd(
    form: Annotated[Path, typer.Argument(help="expert-<псевдоним>.csv со страницы", exists=True)],
) -> None:
    """Сводка формы: оценки по 4 пунктам, замечания по важности, итог (Markdown)."""
    from reqgraph_evals import expert

    try:
        rows = expert.read_form(form)
    except expert.FormError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(expert.summary(rows), nl=False)
