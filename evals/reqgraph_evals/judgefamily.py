"""T-610: a judge of another family than the simulator — the measure and the rule.

The rule is written before the measure in evals/validity/judge-family-protocol.md. Every model
judges the same inputs: the author's 200 references of T-608 with the 3 candidates the judge saw
on 05.11 (in its order, by similarity), and the 40 references of the full list with the 10
candidates of S6 (PR 211), against the labels Claude and ChatGPT agree on. A failed call counts
as «none», as in recall. Run: uv run python -m reqgraph_evals.judgefamily --help
"""

import argparse
import asyncio
import csv
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from reqgraph.llm import router
from reqgraph.llm.router import CallStats, structured

from reqgraph_evals.judgecheck import METHODS, kappa_interval
from reqgraph_evals.judgeprobe import Judge
from reqgraph_evals.metrics.agreement import cohen_kappa
from reqgraph_evals.metrics.label import read_pairs, references
from reqgraph_evals.metrics.recall import Verdict, judge_prompt
from reqgraph_evals.simprobe import REASONING, set_reasoning

ROOT = Path(__file__).resolve().parents[1]
PAIRS_T608 = ROOT / "reports" / "labels" / "pairs-results-2026-11-05-cheap-dev-v1-cheap.csv"
KEY_T608 = ROOT / "validity" / "judge" / ".key.csv"
LABELS_T608 = ROOT / "validity" / "judge" / "labels-alexey.csv"
KEY_FULL = ROOT / "validity" / "judge-full" / ".key.csv"
LABELS_FULL = (
    ROOT / "validity" / "judge-full" / "labels-claude.csv",
    ROOT / "validity" / "judge-full" / "labels-full-chatgpt.csv",
)

# the rule (judge-family-protocol.md), fixed before the measure
KAPPA_LOW = 0.6  # the lower bound of the 95% interval with the author
KAPPA_POINT = 0.742 - 0.1  # the author-ChatGPT kappa minus 0.1 (T-608)
METHOD_KAPPA = 0.6
ERROR_SHARE = 0.05
S6_CALLS = 288 * 47  # T-602: 288 runs, about 47 references a run on dev
S6_CAP_RUB = 780.0  # the judge's share of the T-602 ceiling of 3500 RUB
FULL_KAPPA = 0.90 - 0.1  # Qwen with 10 candidates on the full list (PR 211) minus 0.1
CHEAPER_TIE = 0.10  # costs closer than this: the larger lower bound wins


def _csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _refs(
    pairs: Path, key: Path, human: Mapping[str, str], codes: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    """The keyed references with the judge's candidates in its order and the people's level."""
    by_ref = {(r["run"], r["hidden_id"]): r for r in references(read_pairs(pairs))}
    out = []
    for k in _csv(key):
        if k["code"] not in human or (codes is not None and k["code"] not in codes):
            continue
        ref = by_ref[(k["run"], k["hidden_id"])]
        out.append(
            {
                "code": k["code"],
                "method": k["method"],
                "run": k["run"],
                "hidden_id": k["hidden_id"],
                "hidden": ref["hidden"],
                "candidates": ref["candidates"],
                "human": human[k["code"]],
            }
        )
    return out


def levels(path: Path) -> dict[str, str]:
    return {r["code"]: r["level"] for r in _csv(path) if r.get("level")}


def t608(
    pairs: Path = PAIRS_T608, key: Path = KEY_T608, labels: Path = LABELS_T608
) -> list[dict[str, Any]]:
    """The author's 200 references with the 3 candidates of 05.11."""
    return _refs(pairs, key, levels(labels))


def full(
    pairs: Path, key: Path = KEY_FULL, labels: Sequence[Path] = LABELS_FULL
) -> list[dict[str, Any]]:
    """The 40 references of the full list with the candidates of `pairs` (10 in S6), labelled
    «full» or «none» where Claude and ChatGPT agree on «fully or not»."""
    a, b = (levels(p) for p in labels)
    agreed = {
        c: ("full" if a[c] == "full" else "none")
        for c in a
        if c in b and (a[c] == "full") == (b[c] == "full")
    }
    return _refs(pairs, key, agreed)


async def judge_all(
    refs: Sequence[dict[str, Any]],
    judge: Judge,
    *,
    rub_per_usd: float,
    max_rub: float | None = None,
) -> list[dict[str, Any]]:
    """Every reference judged once; stops before the next call once `max_rub` is spent."""
    rows: list[dict[str, Any]] = []
    spent = 0.0
    for ref in refs:
        if max_rub is not None and spent >= max_rub:
            break
        row: dict[str, Any] = {k: ref[k] for k in ("code", "method", "run", "hidden_id", "human")}
        try:
            verdict, stats = await judge(ref["hidden"], [c["text"] for c in ref["candidates"]])
        except Exception as exc:  # a failed call is a result too
            rows.append(row | {"judge": "none", "error": str(exc)[:200]})
            continue
        row["judge"] = verdict.level or "none"
        if stats is not None:
            row |= _stats(stats, rub_per_usd)
            spent += row["cost_rub"]
        rows.append(row)
    return rows


def _stats(stats: CallStats, rub_per_usd: float) -> dict[str, Any]:
    return {
        "input_tokens": stats.input_tokens,
        "output_tokens": stats.output_tokens,
        "cost_rub": round(stats.cost_usd * rub_per_usd, 6),
        "served_model": stats.served_model,
        "fallback": stats.fallback,
    }


def summary(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Agreement with the people (failed calls as «none»), per method, cost by the bill."""
    codes = [r["code"] for r in rows]
    judge = {r["code"]: r["judge"] for r in rows}
    human = {r["code"]: r["human"] for r in rows}
    tp = sum(judge[c] == "full" and human[c] == "full" for c in codes)
    pos = sum(human[c] == "full" for c in codes)
    tn = sum(judge[c] != "full" and human[c] != "full" for c in codes)
    paid = [r for r in rows if "cost_rub" in r]
    cost = sum(r["cost_rub"] for r in paid)
    return {
        "n": len(rows),
        "errors": sum("error" in r for r in rows),
        "fallback_calls": sum(bool(r.get("fallback")) for r in rows),
        "binary": kappa_interval(judge, human, codes, binary=True),
        "kappa_3": round(cohen_kappa([judge[c] for c in codes], [human[c] for c in codes]), 4)
        if codes
        else 0.0,
        "methods": {
            m: round(
                cohen_kappa([judge[c] == "full" for c in of], [human[c] == "full" for c in of]), 4
            )
            for m in METHODS
            if (of := [r["code"] for r in rows if r["method"] == m])
        },
        "sensitivity": round(tp / pos, 4) if pos else 0.0,
        "specificity": round(tn / (len(codes) - pos), 4) if len(codes) > pos else 0.0,
        "input_tokens": sum(r["input_tokens"] for r in paid),
        "output_tokens": sum(r["output_tokens"] for r in paid),
        "cost_rub": round(cost, 4),
        "rub_per_call": round(cost / len(paid), 6) if paid else 0.0,
        "output_per_call": round(sum(r["output_tokens"] for r in paid) / len(paid), 1)
        if paid
        else 0.0,
    }


def decide(results: Mapping[str, Mapping[str, Any]], current: str) -> dict[str, Any]:
    """The rule of judge-family-protocol.md over {model: {"t608": summary, "full": summary}}.
    `current` (Qwen) is measured for comparison: its verdict is the one T-608 already accepted."""
    checks: dict[str, dict[str, Any]] = {}
    for model, r in results.items():
        a, f = r["t608"], r.get("full")
        s6 = round((f or a)["rub_per_call"] * S6_CALLS, 1)
        c = {
            "kappa_low": a["binary"]["low"] >= KAPPA_LOW,
            "kappa_point": a["binary"]["kappa"] >= KAPPA_POINT,
            "methods": bool(a["methods"]) and min(a["methods"].values()) >= METHOD_KAPPA,
            "errors": a["errors"] <= ERROR_SHARE * a["n"],
            "s6_cost": s6 <= S6_CAP_RUB,
        }
        checks[model] = {"s6_rub": s6, "checks": c, "passes": all(c.values())}
    passed = sorted(
        (m for m, v in checks.items() if v["passes"] and m != current),
        key=lambda m: checks[m]["s6_rub"],
    )
    chosen = None
    if passed:
        cheapest = checks[passed[0]]["s6_rub"]
        near = [m for m in passed if checks[m]["s6_rub"] <= cheapest * (1 + CHEAPER_TIE)]
        chosen = max(near, key=lambda m: results[m]["t608"]["binary"]["low"])
    confirmed = None
    if chosen is not None and results[chosen].get("full"):
        confirmed = results[chosen]["full"]["binary"]["kappa"] >= FULL_KAPPA
    return {
        "models": checks,
        "chosen": chosen,
        "full_check": confirmed,  # None: not measured; False: the author decides
        "judge": chosen if chosen is not None and confirmed is not False else current,
        "author_decides": confirmed is False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="one model on the 200 references (t608) or the 40 (full)")
    run.add_argument("--model", required=True)
    run.add_argument("--set", choices=("t608", "full"), required=True)
    run.add_argument("--key", type=Path, default=None)
    run.add_argument("--pairs", type=Path, default=None, help="full: pairs with the S6 candidates")
    run.add_argument("--reasoning", choices=sorted(REASONING), default=None)
    run.add_argument("--limit", type=int, default=None, help="the first N references: a check call")
    run.add_argument("--max-rub", type=float, default=None)
    run.add_argument("--out", type=Path, required=True)
    dec = sub.add_parser("decide", help="the rule over the measured models")
    dec.add_argument("results", type=Path, nargs="+", help="run outputs: <model> × t608/full")
    dec.add_argument("--current", default="polza/qwen/qwen3.8-27b")
    dec.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    if args.cmd == "decide":
        results: dict[str, dict[str, Any]] = {}
        for path in args.results:
            r = json.loads(path.read_text(encoding="utf-8"))
            results.setdefault(r["model"], {})[r["set"]] = r["summary"]
        out = decide(results, args.current)
        args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False))
        return

    if args.reasoning:
        set_reasoning([args.model], args.reasoning)
    if args.set == "t608":
        refs = t608(key=args.key or KEY_T608)
    else:
        if args.pairs is None:
            parser.error("--set full: нужен --pairs (пары с кандидатами S6)")
        refs = full(args.pairs, key=args.key or KEY_FULL)
    refs = refs if args.limit is None else refs[: args.limit]
    cfg = router._config()
    rub = cfg.rub_per_usd or 80.0
    prompt = judge_prompt()

    async def judge(reference: str, candidates: list[str]) -> tuple[Verdict, CallStats | None]:
        text = prompt.render(reference=reference, candidates=candidates)
        return await structured("judge", text, Verdict, model_id=args.model)

    rows = asyncio.run(judge_all(refs, judge, rub_per_usd=rub, max_rub=args.max_rub))
    result = {
        "model": args.model,
        "set": args.set,
        "reasoning": args.reasoning or "on",
        "prompt": prompt.hash,
        "summary": summary(rows),
        "rows": rows,
    }
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
