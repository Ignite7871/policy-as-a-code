// Visitors may compile policies on their own free API keys instead of the shared quota.
// The keys stay in this browser's local storage and are sent only with policy uploads (as request headers).
// The server uses them for that upload and never stores or logs them.
const GROQ = 'pac.ownGroqKey'
const GEMINI = 'pac.ownGeminiKey'

export type OwnKeys = { groq: string; gemini: string }

export function loadOwnKeys(): OwnKeys {
  try {
    return { groq: localStorage.getItem(GROQ) ?? '', gemini: localStorage.getItem(GEMINI) ?? '' }
  } catch {
    return { groq: '', gemini: '' }
  }
}

export function saveOwnKeys(k: OwnKeys): void {
  const set = (name: string, v: string) => (v.trim() ? localStorage.setItem(name, v.trim()) : localStorage.removeItem(name))
  set(GROQ, k.groq)
  set(GEMINI, k.gemini)
}

/** Headers for a policy upload: empty when no Groq key is saved (a Gemini key alone is not used). */
export function ownKeyHeaders(): Record<string, string> {
  const k = loadOwnKeys()
  if (!k.groq) return {}
  return k.gemini ? { 'X-Groq-Key': k.groq, 'X-Gemini-Key': k.gemini } : { 'X-Groq-Key': k.groq }
}
