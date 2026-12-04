// Reports saved to the user's dashboard; see backend/records.py.

import { authHeaders } from './supabase'
import type { ModelOutput, PanelAnalysis, ParsedDocument, Patient, ReportDate } from './reports'
import type { LabResult, Panel } from '../components/BiomarkerEditor'

export interface SavedReport {
  id: string
  upload_id: string
  original_filename: string
  /** YYYY-MM-DD when known. */
  test_date: string | null
  report_date: ReportDate | null
  num_pages: number
  status: string
  /** When it was saved (ISO timestamp). */
  created_at: string
  summary: { tests: number; in_range: number; out_of_range: number; no_range: number }
  panels: Pick<Panel, 'id' | 'name' | 'status'>[]
  /** Every formula or model that produced a value, for charting across reports.
   *  Missing on reports saved before models were stored. */
  model_values?: ModelValue[]
}

/** One model's value on a saved report; `panel` is null for whole-report models (PhenoAge). */
export interface ModelValue {
  name: string
  value: number
  unit: string | null
  band: 'low' | 'intermediate' | 'high' | null
  panel: string | null
  model_version: string | null
}

export interface SavedReportDetail extends SavedReport {
  document: ParsedDocument
  /** The results after the user reviewed and corrected them, if they did. */
  confirmed_results: LabResult[] | null
  confirmed_analyses: PanelAnalysis[] | null
  /** Whole-report models such as biological age (missing on older saves). */
  confirmed_overall?: ModelOutput[] | null
  /** Age, sex, height, weight and BMI the analyses used (missing on older saves). */
  patient?: (Patient & { bmi: number | null }) | null
}

/** One report's value for a biomarker, in the biomarker's canonical unit. */
export interface TrendPoint {
  /** YYYY-MM-DD: the test date, or the save date when `dated` is false. */
  date: string
  dated: boolean
  value: number
  /** That report's reference range, converted to the canonical unit. */
  ref_low: number | null
  ref_high: number | null
  status: 'HIGH' | 'LOW' | 'ABNORMAL' | 'normal' | 'unknown'
  /** Physiologically implausible, likely a parsing mistake. */
  suspect: boolean
  /** As printed on the report. */
  value_text: string | null
  original_unit: string | null
  record_id: string
  filename: string
  created_at: string
}

export interface Trend {
  unit: string
  /** Panel id for grouping, or "other". */
  panel: string
  panel_name: string
  /** Position in the biomarker catalog, for a stable order. */
  order: number
  /** Oldest first. */
  points: TrendPoint[]
}

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const res = await fetch(`/api${path}`, { ...init, headers: await authHeaders(init.headers) })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.error ?? `Request failed: ${res.status}`)
  }
  return res
}

/** Saves an uploaded report to the signed-in user's dashboard. Pass `results` when the
 *  user has reviewed and corrected them, and `patient` so age-, sex- and BMI-based models
 *  can be saved with it. Saving the same upload again returns the existing record. */
export async function saveReport(
  uploadId: string,
  filename: string,
  results?: LabResult[],
  patient?: Patient,
): Promise<SavedReport> {
  const res = await call('/records', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ upload_id: uploadId, filename, results, patient }),
  })
  const { record } = await res.json()
  return record
}

export async function listReports(): Promise<SavedReport[]> {
  const { records } = await (await call('/records')).json()
  return records
}

/** Every numeric biomarker across the user's saved reports, keyed by canonical name. */
export async function getTrends(): Promise<Record<string, Trend>> {
  const { trends } = await (await call('/records/trends')).json()
  return trends
}

export async function getReport(id: string): Promise<SavedReportDetail> {
  const { record } = await (await call(`/records/${id}`)).json()
  return record
}

export async function deleteReport(id: string): Promise<void> {
  await call(`/records/${id}`, { method: 'DELETE' })
}

/** The original PDF. Fetched with the login token, so it can't be a plain link. */
export async function getReportPdf(id: string): Promise<Blob> {
  return (await call(`/records/${id}/pdf`)).blob()
}
