// "What changed": one small card per biomarker measured on at least two saved reports,
// with its latest value and status, the change since the report before, and a sparkline.
// Clicking a card opens that biomarker in the trend chart.

import { useState } from 'react'
import type { Trend, TrendPoint } from '../../api/records'
import { LINE_COLOR, Marker, MarkerIcon, RANGE_FILL, STATUS, formatDate, formatValue, toTime } from './trendShared'

const WIDTH = 96
const HEIGHT = 36
const PAD = 5 // room for the end marker
const INITIAL = 8 // cards shown before "Show all"

interface Card {
  name: string
  trend: Trend
  latest: TrendPoint
  previous: TrendPoint
  change: number
  /** Change as a fraction of the previous value; null when that was 0. */
  relative: number | null
  flagged: boolean
}

function toCards(trends: Record<string, Trend>): Card[] {
  return Object.entries(trends)
    .filter(([, t]) => t.points.length >= 2)
    .map(([name, trend]) => {
      const latest = trend.points[trend.points.length - 1]
      const previous = trend.points[trend.points.length - 2]
      const change = latest.value - previous.value
      return {
        name,
        trend,
        latest,
        previous,
        change,
        relative: previous.value === 0 ? null : change / Math.abs(previous.value),
        flagged: latest.status !== 'normal' && latest.status !== 'unknown',
      }
    })
    // Out of range now first, then the biggest moves, then catalog order.
    .sort(
      (a, b) =>
        Number(b.flagged) - Number(a.flagged) ||
        Math.abs(b.relative ?? 0) - Math.abs(a.relative ?? 0) ||
        a.trend.order - b.trend.order,
    )
}

function changeText(card: Card) {
  // Rounded the way the values are shown, so 14.70 -> 14.70 doesn't read as a change.
  if (formatValue(card.latest.value) === formatValue(card.previous.value)) return 'No change'
  const arrow = card.change > 0 ? '↑' : '↓'
  const pct = card.relative == null ? '' : ` (${card.change > 0 ? '+' : '−'}${Math.abs(card.relative * 100).toFixed(Math.abs(card.relative) < 0.1 ? 1 : 0)}%)`
  return `${arrow} ${formatValue(Math.abs(card.change))}${pct}`
}

function Sparkline({ points }: { points: TrendPoint[] }) {
  const xs = points.map((p) => toTime(p.date))
  const all = points.flatMap((p) => [p.value, p.ref_low, p.ref_high]).filter((v): v is number => v != null)
  let lo = Math.min(...all)
  let hi = Math.max(...all)
  if (lo === hi) {
    lo -= 1
    hi += 1
  }
  const x0 = xs[0]
  const xSpan = xs[xs.length - 1] - x0 || 1
  const x = (t: number) => PAD + ((t - x0) / xSpan) * (WIDTH - 2 * PAD)
  const y = (v: number) => PAD + (1 - (v - lo) / (hi - lo)) * (HEIGHT - 2 * PAD)

  // Each report's range covers the stretch halfway to its neighbors.
  const bands = points.map((p, i) => {
    if (p.ref_low == null && p.ref_high == null) return null
    const left = i === 0 ? 0 : (x(xs[i - 1]) + x(xs[i])) / 2
    const right = i === points.length - 1 ? WIDTH : (x(xs[i]) + x(xs[i + 1])) / 2
    const top = p.ref_high == null ? 0 : y(p.ref_high)
    const bottom = p.ref_low == null ? HEIGHT : y(p.ref_low)
    return { left, right, top, bottom }
  })
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(xs[i]).toFixed(1)} ${y(p.value).toFixed(1)}`).join(' ')
  const last = points[points.length - 1]

  return (
    <svg width={WIDTH} height={HEIGHT} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} aria-hidden="true" className="overflow-visible">
      {bands.map(
        (b, i) =>
          b && (
            <rect
              key={i}
              x={b.left}
              y={b.top}
              width={Math.max(0, b.right - b.left)}
              height={Math.max(0, b.bottom - b.top)}
              fill={RANGE_FILL}
              fillOpacity={0.12}
            />
          ),
      )}
      <path d={path} fill="none" stroke={LINE_COLOR} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
      <g transform={`translate(${x(xs[xs.length - 1])},${y(last.value)})`}>
        <Marker status={last.status} suspect={last.suspect} size={3.5} />
      </g>
    </svg>
  )
}

function SparkCard({ card, active, onSelect }: { card: Card; active: boolean; onSelect: () => void }) {
  const { name, trend, latest, previous } = card
  const since = `${formatDate(toTime(previous.date))}${previous.dated ? '' : ' (saved)'}`
  const status = STATUS[latest.status].label
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={active}
      aria-label={`${name}: ${formatValue(latest.value)} ${trend.unit}, ${status}. ${changeText(card)} since ${since}. Show trend.`}
      className={`flex flex-col gap-1.5 rounded-lg border bg-white p-3 text-left transition-colors hover:border-(--primary) ${
        active ? 'border-(--primary) ring-1 ring-(--primary)' : 'border-slate-200'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <span className="min-w-0 truncate text-xs font-medium text-slate-600" title={name}>
          {name}
        </span>
        <span className="flex shrink-0 items-center gap-1 text-xs text-slate-600">
          <MarkerIcon status={latest.status} suspect={latest.suspect} />
          {status}
        </span>
      </div>
      <div className="flex items-center justify-between gap-2">
        <p className="min-w-0 leading-tight">
          <span className="text-lg font-bold tabular-nums text-slate-800">{formatValue(latest.value)}</span>{' '}
          <span className="text-xs text-slate-500">{trend.unit}</span>
          {latest.suspect && (
            <span className="ml-1 text-xs text-orange-700" title="Outside what's physically plausible; may be misread">
              ?
            </span>
          )}
        </p>
        <Sparkline points={trend.points} />
      </div>
      <p className="truncate text-xs text-slate-500" title={`${changeText(card)} since ${since}`}>
        <span className="font-medium tabular-nums text-slate-700">{changeText(card)}</span> since {since}
      </p>
    </button>
  )
}

export default function SparklineGrid({
  trends,
  selected,
  onSelect,
}: {
  trends: Record<string, Trend>
  selected: string | null
  onSelect: (name: string) => void
}) {
  const [showAll, setShowAll] = useState(false)
  const cards = toCards(trends)
  if (cards.length === 0) {
    return (
      <p className="text-sm text-slate-500">
        Save another report with the same tests to see what changed between them.
      </p>
    )
  }
  const shown = showAll ? cards : cards.slice(0, INITIAL)
  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {shown.map((c) => (
          <SparkCard key={c.name} card={c} active={c.name === selected} onSelect={() => onSelect(c.name)} />
        ))}
      </div>
      {cards.length > INITIAL && (
        <button
          type="button"
          className="self-start text-xs font-medium text-(--primary) underline-offset-2 hover:underline"
          onClick={() => setShowAll((v) => !v)}
        >
          {showAll ? 'Show fewer' : `Show all ${cards.length}`}
        </button>
      )}
    </div>
  )
}
