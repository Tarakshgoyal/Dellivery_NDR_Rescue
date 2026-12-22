export const API = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || ''

/** Desk access token (only needed when the backend sets OPS_TOKEN). */
export const TOKEN_KEY = 'ndr.opsToken'
export const opsToken = () => localStorage.getItem(TOKEN_KEY) || ''
export const AUTH_EVENT = 'ndr:auth-required'

export class ApiError extends Error {
  constructor(public status: number, public body: any, message: string) { super(message) }
}

function headers(extra?: HeadersInit): Record<string, string> {
  const h: Record<string, string> = { 'Content-Type': 'application/json', ...(extra as Record<string, string> || {}) }
  const t = opsToken()
  if (t) h['X-Ops-Token'] = t
  return h
}

async function fail(r: Response): Promise<never> {
  const raw = await r.text()
  let body: any = raw
  try { body = JSON.parse(raw) } catch { /* plain text */ }
  if (r.status === 401) window.dispatchEvent(new Event(AUTH_EVENT))
  const detail = typeof body === 'object' ? body?.detail : body
  const msg = typeof detail === 'string' ? detail : detail?.message || raw.slice(0, 200)
  throw new ApiError(r.status, body, `${r.status}: ${msg}`)
}

export async function api<T = any>(path: string, opts: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = opts
  const r = await fetch(API + path, { ...rest, headers: headers(rest.headers), body: json !== undefined ? JSON.stringify(json) : rest.body })
  if (!r.ok) return fail(r)
  if ((r.headers.get('content-type') || '').includes('text/html')) {
    // The request hit the static site instead of the API: VITE_API_URL was missing when this build ran
    throw new ApiError(0, null, 'Cannot reach the API: this build has no VITE_API_URL. Set it to the Render URL in Vercel and redeploy.')
  }
  return r.json()
}

/** Authenticated file download (keeps the token out of the URL). */
export async function download(path: string, filename: string): Promise<void> {
  const r = await fetch(API + path, { headers: headers() })
  if (!r.ok) return fail(r)
  const url = URL.createObjectURL(await r.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: filename })
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const AGENT_KEY = 'ndr.agent'
export function agentName(): string {
  return localStorage.getItem(AGENT_KEY) || 'ops-desk'
}

export type ConvSummary = {
  id: string; awb: string; brand: string; reason_code: string; status: string; mode: string; lang: string; outcome: string | null
  needs_human: boolean; source: string; channel: string; customer: string; phone: string; city: string | null; cod_amount: number | null
  created_at: string; updated_at: string; age_min: number | null; last_customer_at: string | null; resolved_at: string | null
  taken_over_by: string | null; reminder_sent: boolean; voice_call: { status?: string }; chat_token: string
  last_message: { sender: string; text: string; at: string } | null; handoff_reason: string | null
  drift: string | null; tms_status: string | null
}

export const REASON_LABEL: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: 'Not reachable', ADDRESS_ISSUE: 'Address issue', FUTURE_DELIVERY_REQUESTED: 'Later delivery',
  CUSTOMER_REFUSED: 'Refused', COD_NOT_READY: 'COD not ready',
}
export const LANG_LABEL: Record<string, string> = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish', ta: 'Tamil' }

export function ago(iso: string | null | undefined): string {
  if (!iso) return '-'
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 60) return `${Math.max(0, Math.round(s))}s ago`
  if (s < 3600) return `${Math.round(s / 60)}m ago`
  if (s < 86400) return `${Math.round(s / 3600)}h ago`
  return `${Math.round(s / 86400)}d ago`
}

export const DRIFT_LABEL: Record<string, string> = {
  rescued_but_tms_rto: 'We rescued it, but the TMS now shows RTO',
  reattempt_missing_in_tms: 'Re-attempt booked here, but the TMS is back to NDR',
  rto_but_tms_reattempt: 'RTO confirmed here, but the TMS shows a re-attempt',
}
