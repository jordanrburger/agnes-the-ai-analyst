import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export interface MagicLinkSent {
  email: string
  console_mode: boolean
  magic_url: string | null
  expires_minutes: number
}

export type MagicLinkOutcome = { sent: MagicLinkSent } | { redirect: string }

type FormBody = Record<string, string>

export function sendMagicLink(api: ApiClient, body: { email: string; next: string }) {
  return unwrap(
    (
      api.POST as unknown as (
        path: string,
        init: {
          body: FormBody
          bodySerializer: (body: FormBody) => string
          headers: Record<string, string>
        },
      ) => Promise<{ data?: MagicLinkOutcome; error?: unknown; response: Response }>
    )('/auth/email/send-link/web', {
      body,
      bodySerializer: (value) => new URLSearchParams(value).toString(),
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    }),
  )
}

export function confirmMagicLink(
  api: ApiClient,
  body: { email: string; token: string; next: string },
) {
  return unwrap(api.POST('/auth/email/verify/confirm', { body }))
}
