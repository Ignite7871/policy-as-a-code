import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'

// ---------- tiny hash router ----------
export function useRoute(): string[] {
  const get = () => window.location.hash.replace(/^#\/?/, '').split('/').filter(Boolean)
  const [parts, setParts] = useState(get)
  useEffect(() => {
    const on = () => setParts(get())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return parts
}
export const go = (path: string) => {
  window.location.hash = '#/' + path.replace(/^\//, '')
}

// ---------- data loading with optional polling ----------
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[], pollMs?: (d: T | null) => number | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const fnRef = useRef(fn)
  fnRef.current = fn
  const reload = useCallback(async () => {
    try {
      setData(await fnRef.current())
      setError(null)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])
  useEffect(() => {
    setData(null)
    reload()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  const interval = pollMs ? pollMs(data) : null
  useEffect(() => {
    if (!interval) return
    const t = setInterval(reload, interval)
    return () => clearInterval(t)
  }, [interval, reload])
  return { data, error, reload }
}

// ---------- small components ----------
export function DecisionChip({ d }: { d: string }) {
  const cls = d === 'PASS' || d === 'FLAG' || d === 'BLOCK' ? d : d.startsWith('EXCEPTION') ? 'EXC' : 'neutral'
  const icon = d === 'PASS' ? '✓' : d === 'FLAG' ? '⚠' : d === 'BLOCK' ? '✕' : d.startsWith('EXC') ? '◆' : ''
  return (
    <span className={`chip ${cls}`}>
      {icon} {d}
    </span>
  )
}

export function StatusChip({ s }: { s: string }) {
  const cls = s === 'published' || s === 'done' ? 'ok' : s === 'failed' ? 'bad' : 'run'
  return <span className={`chip ${cls}`}>{s}</span>
}

export function Progress({ value }: { value: number }) {
  return (
    <div className="progress" role="progressbar" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
      <i style={{ width: `${Math.max(2, value * 100)}%` }} />
    </div>
  )
}

export function Stat({ k, v, s, color }: { k: string; v: ReactNode; s?: ReactNode; color?: string }) {
  return (
    <div className="stat" style={color ? ({ '--c': color } as React.CSSProperties) : undefined}>
      <span className="k">{k}</span>
      <span className="v">{v}</span>
      {s !== undefined && <span className="s">{s}</span>}
    </div>
  )
}

export function ErrorBox({ msg }: { msg: string | null | undefined }) {
  if (!msg) return null
  return <div className="error-box">{msg}</div>
}

export function DropZone({ accept, label, onFile, busy }: { accept: string; label: ReactNode; onFile: (f: File) => void; busy?: boolean }) {
  const [over, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  return (
    <div
      className={`drop ${over ? 'over' : ''}`}
      onClick={() => !busy && input.current?.click()}
      onDragOver={(e) => {
        e.preventDefault()
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault()
        setOver(false)
        const f = e.dataTransfer.files[0]
        if (f && !busy) onFile(f)
      }}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => e.key === 'Enter' && input.current?.click()}
    >
      {label}
      <input
        ref={input}
        type="file"
        accept={accept}
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) onFile(f)
          e.target.value = ''
        }}
      />
    </div>
  )
}

export const fmt = {
  n: (x: number | null | undefined) => (x ?? 0).toLocaleString('en-IN'),
  pct: (a: number, b: number) => (b ? `${((a / b) * 100).toFixed(1)}%` : '0%'),
  time: (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '—'),
  dur: (s: number | null | undefined) => (s == null ? '—' : s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`),
}

export const COLORS: Record<string, string> = {
  PASS: 'var(--pass)',
  FLAG: 'var(--flag)',
  BLOCK: 'var(--block)',
  EXCEPTION: 'var(--exc)',
}
