// /eval (T-605): the results of the experiment — the hypotheses of the analysis plan with p and
// effect, the charts and the tables, from the S6 report file. Public, no API: the numbers are built
// into the page. Until the final matrix the file is the dev run, and the page says so first.
import type { Metadata } from "next";

import { EffectsChart } from "@/components/eval/EffectsChart";
import { RecallChart } from "@/components/eval/RecallChart";
import { REPO_URL, SiteHeader } from "@/components/SiteHeader";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { type Comparison, fixed, METHOD_NAMES, points, REPORT, SERIES, share } from "@/lib/eval";

export const metadata: Metadata = { title: "Результаты эксперимента — reqgraph" };

const METRICS: Record<string, string> = {
  recall_k12: "найдено скрытых требований после 12 вопросов",
  recall_k30: "найдено скрытых требований после 30 вопросов",
  validity: "модели проходят проверку схемы",
  soundness: "процессы без тупиков и разрывов",
  trace_coverage: "требования связаны с моделями",
};

const COLUMNS: [string, string][] = [
  ["recall", "recall"],
  ["grounded", "обоснованность"],
  ["assumption_share", "допущений"],
  ["brief_share", "только из брифа"],
  ["per_matched", "требований на найденное"],
  ["validity", "validity"],
  ["soundness", "soundness"],
  ["trace_coverage", "трассировка"],
  ["orphan_rate", "сироты"],
  ["ambiguity", "неоднозначность"],
];

function Verdict({ c }: { c: Comparison }) {
  if (c.verdict === "dev") return <Badge>dev — не вывод</Badge>;
  if (c.verdict === "подтверждена") return <Badge tone="mint">подтверждена</Badge>;
  if (c.verdict === "обратный эффект") return <Badge tone="amber">обратный эффект</Badge>;
  return <Badge>не обнаружено</Badge>;
}

function Hypothesis({ c }: { c: Comparison }) {
  return (
    <Card className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 font-display text-base font-bold">{c.hypothesis}</h3>
        <Verdict c={c} />
      </div>
      <p className="m-0">{c.says[0].toUpperCase() + c.says.slice(1)}</p>
      <p className="m-0 text-sm text-muted">{METRICS[c.metric] ?? c.metric}</p>
      <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted">{c.a} против {c.b}</dt>
        <dd className="m-0">{share(c.mean_a)} и {share(c.mean_b)}</dd>
        <dt className="text-muted">разница</dt>
        <dd className="m-0">
          {points(c.mean_diff)} п. п. <span className="text-muted">[{points(c.ci_low)}; {points(c.ci_high)}]</span>
        </dd>
        <dt className="text-muted">сценариев</dt>
        <dd className="m-0">
          {c.scenarios}: лучше в {c.wins}, хуже в {c.losses}
        </dd>
        <dt className="text-muted">p, p по Холму</dt>
        <dd className="m-0">
          {fixed(c.p, 4)}, {fixed(c.p_holm, 4)}
        </dd>
      </dl>
    </Card>
  );
}

function Table({ caption, head, rows }: { caption: string; head: string[]; rows: (string | number)[][] }) {
  return (
    <div className="relative overflow-x-auto rounded-panel border border-line bg-surface" tabIndex={0} role="region" aria-label={caption}>
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={i} scope="col" className="border-b border-line px-3 py-2 text-left font-medium whitespace-nowrap text-muted">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={String(r[0])}>
              {r.map((cell, i) =>
                i === 0 ? (
                  <th key={i} scope="row" className="border-b border-line px-3 py-2 text-left font-medium whitespace-nowrap">
                    {cell}
                  </th>
                ) : (
                  <td key={i} className="border-b border-line px-3 py-2 whitespace-nowrap tabular-nums">
                    {cell}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const EXPERT_POINTS: Record<string, string> = { trace: "трассировка", impact: "взаимное влияние", complete: "полнота", clear: "однозначность" };
const EXPERT_VERDICT: Record<string, string> = { yes: "да", rework: "после доработки", no: "нет" };
const ORDER = ["M2", "M1", "B1", "B2", "B3", "A1", "A2", "A3"];

function orderOf<T>(byMethod: Record<string, T>): [string, T][] {
  return Object.entries(byMethod).sort(([a], [b]) => (ORDER.indexOf(a) + 99) % 99 - (ORDER.indexOf(b) + 99) % 99);
}

export default function EvalPage() {
  const r = REPORT;
  const ctx = r.context;
  const columns = COLUMNS.filter(([key]) => r.methods.some((m) => m[key] !== undefined && m[key] !== null));
  return (
    <>
      <SiteHeader />
      <main className="mx-auto flex max-w-[1240px] flex-col gap-10 px-5 pt-4 pb-20 sm:px-6">
        <section aria-labelledby="eval-title" className="flex flex-col gap-4">
          <h1 id="eval-title" className="m-0">Результаты эксперимента</h1>
          <p className="m-0 max-w-[720px] text-muted">
            Пять способов собрать требования сравниваются на одних и тех же сценариях с симулятором заказчика. Гипотезы, метрики и
            тест для финальной матрицы записываются в плане анализа до её запуска; здесь — то, что из него получилось.
          </p>
          {r.dev && (
            <div role="note" className="flex max-w-[860px] flex-col gap-1 rounded-panel border border-amber bg-amber-fill p-4">
              <strong className="text-amber-text">Это dev-данные, а не результат</strong>
              <span>
                Ниже — проверочный прогон на {r.scenarios} dev-сценариях, на которых настраивались промпты. По ним выводов о гипотезах
                не делают: гипотезы проверяются только на 12 закрытых test-сценариях финальной матрицы. Страница показывает, как
                будет выглядеть итог.
              </span>
            </div>
          )}
        </section>

        <section aria-labelledby="h-title" className="flex flex-col gap-4">
          <h2 id="h-title" className="m-0">Гипотезы</h2>
          <p className="m-0 max-w-[720px] text-sm text-muted">
            Единица сравнения — сценарий. Тест Уилкоксона, двусторонний; поправка Холма по всем {r.confirmatory.length} сравнениям,
            уровень {fixed(r.alpha, 2)}. Разница — в процентных пунктах, в скобках — 95% интервал бутстрепа.
          </p>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {r.confirmatory.map((c) => (
              <Hypothesis key={c.hypothesis} c={c} />
            ))}
          </div>
          <Card className="w-full min-w-0 max-w-[820px] overflow-hidden">
            <h3 className="m-0 mb-3 text-base font-bold">Разница методов с интервалом</h3>
            <EffectsChart items={r.confirmatory} />
          </Card>
        </section>

        <section aria-labelledby="k-title" className="flex flex-col gap-4">
          <h2 id="k-title" className="m-0">Сколько требований найдено по ходу интервью</h2>
          <Card className="w-full min-w-0 max-w-[820px] overflow-hidden">
            <RecallChart ks={r.ks} series={r.recall_by_k} />
          </Card>
          <Table
            caption="recall после k вопросов по методам"
            head={["Метод", ...r.ks.map((k) => `${k} вопросов`)]}
            rows={Object.entries(r.recall_by_k)
              .filter(([m]) => m in SERIES)
              .map(([m, s]) => [m, ...s.map((v) => share(v))])}
          />
        </section>

        {r.correction.length > 0 && (
          <section aria-labelledby="c-title" className="flex flex-col gap-4">
            <h2 id="c-title" className="m-0">recall с поправкой на ошибку судьи</h2>
            <Table
              caption="recall с поправкой Рогана — Гладена"
              head={["Гипотеза", "без поправки", "с общей поправкой", "95% интервал", "с поправкой по методам", "95% интервал"]}
              rows={r.correction.map((c) => [
                c.hypothesis,
                points(c.raw_diff),
                points(c.diff),
                `${points(c.ci_low)}; ${points(c.ci_high)}`,
                points(c.by_method_diff),
                `${points(c.by_method_low)}; ${points(c.by_method_high)}`,
              ])}
            />
          </section>
        )}

        <section aria-labelledby="m-title" className="flex flex-col gap-4">
          <h2 id="m-title" className="m-0">Методы</h2>
          <ul className="m-0 grid list-none gap-1 p-0 text-sm sm:grid-cols-2">
            {Object.entries(METHOD_NAMES).map(([m, name]) => (
              <li key={m}>
                <strong>{m}</strong> — {name}
              </li>
            ))}
          </ul>
          <Table
            caption="Средние по методам"
            head={["Метод", "прогонов", ...columns.map(([, h]) => h), "$ за прогон"]}
            rows={r.methods.map((m) => [m.method, m.runs, ...columns.map(([k]) => (k === "per_matched" ? fixed(m[k], 1) : share(m[k]))), fixed(m.cost_usd, 3)])}
          />
        </section>

        <section aria-labelledby="v-title" className="flex max-w-[860px] flex-col gap-3">
          <h2 id="v-title" className="m-0">Насколько можно верить оценке</h2>
          <ul className="m-0 flex flex-col gap-2 pl-5">
            {r.judge && (
              <li>
                Совпадение найденного с эталоном оценивает модель-судья. Её согласие с разметкой автора — κ {fixed(r.judge.kappa, 2)}{" "}
                (95% {fixed(r.judge.low, 2)}–{fixed(r.judge.high, 2)}, {r.judge.n} эталонов); поэтому recall показан и с поправкой на
                её ошибку.
              </li>
            )}
            <li>
              Все выводы — на симуляторе заказчика; перенос на живых заказчиков — в ограничениях работы. Сессий с людьми не было.
              {ctx?.pilot && (
                <>
                  {" "}
                  В пробном интервью на одном сценарии (другие модели, до основного эксперимента) полностью найдено{" "}
                  {share(ctx.pilot.human_recall)} скрытых требований, когда отвечал живой человек, и {share(ctx.pilot.sim_recall)} с
                  симулятором; хотя бы частично — {share(ctx.pilot.human_partial)} и {share(ctx.pilot.sim_partial)}. Разрыв большой, а
                  насколько он типичен, по одному случаю сказать нельзя.
                </>
              )}
            </li>
            {ctx?.shared && Object.keys(ctx.shared).length > 0 && (
              <li>
                Один найденный пункт иногда засчитывается сразу нескольким эталонным требованиям, поэтому recall метода может быть
                завышен.
                Доля таких совпадений: {orderOf(ctx.shared).map(([m, v]) => `${m} ${share(v.share)}`).join(", ")}.
              </li>
            )}
            {ctx?.retracts && Object.keys(ctx.retracts).length > 0 && (
              <li>
                Симулятор иногда отрицает то, что сам сказал раньше (поиск по списку выражений, а не по смыслу). Прогонов с такой
                репликой:{" "}
                {orderOf(ctx.retracts).map(([m, v]) => `${m} ${v.with_retract} из ${v.runs}`).join(", ")}.
              </li>
            )}
            <li>
              H2 и H3 мерятся проверками, которые цикл ремонта сам исправляет, поэтому выигрыш M1 почти предопределён. Внешняя
              оценка — проверка пакета документов специалистом по требованиям
              {ctx?.expert ? (
                <>
                  {" "}
                  на одном примере из того же dev-прогона, один специалист: по каждому из четырёх пунктов ({Object.entries(ctx.expert.scores)
                    .map(([k, v]) => `${EXPERT_POINTS[k] ?? k} ${v} из 2`)
                    .join(", ")}), замечаний критичных {ctx.expert.remarks.critical}, существенных {ctx.expert.remarks.major}, мелких{" "}
                  {ctx.expert.remarks.minor}; итог — «{EXPERT_VERDICT[ctx.expert.verdict] ?? ctx.expert.verdict}».
                </>
              ) : (
                "."
              )}
            </li>
            <li>
              Эталон, интервьюер M2 и симулятор устроены по одним и тем же 9 областям, поэтому часть выигрыша M2 по recall может
              быть заложена устройством оценки: выводы H1 верны «на эталонах, размеченных по этим областям».
            </li>
            <li>
              Точность судьи для поправки измерена, когда он видел 3 кандидата, а в эксперименте их 10; судья и симулятор — одна
              модель (Qwen) от разных провайдеров.
            </li>
            <li>
              Обоснованность требований (ссылка на реплику или бриф) равна 100% по построению и выдумки не ловит. Каждый случай
              прогнан один раз, поэтому разброс одного и того же случая не измерен.
            </li>
          </ul>
          <p className="m-0 text-sm text-dim">
            Прогонов: {r.runs}. Источник: {r.sources.join(", ")} в{" "}
            <a href={`${REPO_URL}/tree/main/evals/reports`}>evals/reports</a>; отчёт целиком — s6-{r.name}.md там же.
          </p>
        </section>
      </main>
    </>
  );
}
