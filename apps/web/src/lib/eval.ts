// The S6 report for /eval (T-605): `reqgraph-evals stats report … --web src/data/eval.json` writes
// the file; the page only shows it. Until the final matrix (T-602) the file holds the dev run of
// 24.12, and the page says it is not a result.
import data from "@/data/eval.json";

export type Comparison = {
  hypothesis: string;
  says: string;
  metric: string;
  a: string;
  b: string;
  scenarios: number;
  mean_a: number;
  mean_b: number;
  mean_diff: number;
  ci_low: number;
  ci_high: number;
  hodges_lehmann: number;
  rank_biserial: number;
  wins: number;
  losses: number;
  p: number;
  p_holm: number;
  verdict: "dev" | "подтверждена" | "обратный эффект" | "не обнаружено";
};

export type MethodRow = { method: string; runs: number } & Record<string, number | string | null>;

export type EvalReport = {
  version: number;
  name: string;
  dev: boolean;
  sources: string[];
  scenarios: number;
  runs: number;
  alpha: number;
  judge_model: string;
  selection: { failed_as_zero: number; restart: number; not_started: number; fallback_runs: number };
  confirmatory: Comparison[];
  correction: Record<string, string>[];
  methods: MethodRow[];
  ks: number[];
  recall_by_k: Record<string, (number | null)[]>;
  ablations: { a: string; metric: string; scenarios: number; mean_diff: number; ci_low: number; ci_high: number }[];
  judge: { kappa: number; low: number; high: number; n: number; by_method: Record<string, number> } | null;
  context?: {
    shared: Record<string, { matched: number; shared: number; share: number }> | null;
    retracts: Record<string, { runs: number; with_retract: number; share: number | null }> | null;
    pilot: { case: string; human_recall: number; sim_recall: number; human_partial: number; sim_partial: number } | null;
    expert: { scores: Record<string, number>; remarks: { critical: number; major: number; minor: number }; verdict: string } | null;
  };
};

export const VERSION = 1;
export const REPORT = data as unknown as EvalReport;

/** The methods on the chart, each with its fixed series colour; ablations stay in their table. */
export const SERIES: Record<string, string> = {
  M2: "var(--series-1)",
  M1: "var(--series-2)",
  B1: "var(--series-3)",
  B2: "var(--series-4)",
  B3: "var(--series-5)",
};
export const DASH: Record<string, string> = { M2: "", M1: "6 3", B1: "2 3", B2: "8 3 2 3", B3: "4 4" };

export const METHOD_NAMES: Record<string, string> = {
  M2: "интервью с трекером покрытия и ремонтом",
  M1: "свободное интервью и ремонт",
  B1: "один запрос к модели",
  B2: "свободное интервью без ремонта",
  B3: "анкета из 12 вопросов",
};

const pct = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });
const num = (digits: number) => new Intl.NumberFormat("ru-RU", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export function share(v: number | string | null | undefined): string {
  return v === null || v === undefined || v === "" ? "—" : pct.format(Number(v));
}

/** A difference of shares in percentage points, with its sign. */
export function points(v: number | string | null | undefined, digits = 1): string {
  if (v === null || v === undefined || v === "") return "—";
  const x = Number(v) * 100;
  return `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(digits).format(Math.abs(x))}`;
}

export function fixed(v: number | string | null | undefined, digits = 2): string {
  return v === null || v === undefined || v === "" ? "—" : num(digits).format(Number(v));
}
