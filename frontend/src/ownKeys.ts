// Visitors may compile policies on their own free Groq key instead of the shared quota.
// The key stays in this browser's local storage and is sent only with policy uploads (as a request header).
// The server uses it for that upload and never stores or logs it.
// (Gemini is not offered: Google refuses Gemini API calls from the live server's region.)
const GROQ = 'pac.ownGroqKey'
const OLD_GEMINI = 'pac.ownGeminiKey' // offered briefly; removed from browsers that saved one

export function loadOwnKey(): string {
  try {
    localStorage.removeItem(OLD_GEMINI)
    return localStorage.getItem(GROQ) ?? ''
  } catch {
    return ''
  }
}

export function saveOwnKey(key: string): void {
  if (key.trim()) localStorage.setItem(GROQ, key.trim())
  else localStorage.removeItem(GROQ)
}

/** Headers for a policy upload: empty when no key is saved. */
export function ownKeyHeaders(): Record<string, string> {
  const k = loadOwnKey()
  return k ? { 'X-Groq-Key': k } : {}
}
