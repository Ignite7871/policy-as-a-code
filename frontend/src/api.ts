import { ownKeyHeaders } from './ownKeys'
import { accessToken } from './session'

// Thin client for the FastAPI backend. In dev, Vite proxies /api to localhost:8000.
// On Vercel, VITE_API_BASE is the backend's address (e.g. https://<service>.onrender.com);
// when the backend serves this app itself (Docker, start.ps1) it is empty and calls stay same-origin.
const BASE = ((import.meta.env.VITE_API_BASE as string | undefined) ?? '').replace(/\/+$/, '')
/** Where the API lives ('' = same server as this page). */
export const API_BASE = BASE

export type Decision = 'PASS' | 'FLAG' | 'BLOCK'

export interface Gate {
  gate: string
  passed: boolean
  summary: string
  problems: string[]
  warnings: string[]
  details: Record<string, unknown>
}

export interface Element {
  id: string
  label: string
  field_aliases: string[]
  entity_types: string[]
  scope: 'any' | 'free_text'
  min_distinct: number
}

export interface Rule {
  rule_id: string
  category: string
  title: string
  all_of: string[][]
  decision: Decision
  remediation: string
  qualifier: string
  source_text: string
}

export interface PolicyIR {
  policy_id: string
  policy_name: string
  version: string
  decision_priority: string[]
  default_decision: string
  exception_decision: string
  elements: Element[]
  rules: Rule[]
  ignored_ids: string[]
}

export interface Policy {
  id: string
  filename: string
  policy_code: string | null
  name: string | null
  version: number | null
  status: 'processing' | 'published' | 'failed'
  progress: number
  message: string
  error: string | null
  created_at: string
  published_at: string | null
  rule_count: number | null
  llm: string | null
  active: boolean
  ir?: PolicyIR | null
  gates?: Gate[] | null
  verification?: Verification
}

export interface Verification {
  gate3_method: string
  current: boolean
  note: string
  judgements: string[]
}

export interface Counts {
  total: number
  PASS: number
  FLAG: number
  BLOCK: number
  EXCEPTION: number
  remediated: number
  removed: number
  approved_rows: number
  by_rule: Record<string, number>
}

export interface ColumnInfo {
  name: string
  dtype: string
  free_text: boolean
  is_id: boolean
  inferred_types: string[]
  elements: Record<string, string>
}

export interface Run {
  id: string
  seq: number
  policy_id: string
  dataset_name: string
  filename: string
  status: 'queued' | 'running' | 'done' | 'failed'
  progress: number
  message: string
  error: string | null
  created_at: string
  finished_at: string | null
  total_rows: number | null
  counts: Counts | null
  duration_s: number | null
  profile?: { id_column: string | null; columns: ColumnInfo[] } | null
  policy?: { id: string; policy_code: string; name: string; version: number; rule_count: number }
  policy_code?: string
  policy_name?: string
  policy_version?: number
}

export interface RecordItem {
  row: number
  record_id: string
  initial_decision: Decision
  decision: string
  triggered: string[]
  remediation_status: string
}

export interface Explanation {
  rule_id: string
  title: string
  category: string
  decision: Decision
  qualifier: string
  source_text: string
  evidence: string[][]
}

export interface RecordDetail extends RecordItem {
  remediation_methods: string
  exception_ref: string | null
  explanation: Explanation[]
  data: Record<string, string | null>
  remediated: Record<string, string | null> | null
}

export interface ExceptionEntry {
  id: string
  record_id: string
  rule_ids: string[]
  expires_on: string
  approval_ref: string
  note: string
  created_at: string
}

export interface AuditEntry {
  seq: number
  ts: string
  event: string
  policy_id: string | null
  run_id: string | null
  details: Record<string, unknown>
}

export interface Health {
  ok: boolean
  llm_provider: string
  llm_model: string
  llm_models: string[]
  llm_exhausted_today: string[]
  llm_configured: boolean
  ner_enabled: boolean
  version?: string
  database?: string
  file_storage?: string
  auth?: string
}

/** Every API call this page makes, for the live call log on the "How it works" page. */
export interface ApiCall {
  id: number
  at: number
  method: string
  path: string
  status: number
  ms: number
  bytes: number
}
const callListeners = new Set<(c: ApiCall) => void>()
let callSeq = 0
export function onApiCall(fn: (c: ApiCall) => void): () => void {
  callListeners.add(fn)
  return () => {
    callListeners.delete(fn)
  }
}
function report(method: string, path: string, status: number, t0: number, bytes: number) {
  const c: ApiCall = { id: ++callSeq, at: Date.now(), method, path, status, ms: Math.round(performance.now() - t0), bytes }
  callListeners.forEach((fn) => fn(c))
}

async function send(path: string, init?: RequestInit): Promise<{ r: Response; body: Blob }> {
  const method = (init?.method ?? 'GET').toUpperCase()
  const t0 = performance.now()
  let r: Response
  try {
    const token = await accessToken()
    const headers = new Headers(init?.headers)
    if (token) headers.set('Authorization', `Bearer ${token}`)
    r = await fetch(BASE + path, { ...init, headers })
  } catch (e) {
    report(method, path, 0, t0, 0)
    throw e
  }
  const body = await r.blob()
  report(method, path, r.status, t0, body.size)
  return { r, body }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const { r, body } = await send(path, init)
  const text = await body.text()
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      const j = JSON.parse(text)
      if (j?.detail) msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch {
      /* not JSON */
    }
    throw new Error(msg)
  }
  return JSON.parse(text) as T
}

export const api = {
  health: () => req<Health>('/api/health'),
  policies: () => req<Policy[]>('/api/policies'),
  policy: (id: string) => req<Policy>(`/api/policies/${id}`),
  uploadPolicy: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<Policy>('/api/policies', { method: 'POST', body: fd, headers: ownKeyHeaders() })
  },
  runs: () => req<Run[]>('/api/runs'),
  run: (id: string) => req<Run>(`/api/runs/${id}`),
  startRun: (policyId: string, file: File, name: string) => {
    const fd = new FormData()
    fd.append('policy_id', policyId)
    fd.append('file', file)
    fd.append('dataset_name', name)
    return req<Run>('/api/runs', { method: 'POST', body: fd })
  },
  records: (id: string, params: Record<string, string | number | undefined>) => {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') q.set(k, String(v))
    return req<{ total: number; items: RecordItem[] }>(`/api/runs/${id}/records?${q}`)
  },
  record: (id: string, row: number) => req<RecordDetail>(`/api/runs/${id}/records/${row}`),
  /** Files that belong to this workspace need the sign-in token, so they are fetched and then saved. */
  downloadRunFile: (id: string, name: string) => saveFile(`/api/runs/${id}/download/${name}`, name),
  downloadPolicySource: (id: string) => saveFile(`/api/policies/${id}/source`, `policy-${id}`),
  examples: () => req<ExamplePolicy[]>('/api/examples'),
  exampleUrl: (key: string) => `${BASE}/api/examples/${key}.pdf`,
  addExample: (key: string) => req<Policy>(`/api/examples/${key}`, { method: 'POST' }),
  samples: () => req<SampleDataset[]>('/api/samples'),
  sampleUrl: (name: string) => `${BASE}/api/samples/${name}.csv`,
  exceptions: () => req<ExceptionEntry[]>('/api/exceptions'),
  addException: (e: Omit<ExceptionEntry, 'id' | 'created_at'>) =>
    req<ExceptionEntry>('/api/exceptions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(e),
    }),
  importExceptions: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<{ imported: number }>('/api/exceptions/import', { method: 'POST', body: fd })
  },
  deleteException: (id: string) => req<{ ok: boolean }>(`/api/exceptions/${id}`, { method: 'DELETE' }),
  audit: (limit = 300) => req<AuditEntry[]>(`/api/audit?limit=${limit}`),
  system: () => req<SystemInfo>('/api/system'),
  runFiles: (id: string) => req<StoredFiles>(`/api/runs/${id}/files`),
  policyFiles: (id: string) => req<StoredFiles>(`/api/policies/${id}/files`),
  /** Any GET endpoint, returned as parsed JSON (the "Try an endpoint" panel). */
  raw: (path: string) => req<unknown>(path),
  sampleFile: async (name: string) => {
    const { r, body } = await send(`/api/samples/${name}.csv`)
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
    return new File([body], `${name}.csv`, { type: 'text/csv' })
  },
}

/** Fetch a file with the session token and hand it to the browser to save. */
async function saveFile(path: string, fallbackName: string): Promise<void> {
  const { r, body } = await send(path)
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
  const cd = r.headers.get('content-disposition') ?? ''
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd)
  const name = m ? decodeURIComponent(m[1]) : fallbackName
  const url = URL.createObjectURL(body)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

export interface ExamplePolicy {
  key: string
  title: string
  style: string
  filename: string
  url: string
}

export interface SystemInfo {
  database: string
  file_storage: string
  bucket: string | null
  storage_check: { ok: boolean | null; error: string | null }
  worker_threads: number
  tables: Record<'policies' | 'runs' | 'exceptions' | 'audit', number>
  last_audit_seq: number
  active: { policies_compiling: number; scans_running: number }
}

export interface StoredFiles {
  prefix: string
  bucket: string | null
  bucket_error: string | null
  files: { name: string; local_bytes: number | null; bucket_bytes: number | null }[]
}

export interface SampleDataset {
  name: string
  title: string
  source: string
  licence: string
  notes: string
  rows: number
  url: string
}
