/** Small dependency-free SVG charts with hover tooltips. Colors come from CSS variables (styles.css). */
import { type PointerEvent, type ReactNode, useLayoutEffect, useMemo, useRef, useState } from "react";
import { fmtDate, fmtLocalTime, fmtUsd } from "./summary";

const WIDE = { top: 12, right: 16, bottom: 26, left: 64 };
const NARROW = { ...WIDE, right: 6, left: 46 }; // phones: short axis labels leave more room for the plot
const margins = (width: number) => (width < 480 ? NARROW : WIDE);

/** Axis money on narrow charts: "$64K", "$1.2M"; small values keep the full format. */
export function shortUsd(v: number): string {
  if (Math.abs(v) < 1000) return fmtUsd(v).replace(/\.00$/, "");
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", notation: "compact", minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

/** At most ~max points for drawing: the lowest and highest of each bucket, so peaks and dips survive. */
export function thin<T extends { y: number }>(points: T[], max: number): T[] {
  if (points.length <= max) return points;
  const out = [points[0]];
  const inner = points.length - 2, buckets = Math.max(1, Math.floor((max - 2) / 2));
  for (let b = 0; b < buckets; b++) {
    const from = 1 + Math.floor((b * inner) / buckets), to = 1 + Math.floor(((b + 1) * inner) / buckets);
    let lo = from, hi = from;
    for (let i = from; i < to; i++) {
      if (points[i].y < points[lo].y) lo = i;
      if (points[i].y > points[hi].y) hi = i;
    }
    out.push(points[Math.min(lo, hi)]);
    if (lo !== hi) out.push(points[Math.max(lo, hi)]);
  }
  out.push(points[points.length - 1]);
  return out;
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(240, e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

/** ~count round tick values covering [min, max]. */
export function niceTicks(min: number, max: number, count = 4): number[] {
  if (min === max) max = min + 1;
  const raw = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 5, 10].find((m) => m * mag >= raw) ?? 10) * mag;
  const ticks = [];
  for (let v = Math.floor(min / step) * step; v <= max + step * 1e-9; v += step) ticks.push(+v.toPrecision(12));
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

/** Axis date in the viewer's time zone: time of day for short spans, day for weeks, month + year beyond. */
export function axisDate(ms: number, span: number, timeZone?: string) {
  const d = new Date(ms);
  if (span < 2 * 86_400_000) return fmtDate(ms, timeZone).slice(11);
  if (span < 120 * 86_400_000) return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone });
  return d.toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone }).replace(" ", " '");
}
const fullDate = (ms: number) => fmtDate(ms).slice(0, 10);

/** Bar with a rounded data end (top) and a square baseline. */
function barPath(x: number, y: number, w: number, h: number) {
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function Tooltip({ x, y, width, children }: { x: number; y: number; width: number; children: ReactNode }) {
  const left = x > width - 180 ? x - 12 : x + 12;
  return (
    <div className="tooltip" style={{ left, top: y, transform: x > width - 180 ? "translate(-100%, -50%)" : undefined }}>
      {children}
    </div>
  );
}

function YAxis({ ticks, y, width, fmt }: { ticks: number[]; y: (v: number) => number; width: number; fmt: (v: number) => string }) {
  const M = margins(width);
  return (
    <g className="axis">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={M.left} x2={width - M.right} y1={y(t)} y2={y(t)} className={t === 0 ? "baseline" : "grid"} />
          <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end">{fmt(t)}</text>
        </g>
      ))}
    </g>
  );
}

// --- line: one series over time, crosshair tooltip ------------------------------------

export function LineChart({ points: all, fmt, axisFmt, height = 220, empty, zero = true }: {
  points: { x: number; y: number }[];
  fmt: (v: number) => string;
  /** Shorter y-axis labels for narrow charts; defaults to `fmt`. */
  axisFmt?: (v: number) => string;
  height?: number;
  empty: string;
  /** Start the y axis at 0; false fits it to the data so moves within a short range stay visible. */
  zero?: boolean;
}) {
  const [ref, width] = useWidth();
  const M = margins(width);
  const [hover, setHover] = useState<number | null>(null);
  const points = useMemo(() => thin(all, width), [all, width]); // redrawn on every pointer move
  if (points.length < 2) return <div ref={ref} className="chart-empty muted">{empty}</div>;

  const x0 = points[0].x, x1 = points[points.length - 1].x;
  const ys = points.map((p) => p.y);
  const lo = Math.min(...ys), hi = Math.max(...ys), pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.01;
  const ticks = zero ? niceTicks(Math.min(0, lo), hi) : niceTicks(Math.max(0, lo - pad), hi + pad);
  const x = (v: number) => M.left + ((v - x0) / (x1 - x0 || 1)) * (width - M.left - M.right);
  const y = (v: number) => M.top + (1 - (v - ticks[0]) / (ticks[ticks.length - 1] - ticks[0])) * (height - M.top - M.bottom);
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(p.x)},${y(p.y)}`).join("");
  const nx = width < 480 ? 3 : 5; // date labels need ~90px each
  const xTicks = Array.from({ length: nx }, (_, i) => x0 + ((x1 - x0) * i) / (nx - 1));

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(x(p.x) - px) < Math.abs(x(points[best].x) - px)) best = i; });
    setHover(best);
  };
  const h = hover !== null ? points[hover] : null;

  return (
    <div ref={ref} className="chart">
      <svg width={width} height={height} onPointerMove={onMove} onPointerDown={onMove} onPointerLeave={() => setHover(null)} role="img" aria-label="Line chart">
        <YAxis ticks={ticks} y={y} width={width} fmt={width < 480 ? axisFmt ?? fmt : fmt} />
        <g className="axis">
          {xTicks.map((t, i) =>
            i > 0 && axisDate(t, x1 - x0) === axisDate(xTicks[i - 1], x1 - x0) ? null : (
              <text key={t} x={x(t)} y={height - 6} textAnchor={i === 0 ? "start" : i === nx - 1 ? "end" : "middle"}>{axisDate(t, x1 - x0)}</text>
            ),
          )}
        </g>
        <path d={`${d}L${x(x1)},${y(ticks[0])}L${x(x0)},${y(ticks[0])}Z`} className="area s1" />
        <path d={d} className="line s1" />
        {h && (
          <g>
            <line x1={x(h.x)} x2={x(h.x)} y1={M.top} y2={height - M.bottom} className="crosshair" />
            <circle cx={x(h.x)} cy={y(h.y)} r={5} className="dot s1" />
          </g>
        )}
      </svg>
      {h && (
        <Tooltip x={x(h.x)} y={y(h.y)} width={width}>
          <div className="muted">{fmtLocalTime(h.x)}</div>
          <strong>{fmt(h.y)}</strong>
        </Tooltip>
      )}
    </div>
  );
}

// --- grouped bars: a few series per category, legend + per-group tooltip ----------------

export interface Series {
  name: string;
  cls: "s1" | "s2";
}

export function BarChart({ data, series, fmt, axisFmt, height = 240 }: {
  data: { label: string; values: number[] }[];
  series: Series[];
  fmt: (v: number) => string;
  /** Shorter y-axis labels for narrow charts; defaults to `fmt`. */
  axisFmt?: (v: number) => string;
  height?: number;
}) {
  const [ref, width] = useWidth();
  const M = margins(width);
  const [hover, setHover] = useState<number | null>(null);
  const ticks = niceTicks(0, Math.max(1, ...data.flatMap((d) => d.values)));
  const plotW = width - M.left - M.right;
  const band = plotW / data.length;
  const gap = 2; // surface gap between adjacent bars
  const barW = Math.max(2, (band * 0.75 - gap * (series.length - 1)) / series.length);
  const y = (v: number) => M.top + (1 - v / ticks[ticks.length - 1]) * (height - M.top - M.bottom);
  const labelEvery = Math.ceil(data.length / Math.max(1, Math.floor(plotW / 56)));
  const h = hover !== null ? data[hover] : null;

  return (
    <div ref={ref} className="chart">
      <Legend series={series} />
      <svg width={width} height={height} onPointerLeave={() => setHover(null)} role="img" aria-label="Bar chart">
        <YAxis ticks={ticks} y={y} width={width} fmt={width < 480 ? axisFmt ?? fmt : fmt} />
        {data.map((d, i) => {
          const gx = M.left + i * band + band * 0.125;
          return (
            <g key={d.label} onPointerEnter={() => setHover(i)} onPointerDown={() => setHover(i)}>
              <rect x={M.left + i * band} y={M.top} width={band} height={height - M.top - M.bottom} className={`hit ${hover === i ? "on" : ""}`} />
              {d.values.map((v, s) =>
                v > 0 ? (
                  <path key={s} d={barPath(gx + s * (barW + gap), y(v), barW, y(0) - y(v))} className={`bar ${series[s].cls}`} />
                ) : null,
              )}
              {i % labelEvery === 0 && (
                <text x={M.left + i * band + band / 2} y={height - 6} textAnchor="middle" className="axis-label">{d.label}</text>
              )}
            </g>
          );
        })}
      </svg>
      {h && hover !== null && (
        <Tooltip x={M.left + hover * band + band / 2} y={M.top + 8} width={width}>
          <div className="muted">{h.label}</div>
          {series.map((s, i) => (
            <div key={s.name}><span className={`swatch ${s.cls}`} /> {s.name}: <strong>{fmt(h.values[i])}</strong></div>
          ))}
        </Tooltip>
      )}
    </div>
  );
}

export function Legend({ series }: { series: Series[] }) {
  return (
    <div className="legend">
      {series.map((s) => <span key={s.name}><span className={`swatch ${s.cls}`} /> {s.name}</span>)}
    </div>
  );
}

// --- scatter: trades as dots over time, with reference lines (avg buy, price now) ------------

export function ScatterChart({ points, refs, fmt, axisFmt, series, height = 240, empty }: {
  points: { x: number; y: number; s: number; label: string }[];
  refs: { y: number; label: string; cls: string }[];
  fmt: (v: number) => string;
  /** Shorter y-axis labels for narrow charts; defaults to `fmt`. */
  axisFmt?: (v: number) => string;
  series: Series[];
  height?: number;
  empty: string;
}) {
  const [ref, width] = useWidth();
  const M = margins(width);
  const [hover, setHover] = useState<number | null>(null);
  if (points.length === 0) return <div ref={ref} className="chart-empty muted">{empty}</div>;

  const ys = [...points.map((p) => p.y), ...refs.map((r) => r.y)];
  const ticks = niceTicks(Math.min(...ys) * 0.95, Math.max(...ys) * 1.05);
  let x0 = points[0].x, x1 = points[points.length - 1].x;
  if (x0 === x1) { x0 -= 86_400_000; x1 += 86_400_000; }
  const x = (v: number) => M.left + 8 + ((v - x0) / (x1 - x0)) * (width - M.left - M.right - 16);
  const y = (v: number) => M.top + (1 - (v - ticks[0]) / (ticks[ticks.length - 1] - ticks[0])) * (height - M.top - M.bottom);
  const nx = width < 480 ? 3 : 4;
  const xTicks = Array.from({ length: nx }, (_, i) => x0 + ((x1 - x0) * i) / (nx - 1));

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - r.left, py = e.clientY - r.top;
    let best: number | null = null, bestD = 24 ** 2; // hit radius well beyond the 5px dot
    points.forEach((p, i) => {
      const d = (x(p.x) - px) ** 2 + (y(p.y) - py) ** 2;
      if (d < bestD) { best = i; bestD = d; }
    });
    setHover(best);
  };
  const h = hover !== null ? points[hover] : null;

  return (
    <div ref={ref} className="chart">
      <Legend series={series} />
      <svg width={width} height={height} onPointerMove={onMove} onPointerDown={onMove} onPointerLeave={() => setHover(null)} role="img" aria-label="Trades chart">
        <YAxis ticks={ticks} y={y} width={width} fmt={width < 480 ? axisFmt ?? fmt : fmt} />
        <g className="axis">
          {xTicks.map((t, i) => (
            <text key={t} x={x(t)} y={height - 6} textAnchor={i === 0 ? "start" : i === nx - 1 ? "end" : "middle"}>{fullDate(t)}</text>
          ))}
        </g>
        {refs.map((r) => ( // the lower line is labelled below itself, so two close labels never overlap
          <g key={r.label} className={`ref ${r.cls}`}>
            <line x1={M.left} x2={width - M.right} y1={y(r.y)} y2={y(r.y)} />
            <text x={width - M.right - 4} y={y(r.y) + (refs.some((o) => o.y > r.y) ? 14 : -5)} textAnchor="end">{r.label} {fmt(r.y)}</text>
          </g>
        ))}
        {points.map((p, i) => (
          <circle key={i} cx={x(p.x)} cy={y(p.y)} r={hover === i ? 7 : 5} className={`dot ${series[p.s].cls}`} />
        ))}
      </svg>
      {h && (
        <Tooltip x={x(h.x)} y={y(h.y)} width={width}>
          <div className="muted">{fullDate(h.x)}</div>
          <div><span className={`swatch ${series[h.s].cls}`} /> {h.label}</div>
          <strong>{fmt(h.y)}</strong>
        </Tooltip>
      )}
    </div>
  );
}
