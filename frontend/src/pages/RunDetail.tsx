import { useEffect, useState } from 'react'
import { api, type RecordDetail, type Run } from '../api'
import { COLORS, DecisionChip, ErrorBox, Progress, Stat, StatusChip, fmt, useLoad } from '../ui'

const PAGE = 100

export function RunDetail({ id }: { id: string }) {
  const run = useLoad(() => api.run(id), [id], (d) => (!d || d.status === 'queued' || d.status === 'running' ? 1000 : null))
  const r = run.data
  if (run.error) return <ErrorBox msg={run.error} />
  if (!r) return <div className="empty">Loading…</div>

  return (
    <>
      <div className="page-head">
        <div>
          <div className="crumb">
            <a href="#/">Scans</a> / Run #{r.seq}
          </div>
          <h1>{r.dataset_name}</h1>
          <p className="sub">
            {fmt.n(r.total_rows)} records · rule set <span className="mono">{r.policy?.policy_code} v{r.policy?.version}</span> (
            {r.policy?.rule_count} rules) · started {fmt.time(r.created_at)}
            {r.duration_s != null && <> · took {fmt.dur(r.duration_s)}</>}
          </p>
        </div>
        <StatusChip s={r.status} />
      </div>

      {(r.status === 'queued' || r.status === 'running') && (
        <section className="card">
          <div className="card-head">
            <h2>Scanning…</h2>
            <span className="mono">{Math.round(r.progress * 100)}%</span>
          </div>
          <Progress value={r.progress} />
          <p className="muted">{r.message}</p>
        </section>
      )}
      {r.status === 'failed' && <ErrorBox msg={`Scan failed: ${r.error}`} />}
      {r.status === 'done' && r.counts && <Results run={r} />}
    </>
  )
}

function Results({ run }: { run: Run }) {
  const c = run.counts!
  const exc = c.EXCEPTION
  const segments: [string, number][] = [
    ['PASS', c.PASS],
    ['FLAG', c.FLAG],
    ['BLOCK', c.BLOCK - exc],
    ['EXCEPTION', exc],
  ]
  const topRules = Object.entries(c.by_rule).slice(0, 12)
  const maxRule = Math.max(1, ...topRules.map(([, n]) => n))
  return (
    <>
      <div className="stats">
        <Stat k="✓ Pass" v={fmt.n(c.PASS)} s={fmt.pct(c.PASS, c.total)} color={COLORS.PASS} />
        <Stat k="⚠ Flag" v={fmt.n(c.FLAG)} s={`${fmt.n(c.remediated)} fixed automatically`} color={COLORS.FLAG} />
        <Stat k="✕ Block" v={fmt.n(c.BLOCK)} s={exc ? `${fmt.n(exc)} covered by exceptions` : 'excluded from output'} color={COLORS.BLOCK} />
        <Stat k="Approved rows" v={fmt.n(c.approved_rows)} s={`${fmt.pct(c.approved_rows, c.total)} of the dataset is usable`} />
      </div>

      <div className="grid-2">
        <section className="card">
          <h2>Outcome distribution</h2>
          <div className="bar" role="img" aria-label={segments.map(([k, v]) => `${k} ${v}`).join(', ')}>
            {segments.filter(([, v]) => v > 0).map(([k, v]) => (
              <span key={k} style={{ width: `${(v / c.total) * 100}%`, background: COLORS[k] }} title={`${k}: ${v}`} />
            ))}
          </div>
          <div className="legend">
            {segments.map(([k, v]) => (
              <span key={k}>
                <i style={{ background: COLORS[k] }} />
                {k === 'EXCEPTION' ? 'Exception approved' : k} {fmt.n(v)}
              </span>
            ))}
          </div>
          <h3 style={{ marginTop: 6 }}>Downloads</h3>
          <div className="row">
            {(
              [
                ['approved.csv', '↓ Approved dataset (CSV)', 'btn primary sm'],
                ['approved.parquet', 'Parquet', 'btn sm'],
                ['evidence.csv', '↓ Audit evidence', 'btn sm'],
                ['manifest.json', 'Manifest', 'btn sm'],
              ] as const
            ).map(([file, label, cls]) => (
              <button key={file} className={cls} onClick={() => api.downloadRunFile(run.id, file).catch((e) => alert((e as Error).message))}>
                {label}
              </button>
            ))}
          </div>
        </section>
        <section className="card">
          <h2>Rules triggered most</h2>
          {topRules.length === 0 ? (
            <div className="empty">No rule fired.</div>
          ) : (
            <div className="hbars">
              {topRules.map(([rule, n]) => (
                <div className="hbar" key={rule}>
                  <span className="mono">{rule}</span>
                  <span className="track">
                    <i style={{ width: `${(n / maxRule) * 100}%`, background: rule.startsWith('SPII') ? COLORS.BLOCK : 'var(--accent)' }} />
                  </span>
                  <span className="n">{fmt.n(n)}</span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <Explorer run={run} />
      <ColumnProfile run={run} />
    </>
  )
}

function Explorer({ run }: { run: Run }) {
  const [decision, setDecision] = useState('')
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<number | null>(null)
  useEffect(() => {
    const t = setTimeout(() => setQuery(q), 300)
    return () => clearTimeout(t)
  }, [q])
  useEffect(() => setOffset(0), [decision, query])
  const list = useLoad(() => api.records(run.id, { decision, q: query, offset, limit: PAGE }), [run.id, decision, query, offset])
  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  useEffect(() => {
    if (items.length && (selected === null || !items.some((i) => i.row === selected))) setSelected(items[0].row)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list.data])

  return (
    <section className="card">
      <div className="card-head">
        <h2>Records</h2>
        <span className="muted">{fmt.n(total)} shown by this filter</span>
      </div>
      <div className="row">
        <div className="seg">
          {['', 'PASS', 'FLAG', 'BLOCK'].map((d) => (
            <button key={d} className={decision === d ? 'on' : ''} onClick={() => setDecision(d)}>
              {d || 'All'}
            </button>
          ))}
        </div>
        <input type="search" placeholder="Search record ID or rule (e.g. LK-02)" value={q} onChange={(e) => setQ(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
      </div>
      <ErrorBox msg={list.error} />
      <div className="explorer">
        <div style={{ display: 'grid', gap: 8 }}>
          <div className="rec-list">
            {items.map((it) => (
              <button key={it.row} className={`rec ${selected === it.row ? 'sel' : ''}`} onClick={() => setSelected(it.row)}>
                <span className="id">{it.record_id}</span>
                <DecisionChip d={it.initial_decision} />
                <span className="rules">{it.triggered.length ? it.triggered.join(' · ') : 'no rule triggered'}</span>
              </button>
            ))}
            {!items.length && list.data && <div className="empty">No records match.</div>}
          </div>
          {total > PAGE && (
            <div className="row">
              <button className="btn sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Prev</button>
              <span className="muted" style={{ fontSize: 13 }}>
                {fmt.n(offset + 1)}–{fmt.n(Math.min(offset + PAGE, total))} of {fmt.n(total)}
              </span>
              <button className="btn sm" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next →</button>
            </div>
          )}
        </div>
        {selected !== null ? <RecordPanel runId={run.id} row={selected} /> : <div className="empty">Select a record.</div>}
      </div>
    </section>
  )
}

function RecordPanel({ runId, row }: { runId: string; row: number }) {
  const d = useLoad<RecordDetail>(() => api.record(runId, row), [runId, row])
  if (d.error) return <ErrorBox msg={d.error} />
  const r = d.data
  if (!r) return <div className="empty">Loading…</div>
  const keys = Object.keys(r.data)
  return (
    <div style={{ display: 'grid', gap: 14, minWidth: 0 }}>
      <div className="row">
        <h2 className="mono">{r.record_id}</h2>
        <DecisionChip d={r.initial_decision} />
        {r.decision !== r.initial_decision && (
          <>
            → <DecisionChip d={r.decision} />
          </>
        )}
        <span className="spacer" />
        <span className="tag">remediation: {r.remediation_status}</span>
      </div>
      {r.remediation_methods && <p className="muted" style={{ fontSize: 13 }}>{r.remediation_methods}</p>}

      <div className="evidence">
        {r.explanation.length === 0 && <div className="note-box">No personal data was detected, so no rule fired.</div>}
        {r.explanation.map((e) => (
          <div className="ev" key={e.rule_id}>
            <div className="row">
              <b className="mono">{e.rule_id}</b>
              <span>{e.title}</span>
              <span className="spacer" />
              <span className="tag">{e.category}</span>
              <DecisionChip d={e.decision} />
            </div>
            <ul>
              {e.evidence.map((clause, i) => (
                <li key={i}>{clause.length ? clause.join('; ') : <span className="muted">present</span>}</li>
              ))}
            </ul>
            <div className="src">Policy: “{e.source_text}”{e.qualifier && <> · condition not checkable from data: <i>{e.qualifier}</i></>}</div>
          </div>
        ))}
      </div>

      <div className="table-wrap">
        <div className="kv">
          <div className="h">Field</div>
          <div className="h">Original</div>
          <div className="h">{r.remediated ? 'In approved dataset' : 'Output'}</div>
          {keys.map((k) => {
            const before = r.data[k]
            const after = r.remediated ? r.remediated[k] : null
            const changed = r.remediated && after !== before
            return (
              <Row key={k} k={k} before={before} after={r.remediated ? after : r.remediation_status === 'removed' ? '— record excluded —' : before} changed={!!changed} />
            )
          })}
        </div>
      </div>
    </div>
  )
}

function Row({ k, before, after, changed }: { k: string; before: string | null; after: string | null; changed: boolean }) {
  return (
    <>
      <div className="k">{k}</div>
      <div className={changed ? 'changed' : ''}>{before ?? <span className="muted">—</span>}</div>
      <div className={changed ? 'changed' : ''}>{after ?? <span className="muted">—</span>}</div>
    </>
  )
}

function ColumnProfile({ run }: { run: Run }) {
  const cols = run.profile?.columns ?? []
  return (
    <section className="card">
      <div className="card-head">
        <h2>Column profile</h2>
        <span className="muted">how each column was matched to the policy, worked out automatically</span>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Column</th>
              <th>Kind</th>
              <th>Matched policy fields</th>
              <th>Values look like</th>
            </tr>
          </thead>
          <tbody>
            {cols.map((c) => (
              <tr key={c.name}>
                <td className="mono">{c.name}</td>
                <td>{c.is_id ? 'record ID' : c.free_text ? 'free text (deep scan)' : 'structured'}</td>
                <td>
                  {Object.entries(c.elements).length ? (
                    Object.entries(c.elements).map(([el, why]) => (
                      <div key={el}>
                        <span className="tag">{el}</span> <span className="muted" style={{ fontSize: 12.5 }}>{why}</span>
                      </div>
                    ))
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
                <td>{c.inferred_types.length ? c.inferred_types.map((t) => <span key={t} className="tag">{t}</span>) : <span className="muted">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
