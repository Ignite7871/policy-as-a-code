import { useEffect, useRef, useState } from 'react'
import { API_BASE, api, onApiCall, type ApiCall, type AuditEntry, type Policy, type Run, type StoredFiles } from '../api'
import { DecisionChip, ErrorBox, Progress, fmt, useLoad } from '../ui'

/* A live view of the running system: every number here comes from the server as you watch. */

// ---------------------------------------------------------------- pipeline stages
const SCAN_STAGES = ['Uploaded', 'Read + profile', 'Detect + decide', 'Exceptions', 'Remediate', 'Write outputs', 'Save to storage', 'Done']
const POLICY_STAGES = ['Uploaded', 'Read document', 'Extract ×3 + vote', 'Gate 3 check', 'Gate 4 tests', 'Published']

function scanStage(r: Run): number {
  const m = r.message ?? ''
  if (r.status === 'done') return 7
  if (m.startsWith('Saving results')) return 6
  if (m.startsWith('Writing')) return 5
  if (m.startsWith('Remediating')) return 4
  if (m.startsWith('Checking exception')) return 3
  if (m.startsWith('Scanning rows')) return 2
  if (m.startsWith('Reading')) return 1
  return 0
}

function policyStage(p: Policy): number {
  const m = p.message ?? ''
  if (p.status === 'published') return 5
  if (m.startsWith('Gate 4') || m.startsWith('All gates')) return 4
  if (m.startsWith('Gate 3')) return 3
  if (m.startsWith('Extracting')) return 2
  if (m.startsWith('Reading')) return 1
  return 0
}

function Stages({ stages, at, failed }: { stages: string[]; at: number; failed: boolean }) {
  return (
    <ol className="hw-stages">
      {stages.map((s, i) => (
        <li key={s} className={i < at || (i === at && i === stages.length - 1) ? 'done' : i === at ? (failed ? 'fail' : 'now') : ''}>
          <span>{i + 1}</span>
          {s}
        </li>
      ))}
    </ol>
  )
}

function ScanTracker({ run }: { run: Run }) {
  const failed = run.status === 'failed'
  return (
    <div className="hw-job">
      <div className="row">
        <b>Scan · {run.dataset_name}</b>
        <span className="sub">{run.policy_code ?? run.policy?.policy_code}</span>
        <span className="spacer" />
        <a href={`#/runs/${run.id}`}>Open results</a>
      </div>
      <Stages stages={SCAN_STAGES} at={scanStage(run)} failed={failed} />
      <Progress value={run.progress} />
      <div className="sub mono">{failed ? run.error : run.message}</div>
    </div>
  )
}

function PolicyTracker({ p }: { p: Policy }) {
  const failed = p.status === 'failed'
  return (
    <div className="hw-job">
      <div className="row">
        <b>Policy · {p.name ?? p.filename}</b>
        <span className="spacer" />
        <a href={`#/policies/${p.id}`}>Open policy</a>
      </div>
      <Stages stages={POLICY_STAGES} at={policyStage(p)} failed={failed} />
      <Progress value={p.progress} />
      <div className="sub mono">{failed ? p.error : p.message}</div>
    </div>
  )
}

// ---------------------------------------------------------------- system map
type Part = 'browser' | 'api' | 'worker' | 'disk' | 'pg' | 'store' | 'llm' | 'e_http' | 'e_job' | 'e_disk' | 'e_db' | 'e_store' | 'e_llm'

const EVENT_PARTS: Record<string, Part[]> = {
  policy_uploaded: ['api', 'disk', 'pg', 'store', 'e_disk', 'e_db', 'e_store'],
  policy_published: ['worker', 'pg', 'e_db'],
  policy_rejected: ['worker', 'pg', 'e_db'],
  policy_failed: ['worker', 'pg', 'e_db'],
  dataset_uploaded: ['api', 'disk', 'pg', 'e_disk', 'e_db'],
  run_started: ['worker', 'pg', 'e_job', 'e_db'],
  run_completed: ['worker', 'disk', 'pg', 'store', 'e_db', 'e_store'],
  run_failed: ['worker', 'pg', 'e_db'],
  download: ['api', 'disk', 'store', 'e_store'],
  exception_registered: ['api', 'pg', 'e_db'],
  exceptions_imported: ['api', 'pg', 'e_db'],
  exception_removed: ['api', 'pg', 'e_db'],
}

function usePulses() {
  const [pulse, setPulse] = useState<Record<string, number>>({})
  const fire = (parts: Part[]) => {
    const t = Date.now()
    setPulse((p) => {
      const n = { ...p }
      parts.forEach((k) => (n[k] = t))
      return n
    })
  }
  const [, tick] = useState(0)
  useEffect(() => {
    const t = setInterval(() => tick((x) => x + 1), 400)
    return () => clearInterval(t)
  }, [])
  const on = (k: Part) => Date.now() - (pulse[k] ?? 0) < 1600
  return { fire, on }
}

function SystemMap({ on, lines, bad, busy }: { on: (k: Part) => boolean; lines: Record<string, [string, string]>; bad: Set<string>; busy: Set<string> }) {
  const node = (k: Part, x: number, y: number, w: number, h: number) => {
    const [t, s] = lines[k] ?? ['', '']
    const cls = ['hw-node', on(k) ? 'pulse' : '', busy.has(k) ? 'busy' : '', bad.has(k) ? 'bad' : ''].join(' ')
    return (
      <g className={cls}>
        <rect x={x} y={y} width={w} height={h} rx={8} />
        <text x={x + 12} y={y + 24} className="t">{t}</text>
        <text x={x + 12} y={y + 44} className="s">{s.length > w / 6.4 ? s.slice(0, Math.floor(w / 6.4) - 1) + '…' : s}</text>
        {lines[k + '2'] && <text x={x + 12} y={y + 62} className="s">{lines[k + '2'][1]}</text>}
      </g>
    )
  }
  const edge = (k: Part, d: string, label?: string, lx?: number, ly?: number) => (
    <g className={`hw-edge ${on(k) || busy.has(k) ? 'pulse' : ''} ${bad.has(k) ? 'bad' : ''}`}>
      <path d={d} />
      {label && <text x={lx} y={ly}>{label}</text>}
    </g>
  )
  return (
    <svg className="hw-map" viewBox="0 0 960 330" role="img" aria-label="Live system map: browser, API, job threads, disk, Postgres, Storage and the language models, lighting up as they are used">
      <rect className="hw-zone" x={196} y={10} width={330} height={310} rx={10} />
      <text className="hw-zl" x={208} y={28}>Render web service</text>
      {edge('e_http', 'M166,165 L188,165 L188,73 L216,73', 'HTTPS', 150, 112)}
      {edge('e_job', 'M282,108 L282,138', 'job', 290, 128)}
      {edge('e_disk', 'M448,108 L448,138', 'files', 456, 128)}
      {edge('e_db', 'M506,60 L596,60', 'SQL', 538, 52)}
      {edge('e_store', 'M506,180 L596,172', 'upload / fetch', 512, 166)}
      {edge('e_llm', 'M282,220 L282,276 L596,276', 'policy text only', 400, 268)}
      {node('browser', 16, 120, 150, 90)}
      {node('api', 216, 38, 290, 70)}
      {node('worker', 216, 138, 140, 82)}
      {node('disk', 366, 138, 140, 82)}
      {node('pg', 596, 16, 348, 96)}
      {node('store', 596, 124, 348, 96)}
      {node('llm', 596, 232, 348, 82)}
    </svg>
  )
}

// ---------------------------------------------------------------- helpers
const kb = (b: number | null) => (b == null ? '—' : b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1048576).toFixed(1)} MB`)

function describe(e: AuditEntry): string {
  const d = e.details as Record<string, unknown>
  const c = d.counts as Record<string, number> | undefined
  switch (e.event) {
    case 'policy_uploaded': return `Policy file received: ${d.filename} (${kb(Number(d.bytes))})`
    case 'policy_published': return `Policy ${d.policy_code} published as v${d.version} with ${d.rules} rules; all gates passed`
    case 'example_policy_added': return `Example policy ${d.policy_code} added as v${d.version} with ${d.rules} hand-checked rules (no LLM)`
    case 'policy_rejected': return `Policy ${d.policy_code ?? ''} not published: a gate failed`
    case 'policy_failed': return `Policy compile failed: ${String(d.error ?? '').slice(0, 90)}`
    case 'dataset_uploaded': return `Dataset received: ${d.filename} (${kb(Number(d.bytes))})`
    case 'run_started': return `Scan started: ${d.dataset} against ${d.policy_code} v${d.policy_version}`
    case 'run_completed': return c ? `Scan finished: ${fmt.n(c.total)} rows · ${fmt.n(c.PASS)} PASS · ${fmt.n(c.FLAG)} FLAG · ${fmt.n(c.BLOCK)} BLOCK · ${fmt.n(c.approved_rows)} released` : 'Scan finished'
    case 'run_failed': return `Scan failed: ${String(d.error ?? '').slice(0, 90)}`
    case 'download': return `File downloaded: ${d.file}`
    case 'exception_registered': return `Exception added for record ${d.record_id}`
    case 'exceptions_imported': return `${d.count} exceptions imported`
    case 'exception_removed': return 'Exception removed'
    case 'jobs_interrupted': return 'Server restarted; unfinished jobs marked interrupted'
    default: return e.event
  }
}

function ago(t: number) {
  const s = Math.max(0, Math.round((Date.now() - t) / 1000))
  return s < 60 ? `${s}s ago` : s < 3600 ? `${Math.floor(s / 60)} min ago` : new Date(t).toLocaleTimeString()
}

function FilesTable({ files }: { files: StoredFiles | null }) {
  if (!files) return <p className="sub">Loading…</p>
  if (!files.files.length) return <p className="sub">No files yet.</p>
  return (
    <div className="hw-scroll">
      <table className="hw-table">
        <thead>
          <tr><th>File</th><th className="num">Server disk</th><th className="num">Bucket{files.bucket ? ` (${files.bucket})` : ''}</th></tr>
        </thead>
        <tbody>
          {files.files.map((f) => (
            <tr key={f.name}>
              <td className="mono">{files.prefix}/{f.name}</td>
              <td className="num">{f.local_bytes == null ? <span className="sub">not on disk</span> : kb(f.local_bytes)}</td>
              <td className="num">{!files.bucket ? <span className="sub">storage off</span> : f.bucket_bytes == null ? <span className="hw-bad">missing</span> : kb(f.bucket_bytes)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const TRY = ['/api/health', '/api/system', '/api/policies', '/api/runs', '/api/audit?limit=5', '/api/samples', '/api/exceptions']

// ---------------------------------------------------------------- page
export function HowItWorksPage() {
  const { fire, on } = usePulses()

  // live API call log (every request this browser tab makes)
  const [calls, setCalls] = useState<ApiCall[]>([])
  useEffect(
    () =>
      onApiCall((c) => {
        setCalls((l) => [c, ...l].slice(0, 40))
        fire(['browser', 'api', 'e_http'])
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )

  const health = useLoad(() => api.health(), [], () => 30000)
  const sys = useLoad(() => api.system(), [], () => 4000)
  const active = (sys.data?.active.policies_compiling ?? 0) + (sys.data?.active.scans_running ?? 0) > 0
  const runs = useLoad(() => api.runs(), [], () => (active ? 1500 : 8000))
  const policies = useLoad(() => api.policies(), [], () => (active ? 1500 : 10000))
  const samples = useLoad(() => api.samples(), [])
  const audit = useLoad(() => api.audit(25), [], () => 3000)
  const exceptions = useLoad(() => api.exceptions(), [], () => 15000)

  // pulse the parts of the map that each new audit event touched
  const seen = useRef<number | null>(null)
  const [fresh, setFresh] = useState<Set<number>>(new Set())
  useEffect(() => {
    const list = audit.data
    if (!list?.length) return
    const top = list[0].seq
    if (seen.current === null) {
      seen.current = top
      return
    }
    const news = list.filter((e) => e.seq > (seen.current ?? 0))
    if (news.length) {
      news.forEach((e) => fire(EVENT_PARTS[e.event] ?? ['pg']))
      setFresh(new Set(news.map((e) => e.seq)))
      seen.current = top
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audit.data])

  // the tables as they were when the page opened, to show what changed since
  const base = useRef<Record<string, number> | null>(null)
  if (sys.data && !base.current) base.current = { ...sys.data.tables }

  // demo scan
  const published = (policies.data ?? []).filter((p) => p.status === 'published' && p.active)
  const [policyId, setPolicyId] = useState('')
  const [sample, setSample] = useState('')
  const [demoId, setDemoId] = useState<string | null>(null)
  const [demoErr, setDemoErr] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const pid = policyId || published[0]?.id || ''
  const sname = sample || samples.data?.[0]?.name || ''
  const demo = useLoad(() => (demoId ? api.run(demoId) : Promise.resolve(null)), [demoId], (d) =>
    demoId && (!d || d.status === 'queued' || d.status === 'running') ? 700 : null,
  )
  const startDemo = async () => {
    setDemoErr(null)
    setStarting(true)
    try {
      const file = await api.sampleFile(sname)
      const r = await api.startRun(pid, file, `${sname} (live demo)`)
      setDemoId(r.id)
    } catch (e) {
      setDemoErr((e as Error).message)
    } finally {
      setStarting(false)
    }
  }

  // where the files of the latest scan and policy are
  const shownRun = demo.data ?? (runs.data ?? []).find((r) => r.status === 'done') ?? null
  const shownPolicy = (policies.data ?? []).find((p) => p.status === 'published') ?? null
  const runFiles = useLoad(() => (shownRun ? api.runFiles(shownRun.id) : Promise.resolve(null)), [shownRun?.id, shownRun?.status])
  const policyFiles = useLoad(() => (shownPolicy ? api.policyFiles(shownPolicy.id) : Promise.resolve(null)), [shownPolicy?.id])

  // try an endpoint
  const [tryPath, setTryPath] = useState(TRY[0])
  const [tryOut, setTryOut] = useState<{ ms: number; body: string; err?: string } | null>(null)
  const send = async () => {
    const t0 = performance.now()
    try {
      const j = await api.raw(tryPath)
      const body = JSON.stringify(j, null, 2)
      setTryOut({ ms: Math.round(performance.now() - t0), body: body.length > 6000 ? body.slice(0, 6000) + '\n… (cut at 6,000 characters)' : body })
    } catch (e) {
      setTryOut({ ms: Math.round(performance.now() - t0), body: '', err: (e as Error).message })
    }
  }

  // map labels from live data
  const h = health.data
  const s = sys.data
  const t = s?.tables
  const callsLastMin = calls.filter((c) => Date.now() - c.at < 60000).length
  const jobs = (runs.data ?? []).filter((r) => r.status === 'queued' || r.status === 'running')
  const compiling = (policies.data ?? []).filter((p) => p.status === 'processing')
  const storageBad = s?.storage_check.ok === false
  const lines: Record<string, [string, string]> = {
    browser: ['This page', `${callsLastMin} API calls`],
    browser2: ['', 'in the last minute'],
    api: [`FastAPI · commit ${h?.version ?? '…'}`, API_BASE ? 'answers /api/* for the Vercel page' : '/api/* answers JSON and serves this app'],
    worker: [`Job threads ×${s?.worker_threads ?? 2}`, jobs.length || compiling.length ? `${jobs.length + compiling.length} job running` : 'idle'],
    disk: ['Server disk', 'working copies'],
    disk2: ['', 'wiped on restart'],
    pg: [s ? (s.database === 'postgres' ? 'Supabase Postgres' : 'SQLite') : 'Database', t ? `policies ${t.policies} · runs ${t.runs} · exceptions ${t.exceptions}` : '…'],
    pg2: ['', t ? `audit ${fmt.n(t.audit)} events, append-only` : ''],
    store: [s?.bucket ? `Supabase Storage · ${s.bucket}` : 'File storage', !s ? '…' : s.storage_check.ok === null ? 'local disk only' : s.storage_check.ok ? 'reachable' : 'NOT reachable: uploads are failing'],
    store2: ['', storageBad ? (s?.storage_check.error ?? '').slice(0, 50) : 'approved data, evidence, manifests'],
    llm: ['Groq, then Gemini', h ? `model now: ${h.llm_model}` : '…'],
    llm2: ['', h?.llm_exhausted_today.length ? `out of quota today: ${h.llm_exhausted_today.length}` : 'reads policy text only, never datasets'],
  }
  const busy = new Set<string>()
  if (jobs.length || compiling.length) busy.add('worker')
  if (compiling.some((p) => /^(Extracting|Gate)/.test(p.message ?? ''))) ['llm', 'e_llm'].forEach((k) => busy.add(k))
  const bad = new Set<string>()
  if (storageBad) ['store', 'e_store'].forEach((k) => bad.add(k))
  if (health.error || sys.error) ['api', 'e_http'].forEach((k) => bad.add(k))

  const latest = {
    policies: policies.data?.[0],
    runs: runs.data?.[0],
    exceptions: exceptions.data?.[0],
    audit: audit.data?.[0],
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>How it works, live</h1>
          <p className="sub">Everything on this page comes from the running server as you watch. Start a scan below and follow it through the system.</p>
        </div>
      </div>
      <ErrorBox msg={sys.error} />

      <section className="card">
        <div className="card-head">
          <h2>The system right now</h2>
          <span className="sub">parts light up as they are used</span>
        </div>
        <div className="hw-scroll"><SystemMap on={on} lines={lines} bad={bad} busy={busy} /></div>
        {storageBad && (
          <div className="error-box">
            The server cannot reach its storage bucket, so new files are kept only on the server disk and are lost when it
            restarts. Reason: {s?.storage_check.error}
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>Run a live scan</h2>
          <span className="sub">uses a real public dataset; scans make no LLM calls</span>
        </div>
        <div className="row">
          <label className="field">Dataset
            <select value={sname} onChange={(e) => setSample(e.target.value)}>
              {(samples.data ?? []).map((x) => <option key={x.name} value={x.name}>{x.title}</option>)}
            </select>
          </label>
          <label className="field">Policy
            <select value={pid} onChange={(e) => setPolicyId(e.target.value)}>
              {published.map((p) => <option key={p.id} value={p.id}>{p.policy_code} v{p.version} · {p.rule_count} rules</option>)}
            </select>
          </label>
          <button className="btn primary" onClick={startDemo} disabled={!pid || !sname || starting || demo.data?.status === 'running' || demo.data?.status === 'queued'}>
            {starting ? 'Uploading…' : 'Start scan'}
          </button>
        </div>
        {policies.data && published.length === 0 && (
          <div className="note-box">
            Your workspace has no policy yet.{' '}
            <button
              className="btn sm"
              onClick={() => api.addExample('A').then(() => policies.reload(), (e) => setDemoErr((e as Error).message))}
            >
              Add the example policy
            </button>{' '}
            (hand-checked rules, no LLM), then start a scan.
          </div>
        )}
        <ErrorBox msg={demoErr} />
        {demo.data && <ScanTracker run={demo.data} />}
        {demo.data?.status === 'done' && demo.data.counts && (
          <div className="row">
            <DecisionChip d="PASS" /> {fmt.n(demo.data.counts.PASS)}
            <DecisionChip d="FLAG" /> {fmt.n(demo.data.counts.FLAG)}
            <DecisionChip d="BLOCK" /> {fmt.n(demo.data.counts.BLOCK)}
            <span className="sub">· {fmt.n(demo.data.counts.approved_rows)} of {fmt.n(demo.data.counts.total)} rows released · {fmt.dur(demo.data.duration_s)}</span>
          </div>
        )}
        {(jobs.filter((r) => r.id !== demoId).length > 0 || compiling.length > 0) && (
          <>
            <h3>Other jobs running now</h3>
            {jobs.filter((r) => r.id !== demoId).map((r) => <ScanTracker key={r.id} run={r} />)}
            {compiling.map((p) => <PolicyTracker key={p.id} p={p} />)}
          </>
        )}
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h2>Audit log, live</h2>
            <a href="#/audit">full log</a>
          </div>
          <ol className="hw-feed">
            {(audit.data ?? []).slice(0, 12).map((e) => (
              <li key={e.seq} className={fresh.has(e.seq) ? 'new' : ''}>
                <span className="mono sub">#{e.seq}</span>
                <span>{describe(e)}</span>
                <span className="sub nowrap">{ago(new Date(e.ts).getTime())}</span>
              </li>
            ))}
          </ol>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>API calls from this page</h2>
            <span className="sub">{calls.length ? `${calls.length} so far` : 'waiting…'}</span>
          </div>
          <div className="hw-scroll hw-calls">
            <table className="hw-table">
              <thead><tr><th>Method</th><th>Path</th><th className="num">Status</th><th className="num">Time</th><th className="num">Size</th></tr></thead>
              <tbody>
                {calls.slice(0, 14).map((c) => (
                  <tr key={c.id}>
                    <td><span className={`hw-m ${c.method}`}>{c.method}</span></td>
                    <td className="mono">{c.path}</td>
                    <td className={`num ${c.status >= 400 || c.status === 0 ? 'hw-bad' : ''}`}>{c.status || 'failed'}</td>
                    <td className="num">{c.ms} ms</td>
                    <td className="num">{kb(c.bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section className="card">
        <div className="card-head">
          <h2>Database, live</h2>
          <span className="sub">{s ? `${s.database === 'postgres' ? 'Supabase Postgres' : 'SQLite'} · rows per table, change since you opened this page` : '…'}</span>
        </div>
        <div className="hw-tables">
          {(['policies', 'runs', 'exceptions', 'audit'] as const).map((k) => {
            const n = t?.[k]
            const d = n != null && base.current ? n - base.current[k] : 0
            return (
              <div key={k} className="hw-tbl">
                <div className="mono">{k}</div>
                <div className="hw-n">{n == null ? '…' : fmt.n(n)}{d > 0 && <span className="hw-delta">+{d}</span>}</div>
                <details>
                  <summary>Newest row</summary>
                  <pre>{latest[k] ? JSON.stringify(latest[k], null, 2).slice(0, 2500) : 'empty'}</pre>
                </details>
              </div>
            )
          })}
        </div>
        <p className="sub">The audit table cannot be changed or deleted: a database trigger rejects any UPDATE or DELETE. Rule sets, gate results and counts are stored as JSON inside the policies and runs rows.</p>
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h2>Where the files of a scan went</h2>
            <span className="sub">{shownRun ? shownRun.dataset_name : 'no finished scan yet'}</span>
          </div>
          {shownRun && <FilesTable files={runFiles.data} />}
          <ErrorBox msg={runFiles.error ?? runFiles.data?.bucket_error} />
        </section>
        <section className="card">
          <div className="card-head">
            <h2>Where the files of a policy went</h2>
            <span className="sub">{shownPolicy ? `${shownPolicy.policy_code} v${shownPolicy.version}` : 'no policy yet'}</span>
          </div>
          {shownPolicy && <FilesTable files={policyFiles.data} />}
          <ErrorBox msg={policyFiles.error ?? policyFiles.data?.bucket_error} />
        </section>
      </div>

      <section className="card">
        <div className="card-head">
          <h2>Try an endpoint</h2>
          <span className="sub">sends a real request and shows the answer</span>
        </div>
        <div className="row">
          <select value={tryPath} onChange={(e) => setTryPath(e.target.value)} aria-label="Endpoint">
            {TRY.map((p) => <option key={p} value={p}>GET {p}</option>)}
            {shownRun && <option value={`/api/runs/${shownRun.id}`}>GET /api/runs/{shownRun.id}</option>}
            {shownRun && <option value={`/api/runs/${shownRun.id}/records?limit=3`}>GET /api/runs/{shownRun.id}/records?limit=3</option>}
          </select>
          <button className="btn primary" onClick={send}>Send</button>
          {tryOut && <span className="sub">{tryOut.err ? 'error' : '200 OK'} · {tryOut.ms} ms</span>}
          <span className="spacer" />
          <a href="/docs" target="_blank" rel="noreferrer">All endpoints (OpenAPI docs)</a>
        </div>
        {tryOut && (tryOut.err ? <ErrorBox msg={tryOut.err} /> : <pre className="hw-json">{tryOut.body}</pre>)}
      </section>
    </>
  )
}
