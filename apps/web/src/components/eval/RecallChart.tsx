// recall after k questions per method (T-605, T-612): one line per method, fixed colour and dash,
// the name at the end of the line; the table under the chart carries the same numbers.
import { DASH, SERIES, share } from "@/lib/eval";

const W = 640;
const H = 320;
const L = 44;
const R = 56;
const T = 16;
const B = 36;

export function RecallChart({ ks, series }: { ks: number[]; series: Record<string, (number | null)[]> }) {
  const shown = Object.entries(series).filter(([m]) => m in SERIES);
  const lo = Math.min(...ks);
  const hi = Math.max(...ks);
  const x = (k: number) => L + ((k - lo) / (hi - lo || 1)) * (W - L - R);
  const y = (v: number) => T + (1 - v) * (H - T - B);
  // names at the line ends, pushed apart so they never overlap
  const ends = shown
    .map(([m, s]) => ({ m, v: y([...s].reverse().find((v) => v !== null) ?? 0) }))
    .sort((a, b) => a.v - b.v);
  for (let i = 1; i < ends.length; i++) ends[i].v = Math.max(ends[i].v, ends[i - 1].v + 14);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby="recall-k-title" className="h-auto w-full text-[11px]">
      <title id="recall-k-title">recall после k вопросов по методам; числа — в таблице ниже</title>
      {[0, 0.2, 0.4, 0.6, 0.8, 1].map((t) => (
        <g key={t}>
          <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke="var(--line)" />
          <text x={L - 6} y={y(t) + 4} textAnchor="end" fill="var(--dim)">{share(t)}</text>
        </g>
      ))}
      {ks.map((k) => (
        <text key={k} x={x(k)} y={H - B + 18} textAnchor="middle" fill="var(--dim)">{k}</text>
      ))}
      <text x={(L + W - R) / 2} y={H - 4} textAnchor="middle" fill="var(--muted)">число вопросов</text>
      {shown.map(([m, s]) => {
        // a missing value is a gap, not a zero
        const pts = ks.flatMap((k, i) => (s[i] === null ? [] : [[x(k), y(s[i] as number), i] as const]));
        return (
          <g key={m}>
            <polyline points={pts.map((p) => p.join(",")).join(" ")} fill="none" stroke={SERIES[m]} strokeWidth={2} strokeDasharray={DASH[m] || undefined} />
            {pts.map(([px, py, i]) => (
              <circle key={ks[i]} cx={px} cy={py} r={4} fill={SERIES[m]} stroke="var(--surface)" strokeWidth={2}>
                <title>{`${m}, ${ks[i]} вопросов: ${share(s[i])}`}</title>
              </circle>
            ))}
          </g>
        );
      })}
      {ends.map(({ m, v }) => (
        <text key={m} x={W - R + 8} y={v + 4} fill="var(--fg)">{m}</text>
      ))}
    </svg>
  );
}
