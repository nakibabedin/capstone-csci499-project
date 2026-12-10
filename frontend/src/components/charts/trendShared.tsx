// Status markers, colors and formatting shared by the biomarker trend chart and the
// sparkline grid, so a status looks the same everywhere on the dashboard.

import type { TrendPoint } from '../../api/records'

export type PointStatus = TrendPoint['status']

// Same colors as the status pills (components/status.tsx). Shape repeats the status
// (▲ high, ▼ low, ◆ abnormal) so it never relies on color alone.
export const STATUS: Record<PointStatus, { label: string; color: string; shape: 'circle' | 'up' | 'down' | 'diamond' }> = {
  normal: { label: 'In range', color: 'var(--color-green-700)', shape: 'circle' }, // green-700
  HIGH: { label: 'High', color: 'var(--color-orange-700)', shape: 'up' }, // orange-700
  LOW: { label: 'Low', color: 'var(--color-blue-700)', shape: 'down' }, // blue-700
  ABNORMAL: { label: 'Abnormal', color: 'var(--color-red-700)', shape: 'diamond' }, // red-700
  unknown: { label: 'No range', color: 'var(--color-slate-500)', shape: 'circle' }, // slate-500
}
export const LINE_COLOR = 'var(--color-slate-600)' // slate-600
export const RANGE_FILL = 'var(--color-green-700)'
export const SURFACE = 'var(--surface)'

export function toTime(iso: string) {
  // A YYYY-MM-DD date is a calendar day; use local midnight, not UTC.
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).getTime()
}

export function formatDate(t: number) {
  return new Date(t).toLocaleDateString(undefined, { dateStyle: 'medium' })
}

export function formatValue(v: number) {
  return Number(v.toPrecision(4)).toLocaleString()
}

export function Marker({ status, suspect, size = 5 }: { status: PointStatus; suspect: boolean; size?: number }) {
  const { color, shape } = STATUS[status]
  const fill = suspect ? SURFACE : color
  const common = { fill, stroke: suspect ? color : SURFACE, strokeWidth: 2 }
  const s = size
  if (shape === 'up') return <path d={`M0 ${-s * 1.25} L${s * 1.15} ${s * 0.8} L${-s * 1.15} ${s * 0.8} Z`} {...common} />
  if (shape === 'down') return <path d={`M0 ${s * 1.25} L${s * 1.15} ${-s * 0.8} L${-s * 1.15} ${-s * 0.8} Z`} {...common} />
  if (shape === 'diamond') return <path d={`M0 ${-s * 1.3} L${s * 1.3} 0 L0 ${s * 1.3} L${-s * 1.3} 0 Z`} {...common} />
  return <circle r={s} {...common} />
}

export function MarkerIcon({ status, suspect = false }: { status: PointStatus; suspect?: boolean }) {
  return (
    <svg width="14" height="14" viewBox="-7 -7 14 14" aria-hidden="true" className="shrink-0">
      <Marker status={status} suspect={suspect} size={4} />
    </svg>
  )
}

export function rangeText(p: TrendPoint) {
  if (p.ref_low != null && p.ref_high != null) return `${formatValue(p.ref_low)}–${formatValue(p.ref_high)}`
  if (p.ref_low != null) return `≥ ${formatValue(p.ref_low)}`
  if (p.ref_high != null) return `≤ ${formatValue(p.ref_high)}`
  return 'None on report'
}
