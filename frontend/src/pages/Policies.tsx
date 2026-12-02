import { useState } from 'react'
import { api, type Element, type Policy } from '../api'
import { loadOwnKeys, saveOwnKeys, type OwnKeys } from '../ownKeys'
import { DecisionChip, DropZone, ErrorBox, Progress, StatusChip, fmt, go, useLoad } from '../ui'

export function PoliciesPage() {
  const list = useLoad(() => api.policies(), [], (d) => (d?.some((p) => p.status === 'processing') ? 1500 : 10000))
  const examples = useLoad(() => api.examples(), [])
  const [busy, setBusy] = useState(false)
  const [adding, setAdding] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  async function addExample(key: string) {
    setAdding(key)
    setErr(null)
    try {
      const p = await api.addExample(key)
      go(`policies/${p.id}`)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setAdding(null)
    }
  }

  async function upload(f: File) {
    setBusy(true)
    setErr(null)
    try {
      const p = await api.uploadPolicy(f)
      go(`policies/${p.id}`)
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
          <h1>Policies</h1>
          <p className="sub">
            Upload a data-protection policy. Its rules are extracted three times, checked by four automated gates, and published only
            if every gate passes. No one has to approve them.
          </p>
        </div>
      </div>
      <section className="card">
        <DropZone
          accept=".pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp,.tif,.tiff,.bmp"
          onFile={upload}
          busy={busy}
          label={
            <>
              <b>{busy ? 'Uploading…' : 'Drop a policy document here'}</b> or click to choose
              <br />
              PDF, Word, text, or a photo or scan (read on this server with OCR) · only the policy text is sent to the LLM
            </>
          }
        />
        <ErrorBox msg={err} />
        <OwnKeysPanel />
      </section>
      {examples.data && examples.data.length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2>Example policies</h2>
            <span className="muted">fictional, written for this project</span>
          </div>
          <p className="muted" style={{ marginTop: 0 }}>
            Three example policies in different layouts. <b>Add</b> one to scan datasets straight away: it uses a
            hand-checked rule set and no LLM. Or download the PDF and upload it above to watch the LLM extraction and the four
            gates run (the shared free LLM tier allows only a few compiles a day, or use your own keys above).
          </p>
          <div className="examples">
            {examples.data.map((x) => (
              <div key={x.key} className="example">
                <div>
                  <b>{x.title}</b>
                  <div className="muted" style={{ fontSize: 12.5 }}>{x.style}</div>
                </div>
                <div className="row">
                  <button className="btn primary sm" disabled={adding !== null} onClick={() => addExample(x.key)}>
                    {adding === x.key ? 'Adding…' : 'Add'}
                  </button>
                  <a className="btn sm" href={api.exampleUrl(x.key)} download={x.filename}>
                    PDF
                  </a>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
      <section className="card">
        <h2>Rule sets</h2>
        <ErrorBox msg={list.error} />
        {!list.data?.length ? (
          <div className="empty">No policies in your workspace yet. Upload one, or add an example above.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Policy</th>
                  <th>Version</th>
                  <th>Status</th>
                  <th className="num">Rules</th>
                  <th>Uploaded</th>
                  <th>File</th>
                </tr>
              </thead>
              <tbody>
                {list.data.map((p) => (
                  <tr key={p.id} className="click" onClick={() => go(`policies/${p.id}`)}>
                    <td>
                      <b className="mono">{p.policy_code ?? '…'}</b>
                      <div className="muted" style={{ fontSize: 12.5 }}>{p.name}</div>
                    </td>
                    <td className="mono">
                      {p.version ? `v${p.version}` : '—'} {p.active && <span className="chip ok">active</span>}
                    </td>
                    <td style={{ minWidth: 160 }}>
                      {p.status === 'processing' ? (
                        <div style={{ display: 'grid', gap: 4 }}>
                          <Progress value={p.progress} />
                          <span className="muted" style={{ fontSize: 12 }}>{p.message}</span>
                        </div>
                      ) : (
                        <StatusChip s={p.status} />
                      )}
                    </td>
                    <td className="num">{p.rule_count ?? '—'}</td>
                    <td>{fmt.time(p.created_at)}</td>
                    <td className="muted">{p.filename}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}

function OwnKeysPanel() {
  const [keys, setKeys] = useState<OwnKeys>(loadOwnKeys)
  const [saved, setSaved] = useState<OwnKeys>(loadOwnKeys)
  const active = Boolean(saved.groq)
  const dirty = keys.groq.trim() !== saved.groq || keys.gemini.trim() !== saved.gemini

  function save(k: OwnKeys) {
    saveOwnKeys(k)
    const now = loadOwnKeys()
    setKeys(now)
    setSaved(now)
  }

  return (
    <details className="own-keys" open={active || undefined}>
      <summary>
        Use your own API keys <span className="muted">(optional, no daily limit)</span>
        {active && <span className="chip ok" style={{ marginLeft: 8 }}>your keys in use</span>}
      </summary>
      <p className="muted" style={{ margin: '8px 0 10px' }}>
        Uploads normally share a small free LLM quota (a few a day). With your own free keys there is no daily limit.
        They are saved only in this browser, sent only with policy uploads, and used for that upload alone: the server
        never stores or logs them. A <b>Groq</b> key is required, because the independent check (Gate 3) runs on Groq;
        a Gemini key is an optional backup.
      </p>
      <div className="own-keys-grid">
        <label className="field">
          <span>
            Groq API key ·{' '}
            <a href="https://console.groq.com/keys" target="_blank" rel="noopener noreferrer">
              get one free ↗
            </a>
          </span>
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="gsk_…"
            value={keys.groq}
            onChange={(e) => setKeys({ ...keys, groq: e.target.value })}
          />
        </label>
        <label className="field">
          <span>
            Gemini API key (optional) ·{' '}
            <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer">
              get one free ↗
            </a>
          </span>
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="AIza…"
            value={keys.gemini}
            onChange={(e) => setKeys({ ...keys, gemini: e.target.value })}
          />
        </label>
      </div>
      <div className="row" style={{ marginTop: 10 }}>
        <button className="btn primary sm" disabled={!dirty || (!keys.groq.trim() && Boolean(keys.gemini.trim()))} onClick={() => save(keys)}>
          Save in this browser
        </button>
        {(saved.groq || saved.gemini) && (
          <button className="btn sm" onClick={() => save({ groq: '', gemini: '' })}>
            Forget my keys
          </button>
        )}
        {!keys.groq.trim() && keys.gemini.trim() && <span className="muted">A Groq key is needed too.</span>}
        {active && !dirty && <span className="muted">Keys are checked when you upload.</span>}
      </div>
    </details>
  )
}

export function PolicyDetail({ id }: { id: string }) {
  const pol = useLoad(() => api.policy(id), [id], (d) => (!d || d.status === 'processing' ? 1200 : null))
  const p = pol.data
  if (pol.error) return <ErrorBox msg={pol.error} />
  if (!p) return <div className="empty">Loading…</div>
  return (
    <>
      <div className="page-head">
        <div>
          <div className="crumb">
            <a href="#/policies">Policies</a> / {p.policy_code ?? p.filename}
          </div>
          <h1>{p.name ?? p.filename}</h1>
          <p className="sub">
            <span className="mono">{p.policy_code}</span> {p.version && <>· version {p.version}</>} · uploaded {fmt.time(p.created_at)} ·{' '}
            {p.llm?.startsWith('none') ? 'hand-checked example rule set, no LLM used' : <>extracted with {p.llm ?? '…'}</>}
          </p>
        </div>
        <div className="row">
          {p.active && <span className="chip ok">active rule set</span>}
          <StatusChip s={p.status} />
          <button className="btn sm" onClick={() => api.downloadPolicySource(p.id).catch((e) => alert((e as Error).message))}>
            Source document
          </button>
        </div>
      </div>

      {p.status === 'processing' && (
        <section className="card">
          <div className="card-head">
            <h2>Compiling policy…</h2>
            <span className="mono">{Math.round(p.progress * 100)}%</span>
          </div>
          <Progress value={p.progress} />
          <p className="muted">{p.message}. Free-tier LLMs are rate-limited, so this can take a minute or two.</p>
        </section>
      )}
      {p.status === 'failed' && (
        <ErrorBox msg={`Not published. ${p.message ?? ''}\n${p.error ?? ''}`} />
      )}
      {p.verification && !p.verification.current && (
        <section className="card warn-card">
          <h2>Verified under the earlier Gate 3</h2>
          <p>{p.verification.note}</p>
        </section>
      )}
      {p.verification && p.verification.judgements.length > 0 && (
        <section className="card warn-card">
          <div className="card-head">
            <h2>Judgements made automatically</h2>
            <span className="muted">the policy was ambiguous here, so the safer reading was published</span>
          </div>
          <ul>
            {p.verification.judgements.map((j, i) => (
              <li key={i}>{j}</li>
            ))}
          </ul>
        </section>
      )}
      {p.gates && p.gates.length > 0 && <Gates p={p} />}
      {p.ir && <RulesTable p={p} />}
    </>
  )
}

function Gates({ p }: { p: Policy }) {
  const example = p.llm?.startsWith('none') ?? false
  return (
    <section className="card">
      <div className="card-head">
        <h2>{example ? 'How this rule set was checked' : 'Automated verification gates'}</h2>
        <span className="muted">
          {example ? 'upload the example PDF to see the four gates run on it' : 'all four must pass before a rule set goes live'}
        </span>
      </div>
      <div className="gates">
        {p.gates!.map((g) => (
          <div key={g.gate} className={`gate ${g.passed ? 'ok' : 'bad'}`}>
            <div className="row">
              <h3>{example ? g.gate : `Gate ${g.gate}`}</h3>
              <span className="spacer" />
              <span className={`chip ${g.passed ? 'ok' : 'bad'}`}>{g.passed ? 'passed' : 'failed'}</span>
            </div>
            <p style={{ fontSize: 13.5 }}>{g.summary}</p>
            {g.problems.length > 0 && (
              <ul>
                {g.problems.map((x, i) => (
                  <li key={i} className="p">{x}</li>
                ))}
              </ul>
            )}
            {g.warnings.length > 0 && (
              <details>
                <summary>{g.warnings.length} note{g.warnings.length > 1 ? 's' : ''}</summary>
                <ul>
                  {g.warnings.map((x, i) => (
                    <li key={i} className="w">{x}</li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}

function Logic({ allOf, els }: { allOf: string[][]; els: Record<string, Element> }) {
  return (
    <span className="logic">
      {allOf.map((clause, i) => (
        <span key={i}>
          {i > 0 && <span className="op"> AND </span>}
          {clause.length > 1 && '('}
          {clause.map((e, j) => (
            <span key={e}>
              {j > 0 && <span className="op"> OR </span>}
              {els[e]?.label ?? e}
            </span>
          ))}
          {clause.length > 1 && ')'}
        </span>
      ))}
    </span>
  )
}

function RulesTable({ p }: { p: Policy }) {
  const ir = p.ir!
  const els = Object.fromEntries(ir.elements.map((e) => [e.id, e]))
  return (
    <>
      <section className="card">
        <div className="card-head">
          <h2>Rules ({ir.rules.length})</h2>
          <span className="muted">
            priority {ir.decision_priority.join(' › ')} · default {ir.default_decision}
            {ir.ignored_ids.length > 0 && <> · set aside as process requirements: {ir.ignored_ids.join(', ')}</>}
          </span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Rule</th>
                <th>Type</th>
                <th>Fires when</th>
                <th>Decision</th>
                <th>Source text</th>
              </tr>
            </thead>
            <tbody>
              {ir.rules.map((r) => (
                <tr key={r.rule_id}>
                  <td>
                    <b className="mono">{r.rule_id}</b>
                    <div className="muted" style={{ fontSize: 12.5 }}>{r.title}</div>
                  </td>
                  <td><span className="tag">{r.category}</span></td>
                  <td>
                    <Logic allOf={r.all_of} els={els} />
                    {r.qualifier && <div className="muted" style={{ fontSize: 12 }}>not checkable from data: {r.qualifier}</div>}
                  </td>
                  <td><DecisionChip d={r.decision} /></td>
                  <td className="muted" style={{ fontSize: 12.5, maxWidth: 380 }}>{r.source_text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className="card">
        <div className="card-head">
          <h2>Data elements ({ir.elements.length})</h2>
          <span className="muted">how each policy concept is recognised in a dataset</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Element</th>
                <th>Column names</th>
                <th>Detected in values by</th>
              </tr>
            </thead>
            <tbody>
              {ir.elements.map((e) => (
                <tr key={e.id}>
                  <td>
                    <b>{e.label}</b>
                    <div className="mono muted" style={{ fontSize: 12 }}>{e.id}{e.scope === 'free_text' && ` · free text, ≥${e.min_distinct} types`}</div>
                  </td>
                  <td>{e.field_aliases.map((a) => <span key={a} className="tag" style={{ marginRight: 4 }}>{a}</span>)}</td>
                  <td>{e.entity_types.length ? e.entity_types.map((t) => <span key={t} className="tag" style={{ marginRight: 4 }}>{t}</span>) : <span className="muted">column name only</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
