import { api } from '../api'
import { ErrorBox, fmt, useLoad } from '../ui'

const LABEL: Record<string, string> = {
  policy_uploaded: 'Policy uploaded',
  policy_published: 'Rule set published',
  policy_rejected: 'Rule set rejected by gates',
  policy_failed: 'Policy compile failed',
  dataset_uploaded: 'Dataset uploaded',
  run_started: 'Scan started',
  run_completed: 'Scan completed',
  run_failed: 'Scan failed',
  download: 'File downloaded',
  exception_registered: 'Exception registered',
  exceptions_imported: 'Exceptions imported',
  exception_removed: 'Exception removed',
}

export function AuditPage() {
  const log = useLoad(() => api.audit(500), [], () => 10000)
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Audit log</h1>
          <p className="sub">Append-only: the database refuses edits and deletions. Raw PII values are never written here (policy DP-10).</p>
        </div>
      </div>
      <ErrorBox msg={log.error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Time</th>
              <th>Event</th>
              <th>Links</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody>
            {(log.data ?? []).map((a) => (
              <tr key={a.seq}>
                <td className="mono">{a.seq}</td>
                <td style={{ whiteSpace: 'nowrap' }}>{fmt.time(a.ts)}</td>
                <td>{LABEL[a.event] ?? a.event}</td>
                <td className="mono" style={{ whiteSpace: 'nowrap' }}>
                  {a.policy_id && <a href={`#/policies/${a.policy_id}`}>policy</a>} {a.run_id && <a href={`#/runs/${a.run_id}`}>run</a>}
                </td>
                <td className="mono muted" style={{ fontSize: 12, maxWidth: 560, wordBreak: 'break-word' }}>
                  {JSON.stringify(a.details)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {log.data && !log.data.length && <div className="empty">Nothing yet.</div>}
      </div>
    </>
  )
}
