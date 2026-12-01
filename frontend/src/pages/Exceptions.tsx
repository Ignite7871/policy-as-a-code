import { useState } from 'react'
import { api } from '../api'
import { DropZone, ErrorBox, fmt, useLoad } from '../ui'

export function ExceptionsPage() {
  const list = useLoad(() => api.exceptions(), [])
  const [form, setForm] = useState({ record_id: '', rule_ids: '*', expires_on: '', approval_ref: '', note: '' })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const today = new Date().toISOString().slice(0, 10)

  async function add() {
    setErr(null)
    try {
      await api.addException({
        ...form,
        rule_ids: form.rule_ids.split(/[;,\s]+/).filter(Boolean),
      })
      setForm({ record_id: '', rule_ids: '*', expires_on: '', approval_ref: '', note: '' })
      list.reload()
    } catch (e) {
      setErr((e as Error).message)
    }
  }

  async function importCsv(f: File) {
    setErr(null)
    try {
      const r = await api.importExceptions(f)
      setMsg(`Imported ${r.imported} exceptions.`)
      list.reload()
    } catch (e) {
      setErr((e as Error).message)
    }
  }

  const valid = form.record_id && form.expires_on && form.approval_ref
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Exception register</h1>
          <p className="sub">
            Exceptions are granted outside the product, for example by a data protection officer. Record them here and every scan
            checks them automatically. A BLOCK record becomes EXCEPTION APPROVED only if valid, unexpired entries cover every BLOCK
            rule it triggered.
          </p>
        </div>
      </div>
      <div className="grid-2">
        <section className="card">
          <h2>Add an exception</h2>
          <div className="row" style={{ alignItems: 'end' }}>
            <label className="field" style={{ flex: 1 }}>
              Record ID
              <input type="text" value={form.record_id} onChange={(e) => setForm({ ...form, record_id: e.target.value })} placeholder="REC-000123" />
            </label>
            <label className="field" style={{ flex: 1 }}>
              Rule IDs (or *)
              <input type="text" value={form.rule_ids} onChange={(e) => setForm({ ...form, rule_ids: e.target.value })} placeholder="DI-05; SC-01" />
            </label>
          </div>
          <div className="row" style={{ alignItems: 'end' }}>
            <label className="field">
              Expires on
              <input type="date" min={today} value={form.expires_on} onChange={(e) => setForm({ ...form, expires_on: e.target.value })} />
            </label>
            <label className="field" style={{ flex: 1 }}>
              Approval reference
              <input type="text" value={form.approval_ref} onChange={(e) => setForm({ ...form, approval_ref: e.target.value })} placeholder="DPO-2026-041" />
            </label>
          </div>
          <label className="field">
            Note (risk assessment, conditions)
            <input type="text" value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </label>
          <div className="row">
            <button className="btn primary" disabled={!valid} onClick={add}>Add to register</button>
          </div>
        </section>
        <section className="card">
          <h2>Import from CSV</h2>
          <DropZone
            accept=".csv"
            onFile={importCsv}
            label={
              <>
                <b>Drop a CSV</b> with columns
                <br />
                <code>record_id, rule_ids, expires_on, approval_ref, note</code>
              </>
            }
          />
          {msg && <div className="note-box">{msg}</div>}
        </section>
      </div>
      <ErrorBox msg={err || list.error} />
      <section className="card">
        <h2>Register ({list.data?.length ?? 0})</h2>
        {!list.data?.length ? (
          <div className="empty">No exceptions recorded.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Record</th>
                  <th>Rules</th>
                  <th>Expires</th>
                  <th>Approval</th>
                  <th>Note</th>
                  <th>Added</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {list.data.map((e) => {
                  const expired = e.expires_on < today
                  return (
                    <tr key={e.id}>
                      <td className="mono">{e.record_id}</td>
                      <td className="mono">{e.rule_ids.join(', ')}</td>
                      <td>
                        {e.expires_on} {expired && <span className="chip bad">expired</span>}
                      </td>
                      <td className="mono">{e.approval_ref}</td>
                      <td className="muted">{e.note}</td>
                      <td>{fmt.time(e.created_at)}</td>
                      <td>
                        <button className="btn sm ghost" onClick={async () => { await api.deleteException(e.id); list.reload() }}>
                          Remove
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}
