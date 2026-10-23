import type { components } from '../../../api/schema'

export type SettingsContext = components['schemas']['ArtifactSettingsContext']
export type DataSettings = components['schemas']['ArtifactDataSettings']
export type ArtifactWithSettings = components['schemas']['ArtifactDetail']

export type Presentation = 'off' | 'available' | 'start'
export type DataMode = 'none' | 'shared' | 'viewer'

export interface DataDraft {
  data_mode: DataMode
  identity: string
  cadence: string
  remote: boolean
}

export function dataDraft(data: DataSettings | undefined): DataDraft {
  return {
    data_mode: (data?.data_mode ?? 'none') as DataMode,
    identity: data?.data_identity_user_id ?? '',
    cadence: String(data?.refresh_min_interval_s ?? 3600),
    remote: data?.remote_allowed === true,
  }
}

export function presentationOf(a: ArtifactWithSettings): Presentation {
  const value = (a.presentation ?? 'available') as Presentation
  return ['off', 'available', 'start'].includes(value) ? value : 'available'
}

export function hiddenKeys(ctx: SettingsContext): string[] {
  return ctx.reader_menu_items.filter((i) => !i.checked).map((i) => i.key)
}

export function readersBody(
  a: ArtifactWithSettings,
  ctx: SettingsContext,
  patch: { presentation?: Presentation; reader_menu?: boolean; hidden?: string[] },
): Record<string, unknown> {
  const hidden = patch.hidden ?? hiddenKeys(ctx)
  return {
    presentation: patch.presentation ?? presentationOf(a),
    reader_menu: patch.reader_menu ?? a.reader_menu !== false,
    reader_menu_hidden: ctx.reader_menu_items.map((i) => i.key).filter((k) => hidden.includes(k)),
  }
}

export function remindDaysBody(raw: string): {
  body: Record<string, unknown> | null
  problem: string | null
} {
  const text = raw.trim()
  if (text === '') return { body: { expiry_reminder_days: null }, problem: null }
  if (!/^\d+$/.test(text) || Number(text) > 365)
    return { body: null, problem: 'Use a whole number between 0 and 365.' }
  return { body: { expiry_reminder_days: Number(text) }, problem: null }
}

export function questionsBody(raw: string): Record<string, unknown> {
  return {
    chat_suggested_questions: raw
      .split('\n')
      .map((q) => q.trim())
      .filter(Boolean),
  }
}

export function dataPut(
  draft: DataDraft,
  opts: { hasAccounts: boolean; remoteShown: boolean },
): { body: Record<string, unknown> | null; problem: string | null } {
  if (draft.data_mode === 'shared' && !draft.identity)
    return {
      body: null,
      problem: opts.hasAccounts
        ? 'Choose the technical account the numbers are fetched with.'
        : 'No technical account is available yet. Ask an admin to allow one for artifacts.',
    }
  const body: Record<string, unknown> = {
    data_mode: draft.data_mode,
    refresh_min_interval_s: Number(draft.cadence) || 3600,
  }
  if (opts.remoteShown) body.remote_allowed = draft.remote
  if (draft.data_mode === 'shared') body.data_identity_user_id = draft.identity
  return { body, problem: null }
}
