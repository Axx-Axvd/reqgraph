// The confirmatory comparisons as a forest plot (T-605): a − b in percentage points with the 95%
// bootstrap interval; zero is the line of «no difference».
import type { Comparison } from "@/lib/eval";
import { points } from "@/lib/eval";

const W = 640;
const L = 150;
const R = 20;
const ROW = 36;
const T = 8;

export function EffectsChart({ items }: { items: Comparison[] }) {
  const bound = Math.max(10, Math.ceil(Math.max(...items.flatMap((c) => [Math.abs(c.ci_low), Math.abs(c.ci_high)])) * 10) * 10);
  const H = T + ROW * items.length + 32;
  const bottom = T + ROW * items.length;
  const x = (v: number) => L + ((v * 100 + bound) / (2 * bound)) * (W - L - R);
  const step = bound / 2;
  const ticks = [-bound, -step, 0, step, bound];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby="effects-title" className="h-auto w-full text-[11px]">
      <title id="effects-title">Разница методов a − b в процентных пунктах с 95% интервалом; числа — в карточках выше</title>
      {ticks.map((t) => (
        <g key={t}>
          <line x1={x(t / 100)} x2={x(t / 100)} y1={T} y2={bottom} stroke={t === 0 ? "var(--muted)" : "var(--line)"} />
          <text x={x(t / 100)} y={bottom + 16} textAnchor="middle" fill="var(--dim)">{points(t / 100, 0)}</text>
        </g>
      ))}
      <text x={(L + W - R) / 2} y={H - 2} textAnchor="middle" fill="var(--muted)">a − b, п. п.</text>
      {items.map((c, i) => {
        const cy = T + ROW * i + ROW / 2;
        return (
          <g key={c.hypothesis}>
            <text x={L - 10} y={cy + 4} textAnchor="end" fill="var(--fg)">{`${c.hypothesis} · ${c.a} − ${c.b}`}</text>
            <line x1={x(c.ci_low)} x2={x(c.ci_high)} y1={cy} y2={cy} stroke="var(--series-1)" strokeWidth={2} strokeLinecap="round" />
            <circle cx={x(c.mean_diff)} cy={cy} r={5} fill="var(--series-1)" stroke="var(--surface)" strokeWidth={2}>
              <title>{`${c.hypothesis}: ${points(c.mean_diff)} п. п. [${points(c.ci_low)}; ${points(c.ci_high)}]`}</title>
            </circle>
          </g>
        );
      })}
    </svg>
  );
}
