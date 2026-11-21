import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError, unwrap } from '../../api/errors'

export type PasswordOutcome =
  | { redirect: string; password_changed?: boolean }
  | { title: string; message: string }

type FormBody = Record<string, string>

const formEncoded = {
  bodySerializer: (body: FormBody) => new URLSearchParams(body).toString(),
  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
}

export function passwordApi(api: ApiClient) {
  const post = (path: string, body: FormBody): Promise<PasswordOutcome> =>
    unwrap(
      (
        api.POST as unknown as (
          path: string,
          init: typeof formEncoded & { body: FormBody },
        ) => Promise<{ data?: PasswordOutcome; error?: unknown; response: Response }>
      )(path, {
        ...formEncoded,
        body,
      }),
    )
  return {
    requestReset: (email: string) => post('/auth/password/reset', { email }),
    requestSetup: (email: string) => post('/auth/password/setup/request', { email }),
    confirmReset: (body: {
      email: string
      token: string
      password: string
      confirm_password: string
      next: string
    }) => post('/auth/password/reset/confirm', body),
    confirmSetup: (body: {
      email: string
      token: string
      name: string
      password: string
      confirm_password: string
    }) => post('/auth/password/setup/confirm', body),
    change: (body: { current_password: string; new_password: string }) =>
      unwrap(api.POST('/auth/password/change', { body })),
  }
}

export function follow(outcome: PasswordOutcome): { title: string; message: string } | null {
  if ('redirect' in outcome) {
    window.location.assign(outcome.redirect)
    return null
  }
  return outcome
}

export function outcomeError(error: unknown): string {
  if (error instanceof ApiError && error.body && typeof error.body === 'object') {
    const message = (error.body as { message?: unknown }).message
    if (typeof message === 'string' && message.trim()) return message
  }
  return humanError(error)
}

export function requireMatch(password: string, confirm: string, message: string) {
  if (password !== confirm) throw new ApiError(message, 400)
}

export function searchString(search: Record<string, unknown>, key: string): string {
  const value = search[key]
  return typeof value === 'string' ? value : ''
}
