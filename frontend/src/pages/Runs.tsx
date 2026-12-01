import { useState } from 'react'
import { api, type Run } from '../api'
import { DecisionChip, DropZone, ErrorBox, Progress, StatusChip, fmt, go, useLoad } from '../ui'

export function RunsPage() {
  const policies = useLoad(() => api.policies(), [], () => 5000)
  const runs = useLoad(() => api.runs(), [], (d) => (d?.some((r) => r.status === 'queued' || r.status === 'running') ? 1500 : 8000))
  const samples = useLoad(() => api.samples(), [])
  const published = (policies.data ?? []).filter((p) => p.status === 'published')
  const [policyId, setPolicyId] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const selected = policyId || published.find((p) => p.active)?.id || published[0]?.id || ''

  async function start() {
    if (!file || !selected) return
    setBusy(true)
    setErr(null)
    try {
      const r = await api.startRun(selected, file, name || file.name.replace(/\.[^.]+$/, ''))
      go(`runs/${r.id}`)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Dataset scans</h1>
          <p className="sub">Upload a dataset, pick a published policy, and every record comes back as PASS, FLAG or BLOCK.</p>
        </div>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h2>New scan</h2>
          </div>
          {samples.data && samples.data.length > 0 && (
            <div className="note-box">
              Real public datasets to try:{' '}
              {samples.data.map((s, i) => (
                <span key={s.name}>
                  {i > 0 && ' · '}
                  <a href={api.sampleUrl(s.name)} title={`${s.title}. ${s.source}, ${s.licence}. ${s.notes}`}>
                    ↓ {s.name} ({fmt.n(s.rows)} rows)
                  </a>
                </span>
              ))}
            </div>
          )}
          {published.length === 0 ? (
            <div className="note-box">
              No published policy in your workspace yet. <a href="#/policies">Upload a policy or add an example</a> first: its rules are extracted and verified
              automatically.
            </div>
          ) : (
            <>
              <label className="field">
                Policy rule set
                <select value={selected} onChange={(e) => setPolicyId(e.target.value)}>
                  {published.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.policy_code} v{p.version} · {p.rule_count} rules{p.active ? ' · active' : ''}
                    </option>
                  ))}
                </select>
              </label>
              <DropZone
                accept=".csv,.xlsx,.xls,.parquet,.json,.jsonl"
                onFile={(f) => setFile(f)}
                busy={busy}
                label={
                  file ? (
                    <>
                      <b>{file.name}</b> · {(file.size / 1024 / 1024).toFixed(2)} MB · click to change
                    </>
                  ) : (
                    <>
                      <b>Drop a dataset here</b> or click to choose
                      <br />
                      CSV, Excel, Parquet or JSON
                    </>
                  )
                }
              />
              <label className="field">
                Dataset name (for the audit trail)
                <input type="text" value={name} placeholder={file?.name ?? 'e.g. customer_feedback_q3 v2'} onChange={(e) => setName(e.target.value)} />
              </label>
              <div className="row">
                <button className="btn primary" disabled={!file || busy} onClick={start}>
                  {busy ? 'Uploading…' : 'Start scan'}
                </button>
                <span className="muted" style={{ fontSize: 13 }}>
                  Records are scanned on this server only. They are never sent to the LLM.
                </span>
              </div>
              <ErrorBox msg={err} />
            </>
          )}
        </section>

        <section className="card">
          <h2>How a scan works</h2>
          <ol style={{ margin: 0, paddingLeft: 20, display: 'grid', gap: 6, color: 'var(--muted)' }}>
            <li><b style={{ color: 'var(--fg)' }}>Profile</b> each column: what it holds and which policy field it matches.</li>
            <li><b style={{ color: 'var(--fg)' }}>Detect</b> PII with patterns and checksums on every cell, plus keyword lists and name recognition in free text.</li>
            <li><b style={{ color: 'var(--fg)' }}>Decide</b> with the verified rules as code: BLOCK beats FLAG beats PASS.</li>
            <li><b style={{ color: 'var(--fg)' }}>Fix</b> FLAG records automatically (mask, tokenise, generalise), then re-scan them.</li>
            <li><b style={{ color: 'var(--fg)' }}>Release</b> the approved dataset with a manifest and an evidence file.</li>
          </ol>
        </section>
      </div>

      <section className="card">
        <div className="card-head">
          <h2>Scan history</h2>
          <span className="muted">{runs.data?.length ?? 0} scans</span>
        </div>
        <ErrorBox msg={runs.error} />
        <RunsTable runs={runs.data ?? []} />
      </section>
    </>
  )
}

function RunsTable({ runs }: { runs: Run[] }) {
  if (!runs.length) return <div className="empty">No scans yet.</div>
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th>Dataset</th>
            <th>Policy</th>
            <th>Started</th>
            <th>Status</th>
            <th className="num">Rows</th>
            <th>Outcome</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id} className="click" onClick={() => go(`runs/${r.id}`)}>
              <td className="mono">{r.seq}</td>
              <td>
                <b>{r.dataset_name}</b>
                <div className="muted" style={{ fontSize: 12 }}>{r.filename}</div>
              </td>
              <td className="mono">
                {r.policy_code} v{r.policy_version}
              </td>
              <td>{fmt.time(r.created_at)}</td>
              <td style={{ minWidth: 140 }}>
                {r.status === 'running' || r.status === 'queued' ? (
                  <div style={{ display: 'grid', gap: 4 }}>
                    <Progress value={r.progress} />
                    <span className="muted" style={{ fontSize: 12 }}>{r.message}</span>
                  </div>
                ) : (
                  <StatusChip s={r.status} />
                )}
              </td>
              <td className="num">{fmt.n(r.total_rows)}</td>
              <td>
                {r.counts && (
                  <div className="row" style={{ gap: 6 }}>
                    <DecisionChip d="PASS" />
                    <span className="mono">{fmt.n(r.counts.PASS)}</span>
                    <DecisionChip d="FLAG" />
                    <span className="mono">{fmt.n(r.counts.FLAG)}</span>
                    <DecisionChip d="BLOCK" />
                    <span className="mono">{fmt.n(r.counts.BLOCK)}</span>
                  </div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
