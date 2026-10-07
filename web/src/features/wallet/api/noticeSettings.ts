import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type NoticeSettings = components['schemas']['NoticeSettings']
export type EmailMode = NoticeSettings['email_mode']

export const noticeSettingsKeys = {
  all: ['wallet', 'notice-settings'] as const,
}

export function noticeSettingsApi(api: ApiClient) {
  return {
    get: (): Promise<NoticeSettings> => call(api.GET('/api/v1/wallet/notice-settings')),
    set: (email_mode: EmailMode, muted_kinds: string[]): Promise<NoticeSettings> =>
      call(api.PUT('/api/v1/wallet/notice-settings', { body: { email_mode, muted_kinds } })),
  }
}

export type NoticeSettingsApi = ReturnType<typeof noticeSettingsApi>
