// A small SVG line chart for Compare formulas's `chart` output: {type: "line", x: [...], series: [{name, values}]}.
// Gaps (null) break the line. Numbers only; names are shown as plain text.
const COLORS = ["#e8730c", "currentColor", "#1b9e77", "#c2185b", "#6a51a3"];
const W = 520, H = 220, PAD = { l: 44, r: 12, t: 12, b: 28 };

export function isChart(v) {
  return v && v.type === "line" && Array.isArray(v.x) && Array.isArray(v.series) &&
    v.series.every(s => typeof s?.name === "string" && Array.isArray(s.values) &&
      s.values.every(n => n === null || Number.isFinite(n)));
}

export function LineChart({ chart }) {
  const all = chart.series.flatMap((s) => s.values).filter((v) => typeof v === "number");
  if (!all.length || !chart.x.length) return <p>No numbers to chart.</p>;
  let lo = Math.min(...all), hi = Math.max(...all);
  if (chart.unit) { lo=0; hi=1; } else if (lo === hi) { lo -= 1; hi += 1; }
  const n = chart.x.length;
  const px = (i) => PAD.l + (n === 1 ? 0 : (i * (W - PAD.l - PAD.r)) / (n - 1));
  const py = (v) => PAD.t + ((hi - v) * (H - PAD.t - PAD.b)) / (hi - lo);
  const path = (values) => values.reduce((d, v, i) => {
    if (typeof v !== "number") return d;
    const gap = i === 0 || typeof values[i - 1] !== "number";
    return `${d}${gap ? "M" : "L"}${px(i).toFixed(1)},${py(v).toFixed(1)}`;
  }, "");
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Chart of ${chart.series.map((s) => s.name).join(", ")}`}>
        <line x1={PAD.l} y1={PAD.t} x2={PAD.l} y2={H - PAD.b} stroke="#999" />
        <line x1={PAD.l} y1={H - PAD.b} x2={W - PAD.r} y2={H - PAD.b} stroke="#999" />
        <text x={PAD.l - 6} y={py(hi) + 4} textAnchor="end" fontSize={chart.unit ? 24 : 11}>{+hi.toFixed(3)}</text>
        <text x={PAD.l - 6} y={py(lo) + 4} textAnchor="end" fontSize={chart.unit ? 24 : 11}>{+lo.toFixed(3)}</text>
        <text x={px(0)} y={H - 10} textAnchor="start" fontSize={chart.unit ? 24 : 11}>step {String(chart.x[0])}</text>
        <text x={px(n - 1)} y={H - 10} textAnchor="end" fontSize={chart.unit ? 24 : 11}>{String(chart.x[n - 1])}</text>
        {chart.series.map((s, i) => (
          <g key={i}><path d={path(s.values)} fill="none" stroke={COLORS[i % COLORS.length]} strokeWidth="4" strokeDasharray={i%2 ? "11 6" : undefined} />
            {s.values.map((v,j)=>Number.isFinite(v) && <circle key={j} cx={px(j)} cy={py(v)} r="6" fill={COLORS[i % COLORS.length]}><title>Step {j+1} · {v}</title></circle>)}</g>
        ))}
      </svg>
      <figcaption>
        {chart.series.map((s, i) => (
          <span key={i} className="legend"><i style={{ background: COLORS[i % COLORS.length] }} />{String(s.name)}</span>
        ))}
      </figcaption>
    </figure>
  );
}
