import { createClient, type SupabaseClient } from '@supabase/supabase-js'
import type { AuthConfig } from '../types'

let configPromise: Promise<AuthConfig> | null = null
let cachedClient: SupabaseClient | null = null
let clientUrlKey = ''

export async function loadAuthConfig(): Promise<AuthConfig> {
  if (!configPromise) {
    configPromise = fetch('/api/v1/account/auth-config')
      .then((res) => {
        if (!res.ok) throw new Error('Failed to load auth config')
        return res.json() as Promise<AuthConfig>
      })
      .catch(() => {
        configPromise = null
        return {
          supabase_configured: false,
          supabase_url: null,
          supabase_anon_key: null,
          allow_auth_bypass: true,
        }
      })
  }
  const cfg = await configPromise
  if (cfg.supabase_configured && cfg.supabase_url && cfg.supabase_anon_key) {
    const key = `${cfg.supabase_url}|${cfg.supabase_anon_key}`
    if (!cachedClient || clientUrlKey !== key) {
      cachedClient = createClient(cfg.supabase_url, cfg.supabase_anon_key)
      clientUrlKey = key
    }
  }
  return cfg
}

export function getSupabaseClient(): SupabaseClient | null {
  return cachedClient
}

export async function getAccessToken(): Promise<string | null> {
  if (!cachedClient) return null
  const { data } = await cachedClient.auth.getSession()
  return data.session?.access_token ?? null
}
