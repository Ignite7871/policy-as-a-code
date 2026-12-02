import { api } from './api'
import { workspacesEnabled } from './session'
import { AuditPage } from './pages/Audit'
import { ExceptionsPage } from './pages/Exceptions'
import { HowItWorksPage } from './pages/HowItWorks'
import { PoliciesPage, PolicyDetail } from './pages/Policies'
import { RunDetail } from './pages/RunDetail'
import { RunsPage } from './pages/Runs'
import { useLoad, useRoute } from './ui'
import { useEffect, useState } from 'react'

type Theme = 'light' | 'dark'

function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'))
  const next: Theme = theme === 'dark' ? 'light' : 'dark'
  const flip = () => {
    document.documentElement.dataset.theme = next
    document.querySelector('meta[name=theme-color]')?.setAttribute('content', next === 'dark' ? '#16202b' : '#ffffff')
    try {
      localStorage.setItem('theme', next)
    } catch {
      /* private mode: the choice lasts for this page only */
    }
    setTheme(next)
  }
  return (
    <button type="button" className="theme-toggle" onClick={flip} title={`Switch to ${next} mode`} aria-label={`Switch to ${next} mode`}>
      {theme === 'dark' ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
        </svg>
      )}
    </button>
  )
}

export default function App() {
  const route = useRoute()
  // Until the API first answers, check every 5 s (a free-tier backend may be waking up), then every 30 s.
  const health = useLoad(() => api.health(), [], (d) => (d ? 30000 : 5000))
  const waking = useWaking(health.data !== null)
  const [section, id] = route
  const nav = [
    ['', 'Scans'],
    ['policies', 'Policies'],
    ['exceptions', 'Exception register'],
    ['audit', 'Audit log'],
    ['how-it-works', 'How it works'],
  ]
  const current = section === 'runs' ? '' : (section ?? '')

  let page
  if (section === 'runs' && id) page = <RunDetail id={id} />
  else if (section === 'policies' && id) page = <PolicyDetail id={id} />
  else if (section === 'policies') page = <PoliciesPage />
  else if (section === 'exceptions') page = <ExceptionsPage />
  else if (section === 'audit') page = <AuditPage />
  else if (section === 'how-it-works') page = <HowItWorksPage />
  else page = <RunsPage />

  const h = health.data
  return (
    <>
      <header className="topbar">
        <div className="topbar-in">
          <a className="brand" href="#/">
            <img src="/favicon.svg" alt="" />
            Policy-as-Code
          </a>
          <nav className="nav">
            {nav.map(([path, label]) => (
              <a key={path} href={`#/${path}`} className={current === path ? 'on' : ''}>
                {label}
              </a>
            ))}
            <a href="https://github.com/Ignite7871/policy-as-a-code" target="_blank" rel="noopener noreferrer">
              Source code ↗
            </a>
          </nav>
          <span
            className="health"
            title={
              'Model that reads policy documents (dataset records never leave this server).' +
              (h ? `\nFallback chain: ${h.llm_models.join(' → ')}` : '') +
              (h?.llm_exhausted_today.length ? `\nDaily free quota used up: ${h.llm_exhausted_today.join(', ')}` : '')
            }
          >
            <span className={`dot ${health.error || (h && !h.llm_configured) || (h && h.llm_exhausted_today.length === h.llm_models.length) ? 'bad' : ''}`} />
            {health.error
              ? waking.show
                ? 'waking server…'
                : 'API offline'
              : h
                ? `${h.llm_model}${h.llm_configured ? '' : ' (no key)'}${h.llm_exhausted_today.length ? ` · ${h.llm_exhausted_today.length} out of quota` : ''}`
                : '…'}
          </span>
          {workspacesEnabled && (
            <span
              className="chip workspace"
              title="Everything you upload here is visible only in this browser: no one else sees your policies, scans or audit log. Clearing this site's data starts a new, empty workspace."
            >
              Private workspace
            </span>
          )}
          <ThemeToggle />
        </div>
      </header>
      {waking.show && (
        <div className="waking" role="status">
          <span className="spinner" aria-hidden="true" />
          Waking the server. The free hosting plan sleeps when nobody has visited for a while; this takes up to a
          minute, and the page fills in by itself.
        </div>
      )}
      <main key={waking.generation}>{page}</main>
    </>
  )
}

/** Shows the waking notice if the API hasn't answered after 2 s, and remounts the page once it does,
 *  so pages whose first loads failed while the backend was asleep load again. */
function useWaking(up: boolean) {
  const [slow, setSlow] = useState(false)
  const [generation, setGeneration] = useState(0)
  const [prevUp, setPrevUp] = useState(up)
  if (up !== prevUp) {
    // adjust state while rendering when `up` changes (React's pattern for this, instead of an effect)
    setPrevUp(up)
    if (up && slow) {
      setSlow(false)
      setGeneration((g) => g + 1)
    }
  }
  useEffect(() => {
    if (up) return
    const t = setTimeout(() => setSlow(true), 2000)
    return () => clearTimeout(t)
  }, [up])
  return { show: slow && !up, generation }
}
