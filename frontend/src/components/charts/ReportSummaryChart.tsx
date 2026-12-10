// How many results were in range, out of range or without a range on each saved report,
// oldest report on the left. Uses the `summary` counts GET /api/records already returns.

import { useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Rectangle,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type BarShapeProps,
  type TooltipContentProps,
} from 'recharts'
import type { SavedReport } from '../../api/records'

type Key = 'out_of_range' | 'no_range' | 'in_range'

// Bottom to top. Out of range sits on the baseline so it's easiest to compare across
// reports. "No range" sits between green and orange because red-green colorblind
// readers can barely tell those two apart; the gray between them helps.
const SERIES: { key: Key; label: string; color: string }[] = [
  { key: 'out_of_range', label: 'Out of range', color: 'var(--color-orange-700)' }, // orange-700, as on the report cards
  { key: 'no_range', label: 'No range', color: 'var(--color-slate-400)' }, // slate-400
  { key: 'in_range', label: 'In range', color: 'var(--color-green-700)' }, // green-700
]

const GAP = 2 // px of surface between stacked segments
const BAR_WIDTH = 24

interface Row {
  id: string
  filename: string
  /** Shown under the bar: the test date, else the save date. */
  dateLabel: string
  /** True when the report has no test date and the save date is used instead. */
  undated: boolean
  tests: number
  out_of_range: number
  no_range: number
  in_range: number
  /** The highest segment with a value, which gets the rounded top. */
  top: Key | null
  /** The lowest segment with a value, which sits on the baseline with no gap below. */
  bottom: Key | null
}

function toDate(iso: string) {
  // A YYYY-MM-DD test date is a calendar day; parse it as local time, not UTC midnight.
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
    const [y, m, d] = iso.split('-').map(Number)
    return new Date(y, m - 1, d)
  }
  return new Date(iso)
}

function toRows(reports: SavedReport[]): Row[] {
  return reports
    .map((r) => ({ r, when: toDate(r.test_date ?? r.created_at) }))
    .sort((a, b) => a.when.getTime() - b.when.getTime())
    .map(({ r, when }) => {
      const present = SERIES.filter((s) => r.summary[s.key] > 0).map((s) => s.key)
      return {
        id: r.id,
        filename: r.original_filename,
        dateLabel: when.toLocaleDateString(undefined, { dateStyle: 'medium' }),
        undated: r.test_date === null,
        tests: r.summary.tests,
        out_of_range: r.summary.out_of_range,
        no_range: r.summary.no_range,
        in_range: r.summary.in_range,
        top: present.at(-1) ?? null,
        bottom: present[0] ?? null,
      }
    })
}

/** 0 up to at least `max` in steps of 1, 2, 5, 10, 20, 50… (at most about five ticks). */
function roundTicks(max: number) {
  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500].find((s) => max / s <= 5) ?? 1000
  const top = Math.max(step, Math.ceil(max / step) * step)
  return Array.from({ length: top / step + 1 }, (_, i) => i * step)
}

/** A stacked segment with a 2px surface gap below it (unless it's on the baseline) and
 *  rounded corners only on the top of the stack. */
function segmentShape(key: Key) {
  return function Segment(props: BarShapeProps) {
    const row = props.payload as Row
    const { x, y, width } = props
    let height = props.height ?? 0
    if (!height || height <= 0) return <g />
    if (row.bottom !== key) height = Math.max(0, height - GAP)
    return (
      <Rectangle
        x={x}
        y={y}
        width={width}
        height={height}
        fill={props.fill}
        radius={row.top === key ? [4, 4, 0, 0] : 0}
      />
    )
  }
}

function TooltipBody({ active, payload }: TooltipContentProps) {
  const row = active ? (payload?.[0]?.payload as Row | undefined) : undefined
  if (!row) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-md">
      <p className="mb-0.5 font-semibold text-slate-800">{row.filename}</p>
      <p className="mb-1.5 text-slate-500">
        {row.undated ? `Saved ${row.dateLabel} (no test date on the report)` : `Tested ${row.dateLabel}`}
      </p>
      <dl className="grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5">
        {[...SERIES].reverse().map((s) => (
          <div key={s.key} className="contents">
            <dt className="flex items-center gap-1.5 text-slate-600">
              <span className="inline-block size-2.5 rounded-sm" style={{ background: s.color }} />
              {s.label}
            </dt>
            <dd className="text-right font-semibold tabular-nums text-slate-800">{row[s.key]}</dd>
          </div>
        ))}
        <dt className="text-slate-600">Total tests</dt>
        <dd className="text-right font-semibold tabular-nums text-slate-800">{row.tests}</dd>
      </dl>
    </div>
  )
}

function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
      {[...SERIES].reverse().map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className="inline-block size-2.5 rounded-sm" style={{ background: s.color }} />
          {s.label}
        </li>
      ))}
    </ul>
  )
}

function SummaryTable({ rows }: { rows: Row[] }) {
  const th = 'px-2 py-1.5 font-medium text-slate-500'
  const td = 'px-2 py-1.5 tabular-nums'
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200">
            <th className={th}>Date</th>
            <th className={th}>Report</th>
            {[...SERIES].reverse().map((s) => (
              <th key={s.key} className={`${th} text-right`}>
                {s.label}
              </th>
            ))}
            <th className={`${th} text-right`}>Tests</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-b border-slate-100 last:border-0">
              <td className={`${td} whitespace-nowrap`}>
                {r.dateLabel}
                {r.undated && <span className="text-slate-500"> (saved)</span>}
              </td>
              <td className="max-w-[16rem] truncate px-2 py-1.5" title={r.filename}>
                {r.filename}
              </td>
              {[...SERIES].reverse().map((s) => (
                <td key={s.key} className={`${td} text-right`}>
                  {r[s.key]}
                </td>
              ))}
              <td className={`${td} text-right`}>{r.tests}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function ReportSummaryChart({ reports }: { reports: SavedReport[] }) {
  const [showTable, setShowTable] = useState(false)
  const rows = toRows(reports)
  const labels = new Map(rows.map((r) => [r.id, r.undated ? `${r.dateLabel}*` : r.dateLabel]))
  const anyUndated = rows.some((r) => r.undated)
  const yTicks = roundTicks(Math.max(0, ...rows.map((r) => r.tests)))

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Legend />
        <button
          type="button"
          className="text-xs font-medium text-(--primary) underline-offset-2 hover:underline"
          onClick={() => setShowTable((v) => !v)}
        >
          {showTable ? 'Show chart' : 'Show as table'}
        </button>
      </div>

      {showTable ? (
        <SummaryTable rows={rows} />
      ) : (
        <div
          className="h-64 w-full"
          role="img"
          aria-label={`Results in range, out of range and without a range on ${rows.length} saved reports, oldest first.`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
              <CartesianGrid vertical={false} stroke="var(--color-slate-200)" strokeWidth={1} />
              <XAxis
                dataKey="id"
                tickFormatter={(id: string) => labels.get(id) ?? ''}
                tick={{ fontSize: 12, fill: 'var(--color-slate-500)' }}
                tickLine={false}
                axisLine={{ stroke: 'var(--color-slate-300)' }}
                interval="preserveStartEnd"
              />
              <YAxis
                ticks={yTicks}
                domain={[0, yTicks.at(-1) ?? 'auto']}
                tick={{ fontSize: 12, fill: 'var(--color-slate-500)' }}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip content={TooltipBody} cursor={{ fill: 'var(--color-slate-100)' }} />
              {SERIES.map((s) => (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  stackId="summary"
                  fill={s.color}
                  maxBarSize={BAR_WIDTH}
                  shape={segmentShape(s.key)}
                  isAnimationActive={false}
                />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      {anyUndated && !showTable && (
        <p className="text-xs text-slate-500">* No test date on the report; placed by the date it was saved.</p>
      )}
    </div>
  )
}
