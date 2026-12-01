// Private workspaces: each browser signs in to Supabase anonymously (no form, no email) and every API call carries
// that session's access token. The backend shows a user only their own policies, scans, exceptions and audit log.
// Without VITE_SUPABASE_URL (local runs) there is no sign-in and the backend uses one shared local workspace.
import { createClient, type SupabaseClient } from '@supabase/supabase-js'

const URL = import.meta.env.VITE_SUPABASE_URL as string | undefined
const KEY = (import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY ?? import.meta.env.VITE_SUPABASE_ANON_KEY) as string | undefined

let client: SupabaseClient | null = null
let signingIn: Promise<string | null> | null = null

export const workspacesEnabled = Boolean(URL && KEY)

function sb(): SupabaseClient {
  // the session (and so the workspace) is kept in this browser's local storage and refreshed automatically
  client ??= createClient(URL!, KEY!, { auth: { persistSession: true, autoRefreshToken: true } })
  return client
}

/** The current access token, signing this browser in anonymously the first time. null when workspaces are off. */
export async function accessToken(): Promise<string | null> {
  if (!workspacesEnabled) return null
  const { data } = await sb().auth.getSession()
  if (data.session) return data.session.access_token
  // one sign-in at a time, even when several requests start together on first load
  signingIn ??= sb()
    .auth.signInAnonymously()
    .then(({ data: d, error }) => {
      if (error) throw new Error(`Could not start a private workspace: ${error.message}`)
      return d.session?.access_token ?? null
    })
    .finally(() => {
      signingIn = null
    })
  return signingIn
}
