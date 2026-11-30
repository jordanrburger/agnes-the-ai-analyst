import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Profile = components['schemas']['ProfileResponse']
export type Membership = Profile['memberships'][number]
export type EffectiveAccess = components['schemas']['EffectiveAccessResponse']
export type AccessItem = EffectiveAccess['items'][number]
export type TablePolicyRow = EffectiveAccess['tables'][number]
export type TokenItem = components['schemas']['TokenListItem']
export type SetupTokenItem = components['schemas']['SetupTokenItem']
export type PhoneCall = components['schemas']['PhoneCall']
export type PhoneNumber = components['schemas']['PhoneNumber']
export type PhonePin = components['schemas']['PhonePin']
export type ApprovalLevel = components['schemas']['ApprovalLevel']['level']

export interface RefetchResult {
  soft_failed: boolean
  prefix: string | null
  fetched_relevant: string[]
  would_add: string[]
  would_remove: string[]
}

export interface PhoneError {
  code: string
  attemptsLeft: number | null
}

export class PhoneRequestError extends Error {
  constructor(readonly detail: PhoneError) {
    super(detail.code)
  }
}

function phoneError(error: unknown): PhoneRequestError {
  const body = (error ?? {}) as { error?: unknown; attempts_left?: unknown }
  return new PhoneRequestError({
    code: typeof body.error === 'string' ? body.error : 'unknown',
    attemptsLeft: typeof body.attempts_left === 'number' ? body.attempts_left : null,
  })
}

export const profileKeys = {
  profile: ['me', 'profile'] as const,
  access: ['me', 'profile', 'effective-access'] as const,
  tokens: ['me', 'profile', 'tokens'] as const,
  setupTokens: ['me', 'profile', 'setup-tokens'] as const,
  phoneNumbers: ['me', 'profile', 'phone-numbers'] as const,
  phoneCalls: ['me', 'profile', 'phone-calls'] as const,
  phonePin: ['me', 'profile', 'phone-pin'] as const,
  googleChat: ['me', 'preferences', 'google-chat-notifications'] as const,
}

export function meProfileApi(api: ApiClient) {
  return {
    profile: () => unwrap(api.GET('/api/me/profile')),
    effectiveAccess: () => unwrap(api.GET('/api/me/effective-access')),
    setDisplayName: (name: string) => unwrap(api.PATCH('/api/me/display-name', { body: { name } })),
    setElevation: (paused: boolean) => unwrap(api.POST('/api/me/elevation', { body: { paused } })),
    refreshSharePointAccess: () => unwrap(api.POST('/api/me/sharepoint-access/membership-refresh')),
    refetchGroups: async () =>
      (await unwrap(api.POST('/me/profile/refetch-groups'))) as RefetchResult,
    verifyTelegram: async (code: string) => {
      const { error, response } = await api.POST('/api/telegram/verify', { body: { code } })
      if (!response.ok) {
        const body = (error ?? {}) as { error?: unknown; detail?: unknown }
        const message =
          typeof body.error === 'string'
            ? body.error
            : typeof body.detail === 'string'
              ? body.detail
              : 'Verification failed.'
        throw new Error(message)
      }
    },
    unlinkTelegram: () => unwrap(api.POST('/api/telegram/unlink')),
    tokens: () => unwrap(api.GET('/auth/tokens')),
    createToken: (name: string, expiresInDays: number) =>
      unwrap(
        api.POST('/auth/tokens', {
          body: { name, expires_in_days: expiresInDays, scope: 'general', surface: 'all' },
        }),
      ),
    revokeToken: (id: string) =>
      unwrap(api.DELETE('/auth/tokens/{token_id}', { params: { path: { token_id: id } } })),
    setupTokens: () => unwrap(api.GET('/api/user/setup-tokens')),
    revokeSetupToken: (id: string) =>
      unwrap(
        api.DELETE('/api/user/setup-tokens/{token_id}', { params: { path: { token_id: id } } }),
      ),
    phoneNumbers: () => unwrap(api.GET('/api/me/phone-numbers')).then((r) => r.numbers),
    phoneCalls: () => unwrap(api.GET('/api/me/phone-calls')).then((r) => r.calls),
    phonePin: () => unwrap(api.GET('/api/me/phone-pin')),
    startEnrolment: async (number: string) => {
      const { data, error, response } = await api.POST('/api/me/phone-numbers', {
        body: { number },
      })
      if (!response.ok || !data) throw phoneError(error)
      return data
    },
    verifyEnrolment: async (challengeId: string, code: string) => {
      const { error, response } = await api.POST('/api/me/phone-numbers/{challenge_id}/verify', {
        params: { path: { challenge_id: challengeId } },
        body: { code },
      })
      if (!response.ok) throw phoneError(error)
    },
    removeNumber: (id: string) =>
      unwrap(
        api.DELETE('/api/me/phone-numbers/{number_id}', { params: { path: { number_id: id } } }),
      ),
    reportCall: (id: string) =>
      unwrap(
        api.POST('/api/me/phone-calls/{call_id}/report', { params: { path: { call_id: id } } }),
      ),
    setLanguage: (language: 'cs' | 'en' | null) =>
      unwrap(api.PUT('/api/me/preferences/language', { body: { language } })),
    setArtifactCommentEmails: (value: 'all' | 'mentions' | 'none') =>
      unwrap(
        api.PUT('/api/me/preferences/artifact-comment-emails', {
          body: { artifact_comment_emails: value },
        }),
      ),
    googleChatNotifications: () =>
      unwrap(api.GET('/api/me/preferences/google-chat-notifications')).then(
        (r) => r.google_chat_notifications,
      ),
    setGoogleChatNotifications: (on: boolean) =>
      unwrap(
        api.PUT('/api/me/preferences/google-chat-notifications', {
          body: { google_chat_notifications: on },
        }),
      ),
    setApprovalLevel: (level: ApprovalLevel) =>
      unwrap(api.PUT('/api/me/preferences/approval-level', { body: { level } })),
    setPin: (pin: string) => unwrap(api.PUT('/api/me/phone-pin', { body: { pin } })),
    removePin: async () => {
      const { error, response } = await api.DELETE('/api/me/phone-pin')
      if (!response.ok && response.status !== 404) throw phoneError(error)
    },
  }
}

export type MeProfileApi = ReturnType<typeof meProfileApi>
