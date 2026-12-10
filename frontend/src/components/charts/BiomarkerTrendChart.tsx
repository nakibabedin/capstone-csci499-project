// One biomarker's value on each saved report over time, from GET /api/records/trends.
// Values are in the biomarker's canonical unit so reports from different labs line up.
// Each report's own reference range is shaded around its point, since ranges differ
// between labs. Clicking a point opens that report on the dashboard.

import { useMemo, useState } from 'react'
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipContentProps,
} from 'recharts'
import type { Trend, TrendPoint } from '../../api/records'
import {
  LINE_COLOR,
  Marker,
  MarkerIcon,
  RANGE_FILL,
  STATUS,
  formatDate,
  formatValue,
  rangeText,
  toTime,
  type PointStatus,
} from './trendShared'

const DAY = 86_400_000

interface Row {
  x: number
  value: number | null
  /** [low, high] of this report's reference range, with an open end filled from the axis. */
  range: [number, number] | null
  point: TrendPoint | null
}

/** Round y-axis ticks (steps of 1, 2, 2.5 or 5 × 10^n, about five of them) covering
 *  the values and the reference ranges, with a little room above and below. */
function yTicks(points: TrendPoint[]): number[] {
  const all = points.flatMap((p) => [p.value, p.ref_low, p.ref_high]).filter((v): v is number => v != null)
  let lo = Math.min(...all)
  let hi = Math.max(...all)
  if (lo === hi) {
    lo -= Math.abs(lo) * 0.1 || 1
    hi += Math.abs(hi) * 0.1 || 1
  }
  const pad = (hi - lo) * 0.08
  const rough = (hi - lo + 2 * pad) / 5
  const magnitude = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough) ?? 10 * magnitude
  let start = Math.floor((lo - pad) / step) * step
  // Lab values are rarely negative; don't push the axis below zero for padding.
  if (start < 0 && lo >= 0) start = 0
  const end = Math.ceil((hi + pad) / step) * step
  const count = Math.round((end - start) / step)
  // Rounded so floating-point steps don't print as 0.30000000000000004.
  return Array.from({ length: count + 1 }, (_, i) => Number((start + i * step).toPrecision(10)))
}

function toRows(points: TrendPoint[], [yLo, yHi]: [number, number]): { rows: Row[]; xDomain: [number, number] } {
  const range = (p: TrendPoint): [number, number] | null =>
    p.ref_low == null && p.ref_high == null ? null : [p.ref_low ?? yLo, p.ref_high ?? yHi]
  const rows: Row[] = points.map((p) => ({ x: toTime(p.date), value: p.value, range: range(p), point: p }))
  const first = rows[0].x
  const last = rows[rows.length - 1].x
  const pad = Math.max((last - first) * 0.05, 15 * DAY)
  const xDomain: [number, number] = [first - pad, last + pad]
  // Carry the first and last ranges out to the plot's edges so every report's range is
  // visible; the band steps halfway between reports.
  return {
    rows: [
      { x: xDomain[0], value: null, range: rows[0].range, point: null },
      ...rows,
      { x: xDomain[1], value: null, range: rows[rows.length - 1].range, point: null },
    ],
    xDomain,
  }
}

function printedValue(p: TrendPoint, unit: string) {
  // Only worth showing when the report used a different unit or wording.
  const printed = [p.value_text, p.original_unit].filter(Boolean).join(' ')
  return printed && printed !== `${p.value_text} ${unit}` ? printed : null
}

function makeTooltip(unit: string) {
  return function TooltipBody({ active, payload }: TooltipContentProps) {
    const row = active ? (payload?.[0]?.payload as Row | undefined) : undefined
    const p = row?.point
    if (!p) return null
    const printed = printedValue(p, unit)
    return (
      <div className="max-w-64 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-md">
        <p className="mb-0.5 truncate font-semibold text-slate-800">{p.filename}</p>
        <p className="mb-1.5 text-slate-500">
          {p.dated ? `Tested ${formatDate(row.x)}` : `Saved ${formatDate(row.x)} (no test date on the report)`}
        </p>
        <p className="flex items-center gap-1.5">
          <MarkerIcon status={p.status} suspect={p.suspect} />
          <span className="text-base font-semibold tabular-nums text-slate-800">{formatValue(p.value)}</span>
          <span className="text-slate-600">{unit}</span>
          <span className="ml-1 text-slate-600">· {STATUS[p.status].label}</span>
        </p>
        {printed && <p className="text-slate-500">Printed as {printed}</p>}
        <p className="mt-1 text-slate-600">
          Reference range: <span className="tabular-nums">{rangeText(p)}</span>
        </p>
        {p.suspect && (
          <p className="mt-1 text-orange-700">This value is outside what's physically plausible. It may be misread.</p>
        )}
        <p className="mt-1.5 text-slate-500">Click to open this report</p>
      </div>
    )
  }
}

function Legend({ points }: { points: TrendPoint[] }) {
  const present = (Object.keys(STATUS) as PointStatus[]).filter((s) => points.some((p) => p.status === s))
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
      <li className="flex items-center gap-1.5">
        <span className="inline-block h-2.5 w-4 rounded-sm" style={{ background: RANGE_FILL, opacity: 0.15 }} />
        Reference range
      </li>
      {present.map((s) => (
        <li key={s} className="flex items-center gap-1.5">
          <MarkerIcon status={s} />
          {STATUS[s].label}
        </li>
      ))}
      {points.some((p) => p.suspect) && (
        <li className="flex items-center gap-1.5">
          <MarkerIcon status="unknown" suspect />
          Possibly misread
        </li>
      )}
    </ul>
  )
}

function TrendTable({ points, unit, onSelect }: { points: TrendPoint[]; unit: string; onSelect: (id: string) => void }) {
  const th = 'px-2 py-1.5 font-medium text-slate-500'
  const td = 'px-2 py-1.5 tabular-nums'
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200">
            <th className={th}>Date</th>
            <th className={`${th} text-right`}>Value ({unit})</th>
            <th className={th}>Status</th>
            <th className={`${th} text-right`}>Reference range</th>
            <th className={th}>Report</th>
          </tr>
        </thead>
        <tbody>
          {[...points].reverse().map((p) => (
            <tr key={p.record_id} className="border-b border-slate-100 last:border-0">
              <td className={`${td} whitespace-nowrap`}>
                {formatDate(toTime(p.date))}
                {!p.dated && <span className="text-slate-500"> (saved)</span>}
              </td>
              <td className={`${td} text-right font-semibold`}>
                {formatValue(p.value)}
                {p.suspect && <span title="Possibly misread"> ?</span>}
              </td>
              <td className="px-2 py-1.5">
                <span className="flex items-center gap-1.5">
                  <MarkerIcon status={p.status} suspect={p.suspect} />
                  {STATUS[p.status].label}
                </span>
              </td>
              <td className={`${td} text-right`}>{rangeText(p)}</td>
              <td className="max-w-[14rem] truncate px-2 py-1.5">
                <button
                  type="button"
                  className="text-(--primary) underline-offset-2 hover:underline"
                  title={p.filename}
                  onClick={() => onSelect(p.record_id)}
                >
                  {p.filename}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Biomarkers grouped by panel, in catalog order, for the picker. */
function groupByPanel(trends: Record<string, Trend>) {
  const groups = new Map<string, { name: string; order: number; items: string[] }>()
  const names = Object.keys(trends).sort((a, b) => trends[a].order - trends[b].order || a.localeCompare(b))
  for (const name of names) {
    const t = trends[name]
    const group = groups.get(t.panel) ?? { name: t.panel_name, order: t.order, items: [] }
    group.items.push(name)
    groups.set(t.panel, group)
  }
  // "Other" goes last whatever its members' order.
  return [...groups.entries()]
    .sort(([a, ga], [b, gb]) => Number(a === 'other') - Number(b === 'other') || ga.order - gb.order)
    .map(([, g]) => g)
}

/** The biomarker to show first: one measured most often, preferring one that has been
 *  out of range, then the earliest in the catalog. */
function defaultBiomarker(trends: Record<string, Trend>) {
  const flagged = (t: Trend) => t.points.filter((p) => p.status !== 'normal' && p.status !== 'unknown').length
  return Object.keys(trends).sort(
    (a, b) =>
      trends[b].points.length - trends[a].points.length ||
      flagged(trends[b]) - flagged(trends[a]) ||
      trends[a].order - trends[b].order,
  )[0]
}

export default function BiomarkerTrendChart({
  trends,
  onSelectReport,
  selected,
  onSelectBiomarker,
}: {
  trends: Record<string, Trend>
  onSelectReport: (recordId: string) => void
  /** The biomarker to show, when the parent controls it (e.g. from the sparkline grid). */
  selected?: string | null
  onSelectBiomarker?: (name: string) => void
}) {
  const [ownChoice, setOwnChoice] = useState<string | null>(null)
  const chosen = selected !== undefined ? selected : ownChoice
  const setChosen = onSelectBiomarker ?? setOwnChoice
  const [showTable, setShowTable] = useState(false)
  const name = chosen && trends[chosen] ? chosen : defaultBiomarker(trends)
  const trend = name ? trends[name] : undefined
  const groups = useMemo(() => groupByPanel(trends), [trends])

  const chart = useMemo(() => {
    if (!trend) return null
    const ticks = yTicks(trend.points)
    const y: [number, number] = [ticks[0], ticks[ticks.length - 1]]
    return { y, ticks, ...toRows(trend.points, y) }
  }, [trend])

  if (!name || !trend || !chart) return <p className="text-sm text-slate-500">No numeric results to chart yet.</p>

  const { points, unit } = trend
  const dates = [...new Set(chart.rows.filter((r) => r.point).map((r) => r.x))]
  // Dates that only come from a save date get an asterisk, as in the summary chart.
  const undated = new Set(chart.rows.filter((r) => r.point && !r.point.dated).map((r) => r.x))
  const xLabel = (t: number) => (undated.has(t) ? `${formatDate(t)}*` : formatDate(t))
  const latest = points[points.length - 1]
  const Tip = makeTooltip(unit)

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <label className="flex flex-col gap-1 text-xs font-medium text-slate-500">
          Biomarker
          <select
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-sm text-slate-800 focus:border-(--primary) focus:outline-none"
            value={name}
            onChange={(e) => setChosen(e.target.value)}
          >
            {groups.map((g) => (
              <optgroup key={g.name} label={g.name}>
                {g.items.map((n) => (
                  <option key={n} value={n}>
                    {n} ({trends[n].points.length})
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <p className="text-sm text-slate-600">
          Latest: <span className="font-semibold tabular-nums text-slate-800">{formatValue(latest.value)}</span> {unit} ·{' '}
          {STATUS[latest.status].label}
        </p>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Legend points={points} />
        <button
          type="button"
          className="text-xs font-medium text-(--primary) underline-offset-2 hover:underline"
          onClick={() => setShowTable((v) => !v)}
        >
          {showTable ? 'Show chart' : 'Show as table'}
        </button>
      </div>

      {showTable ? (
        <TrendTable points={points} unit={unit} onSelect={onSelectReport} />
      ) : (
        <div
          className="h-72 w-full"
          role="img"
          aria-label={`${name} in ${unit} on ${points.length} saved ${points.length === 1 ? 'report' : 'reports'}, with each report's reference range shaded.`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={chart.rows} margin={{ top: 12, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--color-slate-200)" strokeWidth={1} />
              <XAxis
                dataKey="x"
                type="number"
                scale="time"
                domain={chart.xDomain}
                ticks={dates.length <= 6 ? dates : undefined}
                tickCount={6}
                tickFormatter={xLabel}
                tick={{ fontSize: 12, fill: 'var(--color-slate-500)' }}
                tickLine={false}
                axisLine={{ stroke: 'var(--color-slate-300)' }}
              />
              <YAxis
                domain={chart.y}
                ticks={chart.ticks}
                allowDataOverflow
                tickFormatter={formatValue}
                tick={{ fontSize: 12, fill: 'var(--color-slate-500)' }}
                tickLine={false}
                axisLine={false}
                width={56}
                label={{ value: unit, angle: -90, position: 'insideLeft', offset: 8, fontSize: 12, fill: 'var(--color-slate-500)' }}
              />
              <Tooltip content={Tip} cursor={{ stroke: 'var(--color-slate-300)', strokeWidth: 1 }} />
              <Area
                dataKey="range"
                type="step"
                fill={RANGE_FILL}
                fillOpacity={0.12}
                stroke="none"
                activeDot={false}
                isAnimationActive={false}
              />
              <Line
                dataKey="value"
                type="linear"
                stroke={LINE_COLOR}
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
                activeDot={false}
                isAnimationActive={false}
                dot={(props: { cx?: number; cy?: number; index?: number; payload?: Row }) => {
                  const p = props.payload?.point
                  if (!p || props.cx == null || props.cy == null) return <g key={props.index} />
                  return (
                    <g
                      key={props.index}
                      transform={`translate(${props.cx},${props.cy})`}
                      className="cursor-pointer"
                      onClick={() => onSelectReport(p.record_id)}
                    >
                      {/* A larger invisible hit target than the mark. */}
                      <circle r={12} fill="transparent" />
                      <Marker status={p.status} suspect={p.suspect} />
                    </g>
                  )
                }}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      )}

      {points.some((p) => !p.dated) && !showTable && (
        <p className="text-xs text-slate-500">
          * No clear test date on the report; placed by the date it was saved.
        </p>
      )}
      {points.length === 1 && (
        <p className="text-xs text-slate-500">Only one saved report has {name}. Save more to see a trend.</p>
      )}
    </div>
  )
}
