"use client";

import { useRef, useState } from "react";

type Pt = { x: number; y: number };

/** Single-series line chart with crosshair tooltip and an optional highlighted point. */
export function LineChart({
  points, xLabel, yLabel, yMin = 0, yMax = 1, mark, fmt = (v) => `${(v * 100).toFixed(0)}%`, ariaLabel,
}: {
  points: Pt[]; xLabel: string; yLabel: string; yMin?: number; yMax?: number;
  mark?: Pt & { label: string }; fmt?: (v: number) => string; ariaLabel: string;
}) {
  const W = 640, H = 300, m = { l: 48, r: 16, t: 14, b: 40 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const sx = (x: number) => m.l + x * iw;
  const sy = (y: number) => m.t + (1 - (y - yMin) / (yMax - yMin)) * ih;
  const d = points.map((p, i) => `${i ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join("");
  const [hover, setHover] = useState<Pt | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4);
  const xTicks = [0, 0.25, 0.5, 0.75, 1];

  function move(e: React.MouseEvent) {
    const r = ref.current!.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * W;
    const xv = (x - m.l) / iw;
    let best = points[0];
    for (const p of points) if (Math.abs(p.x - xv) < Math.abs(best.x - xv)) best = p;
    setHover(best);
  }

  return (
    <div className="chart">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel} onMouseMove={move} onMouseLeave={() => setHover(null)}>
        {yTicks.map((t) => (
          <g key={t} className="axis">
            <line className="gridline" x1={m.l} x2={W - m.r} y1={sy(t)} y2={sy(t)} />
            <text x={m.l - 8} y={sy(t) + 4} textAnchor="end">{fmt(t)}</text>
          </g>
        ))}
        {xTicks.map((t) => (
          <g key={t} className="axis"><text x={sx(t)} y={H - m.b + 18} textAnchor="middle">{fmt(t)}</text></g>
        ))}
        <g className="axis">
          <text x={m.l + iw / 2} y={H - 4} textAnchor="middle">{xLabel}</text>
          <text transform={`translate(12 ${m.t + ih / 2}) rotate(-90)`} textAnchor="middle">{yLabel}</text>
        </g>
        <path d={d} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" />
        {mark && (
          <g>
            <circle cx={sx(mark.x)} cy={sy(mark.y)} r={6} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />
            <text x={sx(mark.x) + 10} y={sy(mark.y) + 16} fill="var(--ink)" fontSize={12}>{mark.label}</text>
          </g>
        )}
        {hover && (
          <g>
            <line x1={sx(hover.x)} x2={sx(hover.x)} y1={m.t} y2={m.t + ih} stroke="var(--ink-2)" strokeDasharray="3 3" />
            <circle cx={sx(hover.x)} cy={sy(hover.y)} r={5} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />
          </g>
        )}
        <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" />
      </svg>
      {hover && (
        <div className="tip" style={{ left: `${(sx(hover.x) / W) * 100}%`, top: `${(sy(hover.y) / H) * 100}%` }}>
          {xLabel}: <b>{fmt(hover.x)}</b><br />{yLabel}: <b>{fmt(hover.y)}</b>
        </div>
      )}
    </div>
  );
}

/** Horizontal bars, one series, value labels at the end. */
export function HBars({ rows, max = 1, fmt = (v) => `${(v * 100).toFixed(1)}%` }: {
  rows: { label: string; value: number; note?: string }[]; max?: number; fmt?: (v: number) => string;
}) {
  return (
    <div>
      {rows.map((r) => (
        <div className="hbar" key={r.label} title={r.note ?? `${r.label}: ${fmt(r.value)}`}>
          <div className="small">{r.label}</div>
          <div className="track"><div className="fill" style={{ width: `${Math.max(0.5, (r.value / max) * 100)}%` }} /></div>
          <div className="val small">{fmt(r.value)}</div>
        </div>
      ))}
    </div>
  );
}
